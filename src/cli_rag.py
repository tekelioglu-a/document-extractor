"""Export reviewed semantic content; no physical or grammatical recognition."""
from contextlib import closing

from pathlib import Path
from time import monotonic
import tempfile
from xml.etree import ElementTree as ET
import pymupdf as pdf

from emitter import atomic_json, elapsed, read_layout, layout_digest
from pdf2json import check_document, read_page

import glyph_catalogue as catalogue
def project_document(layout,pages,render=None):
    """Project the existing tree, using physical pages only for link annotations."""
    source=layout['source']
    root=layout['document']
    sheets=[n for n in root['children'] if n['type']=='physical_page']
    def project(n,sheet=None,anchors=None):
        kind=n['type']
        result={k:n[k] for k in ('type','value','key','number','attributes','mathml',
                                  'href','link_ids','join_previous','style_runs','row','column','rowspan','colspan','x','y','width','height','table_profile_id','table_kind','delimiters','grid_rules') if k in n}
        if kind=='figure' and [c['type'] for c in n['children']] not in (['image'],['image','caption']):
            raise ValueError('Older figure grammar; run dex page-layout before RAG export')
        if kind in ('figure_caption','table_note'):
            raise ValueError('Older caption grammar; run dex page-layout before RAG export')
        if kind=='image' and n['children']:
            raise ValueError('Older figure grammar; run dex page-layout before RAG export')
        if kind=='image' and render:
            result['image_reference']=render(n)
        if kind=='table_cell' and 'column' not in n and 'bbox' in n:
            # Older trees never emitted grid indices. Preserve their existing
            # cell geometry rather than inventing a span or rerunning detection.
            result['legacy_cell_bounds']=n['bbox']
        if anchors:
            matched={link for i in n.get('objects',[]) for link in anchors.get(i,())}
            if matched:
                result['link_ids']=sorted(matched)
        result['children']=[project(c,sheet,anchors) for c in n['children']]
        return result

    document=dict(type='document',children=[project(n) for n in root['children'] if n['type']=='metadata'])
    for sheet,physical in zip(sheets,pages,strict=True):
        if render:
            render.sheet(physical)
        number=sheet['number']
        if physical['number']!=number:
            raise ValueError('Physical page does not match layout')
        links=physical.get('links',[])
        anchors={}
        for link in links:
            for occurrence in link.get('anchor_objects',[]):
                anchors.setdefault(occurrence,[]).append(link['id'])
        exported=dict(type='physical_page',number=number,children=[])
        # Preserve uncertain geometry as metadata only. Never promote a
        # rejected detector proposal to a semantic table or invent cells.
        tables=[n for n in catalogue.walk(sheet) if n['type']=='table']
        accepted={n.get('table_profile_id') for n in tables}
        from geometry import overlap
        unresolved=[]
        for q in physical.get('table_profiles',[]):
            b=q['bbox']
            if q['id'] in accepted or any(overlap(b,t['bbox'],0)*overlap(b,t['bbox'],1)>=.5*(b[2]-b[0])*(b[3]-b[1]) for t in tables):
                continue
            unresolved.append(dict(bbox=b,method=q['method'],evidence=q['evidence'],
                                   status='unverified',diagnostics=q['diagnostics'] or ['Physical cell plan not accepted by parser']))
        if unresolved:
            exported['unverified_table_candidates']=unresolved
        for page in sheet['children']:
            out=project(page,number,anchors)
            box=page['bbox']; middle=(sheet['bbox'][0]+sheet['bbox'][2])/2
            label=str(number)
            if box!=sheet['bbox']:
                label+='-b' if box[0]>=middle else '-a'
            out['source_page']=label
            attached={i for n in catalogue.walk(out) for i in n.get('link_ids',[])}
            out['links']=[]
            for link in links:
                b=link['bbox']
                # Text annotations whose entire source was deleted must not
                # reintroduce deleted text. Unanchored graphics links remain.
                if link['id'] not in attached and (link.get('anchor_objects') or
                        min(b[2],box[2])<=max(b[0],box[0]) or min(b[3],box[3])<=max(b[1],box[1])):
                    continue
                out['links'].append({k:link[k] for k in ('id','kind','kind_name','destination') if k in link})
            exported['children'].append(out)
        document['children'].append(exported)
    digest=layout_digest(layout)
    return dict(format='dex-rag',version='0.2',source=source,layout_sha256=digest,document=document)


def rag_path(record):
    stem=Path(record['source']).stem
    return Path(record['path']).parent/(stem+'.rag')/(stem+'.json')


class Images:
    """Render independent PNGs from the authoritative physical SVG scene."""
    def __init__(self,directory,stem):
        self.folder=directory/(stem+'.images')
        self.folder.mkdir()
        self.figure=0
        self.scene=None
        self.pdf=None

    def sheet(self,physical):
        if self.pdf is not None:
            self.pdf.close()
        self.pdf=None
        self.scene=physical['scene']

    def __call__(self,n):
        self.figure+=1
        name=f'figure_{self.figure:03}'
        crop=n['scene_crop']
        if self.pdf is None:
            def xml(n):
                e=ET.Element(n['tag'],n['attributes'])
                e.text=n.get('text')
                e.extend(xml(c) for c in n['children'])
                return e
            ET.register_namespace('','http://www.w3.org/2000/svg')
            ET.register_namespace('xlink','http://www.w3.org/1999/xlink')
            self.pdf=pdf.open(stream=ET.tostring(xml(self.scene),encoding='utf-8'),filetype='svg')
        page=self.pdf[0]
        # SVG dimensions use PDF points in the extracted scene; MuPDF's
        # SVG renderer interprets unitless widths as CSS pixels. Correct
        # against the original viewBox, not a fixed coordinate offset.
        view=self.scene['attributes'].get('viewBox')
        if view:
            x,y,w,h=map(float,view.replace(',',' ').split())
            a,b,A,B=crop
            crop=[(a-x)*page.rect.width/w,(b-y)*page.rect.height/h,
                  (A-x)*page.rect.width/w,(B-y)*page.rect.height/h]
        clip=pdf.Rect(crop)&page.rect
        if clip.is_empty:
            raise ValueError('Empty figure crop')
        path=self.folder/(name+'.png')
        page.get_pixmap(matrix=pdf.Matrix(3,3),clip=clip,alpha=False).save(path)
        return dict(file=self.folder.name+'/'+path.name)

    def close(self):
        if self.pdf is not None:
            self.pdf.close()


def write_rag(db,record):
    check_document(record)
    layout=read_layout(record)
    if not layout:
        raise ValueError('No current page-layout.json; run dex page-layout')
    corrections=catalogue.read_corrections(record)
    if (layout.get('corrections_sha256')!=catalogue.correction_digest(corrections) or
        layout.get('line_corrections_sha256')!=catalogue.line_digest(corrections)):
        raise ValueError('Layout does not include current corrections; run dex refresh')
    old_links=False
    def pages():
        nonlocal old_links
        for offset in catalogue.page_index(db,record):
            page=read_page(record,offset)
            old_links|='links' not in page
            yield page
    path=rag_path(record)
    with tempfile.TemporaryDirectory(dir=path.parent.parent,prefix='.rag-') as temp:
        staging=Path(temp)/path.parent.name
        staging.mkdir()
        render=Images(staging,path.stem)
        try:
            result=project_document(layout,pages(),render)
            check_document(record)
            atomic_json(staging/path.name,result)
        finally:
            render.close()
        previous=Path(temp)/'previous'
        if path.parent.exists():
            path.parent.rename(previous)
        try:
            staging.rename(path.parent)
        except BaseException:
            if previous.exists():
                previous.rename(path.parent)
            raise
    Path(record['path']).with_name('rag.json').unlink(missing_ok=True)
    return old_links


def rag(source,output,glyph_directory):
    """Export existing registered documents without OCR or PDF access."""
    failures=processed=0
    catalogue.prepare_reference(catalogue.database_path(glyph_directory,create=True))
    with closing(catalogue.memory_index(output)) as db:
        for record in catalogue.catalogued_documents(db,output):
            if source is not None and not catalogue.matches_source(record,source):
                continue
            processed+=1
            start=monotonic()
            try:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    old_links=write_rag(db,record)
                if old_links:
                    print(f'WARNING: {record["source"]}: older physical JSON has no hyperlink annotations; re-extract to obtain them')
                print(f'{record["source"]}: {elapsed(monotonic()-start)}',flush=True)
            except (ValueError,OSError,KeyError,TypeError) as error:
                failures+=1
                print(f'ERROR {record["source"]}: {error}',flush=True)
    if not processed:
        raise ValueError('No matching catalogued documents')
    return int(bool(failures))
