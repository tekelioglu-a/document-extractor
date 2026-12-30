"""Export reviewed semantic content; no physical or grammatical recognition."""
from contextlib import closing
from importlib import import_module
from pathlib import Path
from time import monotonic

from emitter import atomic_json, elapsed, read_layout, layout_digest
from pdf2json import check_document, read_page

catalogue=import_module('glyph-catalogue')


def project_document(layout,pages):
    """Project the existing tree, using physical pages only for link annotations."""
    source=layout['source']
    root=layout['document']
    sheets=[n for n in root['children'] if n['type']=='physical_page']
    def project(n,sheet=None,anchors=None):
        kind=n['type']
        result={k:n[k] for k in ('type','value','key','number','attributes','mathml',
                                  'row','column','rowspan','colspan','x','y','width','height') if k in n}
        if kind=='figure' and any(c['type'] not in ('image','figure_text','figure_caption') for c in n['children']):
            raise ValueError('Older figure grammar; run dex page-layout before RAG export')
        if kind=='image':
            result['image_reference']=dict(file='physical.json',physical_page=sheet,
                                           scene_crop=n['scene_crop'])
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
        number=sheet['number']
        if physical['number']!=number:
            raise ValueError('Physical page does not match layout')
        links=physical.get('links',[])
        anchors={}
        for link in links:
            for occurrence in link.get('anchor_objects',[]):
                anchors.setdefault(occurrence,[]).append(link['id'])
        exported=dict(type='physical_page',number=number,children=[])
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
    return dict(format='dex-rag',version='0.1',source=source,layout_sha256=digest,document=document)


def write_rag(db,record):
    check_document(record)
    layout=read_layout(record)
    if not layout:
        raise ValueError('No current page-layout.json; run dex page-layout')
    old_links=False
    def pages():
        nonlocal old_links
        for offset in catalogue.page_index(db,record):
            page=read_page(record,offset)
            old_links|='links' not in page
            yield page
    result=project_document(layout,pages())
    check_document(record)
    atomic_json(Path(record['path']).with_name('rag.json'),result)
    return old_links


def rag(source,output,glyph_directory):
    """Export existing registered documents without OCR or PDF access."""
    database=catalogue.database_path(glyph_directory)
    failures=processed=0
    with closing(catalogue.connect(database)) as db:
        db.executescript(catalogue.SCHEMA)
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
