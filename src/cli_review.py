"""Review the physical glyph catalogue, without OCR or document regeneration.

Index document glyph records from physical.json in memory.
A character identity is distinct from a placement and from a typography override.
Exact embedded font programs can share a glyph identity; opaque fonts are scoped
to the document/font resource (or page-local SVG font if the resource is unknown).
Conflicting document Unicode values are kept distinct. Do not group by glyph ID
alone or by visual similarity. The original renderer tree is never changed.
Both review modes read indexed pages from the same physical JSON.
Human corrections and undo history are committed in document-local corrections.json.
No old recognition code, OCR, formula parsing or automatic regeneration is used.
"""
import json
import re
from threading import Lock
from functools import lru_cache
from copy import deepcopy
from emitter import atomic_json, read_layout as read_layout_uncached, layout_digest
import secrets
import sqlite3
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from contextlib import closing
from urllib.parse import parse_qs, urlsplit

import glyph_catalogue as catalogue
from pdf2json import read_page, check_document, physical_header
import line_review

# All dictionary access uses the common catalogue.
packed = catalogue.packed


## @brief Cache immutable-on-read semantic layouts under complete file identities.
# @details The physical registration stamp and both file inode/change timestamps
#   prevent reuse across external refreshes, replacements and line edits.
@lru_cache(maxsize=4)
def _layout_snapshot(path, source, size, stamp, physical_identity, layout_identity):
    data=read_layout_uncached(dict(path=path,source=source,size=size,stamp=stamp))
    sheets={p['number']:p for p in data.get('document',{}).get('children',[])
            if p.get('type')=='physical_page'}
    return data,sheets


def file_identity(file):
    try:
        st=file.stat()
        return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    except FileNotFoundError:
        return None


def layout_snapshot(record):
    path=Path(record['path'])
    return _layout_snapshot(str(path),record['source'],record['size'],record['stamp'],
                            file_identity(path),file_identity(path.with_name('page-layout.json')))


def layout_data(record):
    return layout_snapshot(record)[0]


## @brief Load independent UTF-8 interface catalogues, English first.
def load_translations(directory):
    translations={}
    for path in sorted(directory.glob('*.json'), key=lambda p: (p.stem!='en',p.stem)):
        if not re.fullmatch(r'[a-z]{2,3}(?:-[A-Za-z0-9]+)*',path.stem):
            continue
        values=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(values,dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in values.items()):
            raise ValueError(f'Invalid interface catalogue: {path.name}')
        translations[path.stem]=values
    if 'en' not in translations:
        raise ValueError('English interface catalogue is missing')
    return translations


## @brief List the real server-side output revisions without indexing glyphs.
# @details Read only the compact physical header and file stat. The original
#   PDF name can repeat, but the relative physical path uniquely selects a run.
#   Files outside the enumerated output tree are never exposed.
# @param root Resolved server-side output directory.
# @param paths Mapping of allowed relative identifiers to physical JSON paths.
# @return Directory and document records with byte size and epoch modification time.
def document_listing(root, paths):
    documents=[]
    for key,path in paths.items():
        try:
            if not path.resolve().is_relative_to(root):
                continue
            stat=path.stat()
            header,_=physical_header(path,offsets=[])
            source=header.get('source') if isinstance(header,dict) else None
            if not isinstance(source,str) or not source:
                continue
            documents.append(dict(id=key,source=source,date=stat.st_mtime,
                                  size=stat.st_size,revision=path.parent.relative_to(root).as_posix()))
        except (OSError,ValueError,TypeError):
            # A run may still be writing its header or have been removed.
            continue
    return dict(directory=str(root),documents=documents)


## @brief Describe a Unicode value using character names rather than visual guesses.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param text Input text containing Unicode characters.
# @return Human-readable Unicode name or sequence of names.
def unicode_name(text):
    return ' + '.join(unicodedata.name(c, f'U+{ord(c):04X}') for c in text) if text is not None else '—'


## @brief Check whether a Unicode value can be displayed and edited in Glyph Review.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param char Unicode text to validate or present.
# @return Boolean result of the stated condition.
def reviewable(char):
    return char is None or not char.isspace()


## @brief Expose the safe reviewer fields of a catalogue row.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @return Reviewer-facing dictionary of the glyph's effective fields.
def public(row):
    result = dict(row)
    result['name'] = unicode_name(result['char'])
    result['reviewable'] = reviewable(result['char'])
    return result


## @brief One page reader for both document and occurrence review.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param number Physical or logical page number as defined by the caller.
# @return Physical sheet payload containing the scene, semantic layout and current labels.
def registered_page(db, document, number):
    """One page reader for both document and occurrence review."""
    offsets = catalogue.page_index(db, document)
    if not 1 <= number <= len(offsets):
        raise ValueError('Page outside document')
    identities={r['occurrence']:r['glyph'] for r in db.execute(
        'SELECT occurrence,glyph FROM glyph_occurrences WHERE doc=? AND page=?',(document['id'],number))}
    rows=catalogue.effective_rows(db,document,keys=set(identities.values()))
    labels={key:{k:rows[key][k] for k in ('id','char','bold','italic','revision')} for key in set(identities.values())}
    for label in labels.values():
        label['reviewable']=reviewable(label['char'])
    data=layout_data(document)
    sheet=next((p for p in data.get('document',{}).get('children',[]) if p.get('type')=='physical_page' and p['number']==number),None)
    return dict(source=document['source'], document_id=document['id'], count=len(offsets),
                page=read_page(document, offsets[number-1]), identities=identities, labels=labels,
                layout=sheet,line_review=line_review.status(db,document,data))


## @brief Index the logical page layout by physical sheet for review navigation.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param document Selected document or registered document record.
# @return Mapping of the resulting fields.
def layout_sheets(document):
    return layout_snapshot(document)[1]


## @brief One viewport per logical page, without changing physical occurrence IDs.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @return Logical page views and glyph navigation data for the selected document.
def logical_views(numbers, sheets, include_owners=False):
    """Use the same logical page labels for provisional and indexed navigation."""
    views=[]; owners={}; first={}
    def occurrences(node):
        yield from node.get('objects',[])
        yield from node.get('unassigned_glyphs',[])
        for child in node['children']:
            yield from occurrences(child)
    for number in numbers:
        sheet=sheets.get(number)
        first[number]=len(views)
        pages=sheet['children'] if sheet else [None]
        for page in pages:
            box=page['bbox'] if page else None
            label=str(number)
            if page and box!=sheet['bbox']:
                rows,columns=sheet.get('arrangement',(1,2))
                slot=page.get('logical_slot')
                if slot is None:
                    col=int(box[0]>=(sheet['bbox'][0]+sheet['bbox'][2])/2) if columns==2 else 0
                    row=int(box[1]>=(sheet['bbox'][1]+sheet['bbox'][3])/2) if rows==2 else 0
                    slot=row*columns+col
                label+='-'+chr(ord('a')+slot)
            if include_owners and len(pages)>1:
                owners.update(((number,g),len(views)) for g in occurrences(page))
            views.append(dict(page=number,label=label,bbox=box,logical=page['number'] if page else None,
                              total=0,unresolved=0,unique_unknown=0))
    return views,owners,first


LAYOUT_WARNING='Semantic layout missing or outdated. Run ./dex refresh to repair the layout before reviewing logical pages.'


@lru_cache(maxsize=8)
def browse_snapshot(path, identity):
    """Index only byte boundaries of compact physical sheets, without parsing
    each page or deriving glyph identities. Legacy layouts use the common
    full JSON offset reader. Keep no page contents in this cache."""
    path=Path(path)
    if file_identity(path)!=identity or identity is None:
        raise ValueError('Physical JSON changed during access')
    header,offsets=physical_header(path,offsets_only=True)
    if header.get('format')!='dex-physical' or not offsets:
        raise ValueError('No physical pages available')
    if file_identity(path)!=identity:
        raise ValueError('Physical JSON changed during access')
    record=dict(path=str(path),source=header['source'],size=identity[2],stamp=identity[3])
    return record,tuple(offsets)


def browse_navigation(path):
    identity=file_identity(path)
    layout_path=path.with_name('page-layout.json')
    layout_identity=file_identity(layout_path)
    record,offsets=browse_snapshot(str(path),identity)
    sheets=layout_sheets(record)
    views,_,_=logical_views((number for number,_,_ in offsets),sheets)
    for view in views:
        view.update(total=None,unresolved=None,unique_unknown=None)
    if file_identity(path)!=identity or file_identity(layout_path)!=layout_identity:
        raise ValueError('Physical JSON or semantic layout changed during access')
    return dict(views=views,occurrences=[],distinct=None,provisional=True,revision=str((identity,layout_identity)),
                layout_warning=None if sheets else LAYOUT_WARNING)


def browse_page(path,number):
    identity=file_identity(path)
    layout_path=path.with_name('page-layout.json')
    layout_identity=file_identity(layout_path)
    record,offsets=browse_snapshot(str(path),identity)
    if not 1<=number<=len(offsets):
        raise ValueError('Page outside document')
    data,sheets=layout_snapshot(record)
    page=read_page(record,offsets[number-1])
    if file_identity(path)!=identity or file_identity(layout_path)!=layout_identity:
        raise ValueError('Physical JSON or semantic layout changed during access')
    return dict(source=record['source'],count=len(offsets),page=page,
                identities={},labels={},layout=sheets.get(number),provisional=True,revision=str((identity,layout_identity)),
                line_review=dict(undo=False,conflicts=len(data.get('line_review_conflicts',[]))))


def review_navigation(db, document):
    """One viewport per logical page, without changing physical occurrence IDs."""
    sheets=layout_sheets(document)
    views,owners,first=logical_views((number for number,_,_ in catalogue.page_index(db,document)),sheets,True)
    unknown=[[] for _ in views]
    # The parser owns the split; use its occurrence memberships, not a second
    # geometry heuristic. Sheet-only records stay reachable on the first view.
    rows=catalogue.effective_rows(db,document)
    for r in db.execute("""SELECT o.page,o.occurrence,o.glyph
        FROM glyph_occurrences o WHERE o.doc=?
        ORDER BY o.page,CAST(substr(o.occurrence,instr(o.occurrence,'-g')+2) AS INTEGER)
        """,(document['id'],)):
        i=owners.get((r['page'],r['occurrence']),first[r['page']])
        views[i]['total']+=1
        if rows[r['glyph']]['char'] is None:
            views[i]['unresolved']+=1
            unknown[i].append(dict(page=r['page'],occurrence=r['occurrence'],glyph=r['glyph'],view=i+1))
    for v,rows in zip(views,unknown):
        v['unique_unknown']=len({r['glyph'] for r in rows})
    rows=[r for bucket in unknown for r in bucket]
    return dict(views=views,occurrences=rows,distinct=len({r['glyph'] for r in rows}),
                layout_warning=None if sheets else LAYOUT_WARNING)


## @brief Extract documented productions from Markdown's ANTLR code fences.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param markdown Documented grammar source.
# @return Grammar production names and their documented definitions.
def grammar_productions(markdown):
    """Extract documented productions from Markdown's ANTLR code fences."""
    grammar='\n'.join(re.findall(r'^```antlr\s*\n(.*?)^```[ \t]*$',markdown,re.M|re.S))
    return dict(re.findall(r'^([a-z_]+)\s*\n\s*:(.*?);',grammar,re.M|re.S))


## @brief Project the grammar onto visible classes at their shallowest rank.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param grammar Parsed documented grammar productions.
# @param classes Layout classes included in the reviewer hierarchy.
# @return Layout hierarchy used by the review panel.
def layout_tree(grammar, classes):
    """Project the grammar onto visible classes at their shallowest rank."""
    productions=grammar_productions(grammar)
    ## @brief Build the next document selector hierarchy level without losing its path.
    # @details Keep reviewer actions tied to the selected document and its current physical revision.
    # @param name Name or identifier used for the requested lookup.
    # @param trail Ancestor production names used to prevent recursion cycles.
    # @return Yields the matching records in traversal order; does not return a materialized collection.
    def children(name,trail=()):
        body=productions.get(name,'')
        names=re.findall(r'[a-z_]+',body)
        if '|' in body and all(len(re.findall(r'[a-z_]+',part))==1 for part in body.split('|')):
            names.sort()
        for n in names:
            if n=='horizontal_separator' and 'separator' in classes:
                yield 'separator'
            elif n in classes:
                yield n
            elif n not in trail:
                yield from children(n,(*trail,name))
    root=dict(name='page',children=[])
    queue=[root]; seen=set()
    for parent in queue:
        for name in children(parent['name']):
            if name not in seen:
                seen.add(name)
                node=dict(name=name,children=[])
                parent['children'].append(node);queue.append(node)
    return root['children']+[dict(name=name,children=[]) for name in sorted(set(classes)-seen)]


## @brief Discover paths at startup; index only requested documents in memory.
# @details Keep reviewer actions tied to the selected document and its current physical revision.
# @param directory Directory containing the selected project data or catalogue.
# @param output Output destination for the requested operation.
# @param config_path Path of the project configuration file.
# @param document Selected document or registered document record.
# @return Exit status after the local reviewer server stops.
def review(directory, output, config_path=None, document=None):
    """Discover paths at startup; index only requested documents in memory."""
    root=Path(output).resolve()
    paths={p.relative_to(root).as_posix():p for p in catalogue.physical_paths(root,document)
           if p.resolve().is_relative_to(root)}
    if not paths:
        raise ValueError('No physical documents in this output; run dex run first')
    catalogue.prepare_reference(catalogue.database_path(directory,create=True))
    db=catalogue.memory_index()
    request_lock=Lock()
    paths_lock=Lock()
    token=secrets.token_urlsafe(24)
    config_path=Path(config_path or Path(__file__).resolve().parent.parent/'dex.conf')
    config_lock=Lock()
    ## @brief Read or persist layout display preferences without changing document recognition.
    # @details Keep reviewer actions tied to the selected document and its current physical revision.
    # @param update Optional replacement settings; omitted to read current settings.
    # @return Mapping of the resulting fields.
    def preferences(update=None):
        with config_lock:
            config=json.loads(config_path.read_text(encoding='utf-8'))
            reviewer=config.setdefault('reviewer',{})
            renamed='layout_classes' in reviewer
            if renamed:
                old=reviewer.pop('layout_classes')
                for name,value in old.items():
                    reviewer.setdefault('document_structure',{}).setdefault(name,value)
            classes=reviewer.get('document_structure',{})
            # Migrate legacy class keys; preserve compatible colours,
            # patterns and enabled states.
            for old,new in (('layout_region','region'),('subfigure','image'),('figure_caption','caption'),('table_note','caption')):
                if old in classes:
                    classes.setdefault(new,classes.pop(old))
                    renamed=True
            for obsolete in ('subfigure_marker','image_marker','figure_text_label','figure_text','coordinates'):
                if obsolete in classes:
                    del classes[obsolete]
                    renamed=True
            for value in classes.values():
                if isinstance(value,dict) and value.get('pattern')=='broken-pinstripe':
                    value['pattern']='none'
                    renamed=True
            ## @brief Normalize a reviewer input for consistent lookup.
            # @details Keep reviewer actions tied to the selected document and its current physical
            #   revision.
            # @param value Input value to inspect, normalize, serialize or store.
            # @return Validated layout preference dictionary; raises ValueError if invalid.
            def normalized(value):
                if not isinstance(value,dict) or not {'enabled','color'}<=set(value) or set(value)-{'enabled','color','pattern','opacity'}:
                    raise ValueError('Invalid layout preference')
                value={'pattern':'none','opacity':35,**value}
                if type(value['enabled']) is not bool or not re.fullmatch(r'#[0-9a-fA-F]{6}',str(value['color'])):
                    raise ValueError('Invalid layout preference')
                if value['pattern'] not in ('none','dots','circles','herringbone','pinstripe','diagonal','broken-diagonal','crosses') or type(value['opacity']) is not int or not 0<=value['opacity']<=100:
                    raise ValueError('Invalid layout pattern or opacity')
                # Old clients may send a valid historical opacity, but both
                # reads and writes now enforce the approved fixed tint.
                value['opacity']=35
                if value['color'].upper()=='#E0E0E0':
                    value['color']='#E8E8E8'
                return value
            if update is not None:
                if not isinstance(update,dict) or set(update)!=set(classes):
                    raise ValueError('Unknown layout class')
                classes={name:normalized(value) for name,value in update.items()}
                config.setdefault('reviewer',{})['document_structure']=classes
                atomic_json(config_path,config)
            result={name:normalized(value) for name,value in classes.items()}
            if update is None and (renamed or result!=classes):
                reviewer['document_structure']=result
                atomic_json(config_path,config)
            return result
    ## @brief Read or update the saved review pane width.
    # @details Keep reviewer actions tied to the selected document and its current physical revision.
    # @param update Optional replacement settings; omitted to read current settings.
    # @return Current persisted or default pane width.
    def pane_width(update=None):
        with config_lock:
            config=json.loads(config_path.read_text(encoding='utf-8'))
            prefs=config.setdefault('reviewer',{})
            if update is not None:
                width=update['width']
                if type(width) not in (int,float) or not 25<=width<=75:
                    raise ValueError('Pane width must be between 25 and 75 percent')
                prefs['document_pane_width']=width
                atomic_json(config_path,config)
            return dict(width=prefs.get('document_pane_width',61))
    ## @brief Read or persist the interface language, independently of OCR languages.
    # @details Share the preferences lock so a language update cannot overwrite
    #   a concurrent palette or pane-width update. Reject unsupported codes.
    # @param update Optional object containing the selected language code.
    # @return Mapping with the persisted language code.
    def language(update=None):
        with config_lock:
            config=json.loads(config_path.read_text(encoding='utf-8'))
            prefs=config.setdefault('reviewer',{})
            if update is not None:
                code=update.get('language') if isinstance(update,dict) else None
                if not isinstance(code,str) or code not in translations:
                    raise ValueError('Unsupported interface language')
                prefs['language']=code
                atomic_json(config_path,config)
            code=prefs.get('language','en')
            return dict(language=code if isinstance(code,str) and code in translations else 'en')

    source=Path(__file__).parent
    translations=load_translations(source/'i18n')
    tree=layout_tree((source.parent/'grammar.md').read_text(encoding='utf-8'),preferences())
    html=(source/'review.html').read_text(encoding='utf-8').replace('__LAYOUT_TREE__',json.dumps(tree)).replace('__SCENE_JS__',(source/'scene.js').read_text(encoding='utf-8')).replace('__TOKEN__',token)

    class Handler(BaseHTTPRequestHandler):
        ## @brief Encode and send an HTTP response from the local reviewer.
        # @details Keep reviewer actions tied to the selected document and its current physical revision.
        # @param self Current instance and its local state.
        # @param data Structured request, response or persistent record for the operation.
        # @param status Recognition or document revision status.
        # @param kind Requested record, object or grammatical node type.
        # @return None; effects are applied to the explicitly provided state or destination.
        def reply(self,data,status=200,kind='application/json; charset=utf-8'):
            out=(packed(data) if kind.startswith('application/json') else data).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type',kind)
            self.send_header('Content-Length',str(len(out)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.end_headers()
            self.wfile.write(out)
        ## @brief Handle HTTP request logging without cluttering the extraction console.
        # @details Keep reviewer actions tied to the selected document and its current physical revision.
        # @param self Current instance and its local state.
        # @param args Arguments supplied to the command or callable.
        # @return None; effects are applied to the explicitly provided state or destination.
        def log_message(self,*args):
            pass
        ## @brief Dispatch a local review API request and select the appropriate response.
        # @details Keep reviewer actions tied to the selected document and its current physical revision.
        # @param self Current instance and its local state.
        # @param post Whether this HTTP operation is a POST request.
        # @return None; effects are applied to the explicitly provided state or destination.
        def route(self,post=False):
            # No remote origin or DNS rebinding access to the local dictionary.
            if self.headers.get('Host') not in ('127.0.0.1:8765','localhost:8765'):
                self.reply({'error':'Local access only'},403);return
            try:
                url=urlsplit(self.path)
                q={k:v[0] for k,v in parse_qs(url.query).items()}
                if not post and url.path=='/':
                    self.reply(html,kind='text/html; charset=utf-8');return
                if not post and url.path in ('/api/documents','/api/file-selector'):
                    # Rediscover newly published runs, preserving the existing
                    # selected-document restriction and serialized index access.
                    with paths_lock:
                        paths.update({p.relative_to(root).as_posix():p
                                      for p in catalogue.physical_paths(root,document)
                                      if p.resolve().is_relative_to(root)})
                        allowed=paths.copy()
                    listing=document_listing(root,allowed)
                    self.reply(listing['documents'] if url.path=='/api/documents' else listing);return
                if not post and url.path=='/api/i18n':
                    self.reply(translations);return
                if not post and url.path=='/api/unicode-names':
                    chars=q.get('chars','')
                    if len(chars)>1024:
                        raise ValueError('Too many Unicode characters')
                    self.reply({c:unicode_name(c) for c in chars});return
                if not post and url.path in ('/api/browse-navigation','/api/browse-page'):
                    with paths_lock:
                        path=paths.get(q['doc'])
                    if path is None or not path.resolve().is_relative_to(root):
                        raise ValueError('Unknown document in this output')
                    result=browse_navigation(path) if url.path=='/api/browse-navigation' else browse_page(path,int(q['page']))
                    self.reply(result);return
                if post:
                    if self.headers.get('X-Glyph-Session')!=token:
                        self.reply({'error':'Invalid session'},403);return
                    size=int(self.headers.get('Content-Length','0'))
                    if not 0<size<=2_000_000:
                        raise ValueError('Invalid request size')
                    body=json.loads(self.rfile.read(size))
                # Configuration does not depend on the glyph catalogue. Its
                # own lock permits read/zoom/style interactions during indexing.
                preference_handlers={'/api/layout-preferences':preferences,
                                     '/api/pane-width':pane_width,'/api/language':language}
                if url.path in preference_handlers:
                    handler=preference_handlers[url.path]
                    self.reply(handler(body) if post else handler());return
                with request_lock, db:
                    ## @brief Resolve and register the document selected by the review client.
                    # @details Keep reviewer actions tied to the selected document and its current
                    #   physical revision.
                    # @param doc Input document handle or selected registered document identifier.
                    # @return Selected registered document row or a lookup exception.
                    def selected_document(doc):
                        with paths_lock:
                            path=paths.get(doc)
                        if path is not None:
                            if not path.resolve().is_relative_to(root):
                                raise ValueError('Unknown document in this output')
                            row=db.execute('SELECT * FROM glyph_documents WHERE path=?',(str(path),)).fetchone()
                            if row is None:
                                catalogue.catalogue_document(db,path)
                                row=db.execute('SELECT * FROM glyph_documents WHERE path=?',(str(path),)).fetchone()
                        else:
                            row=db.execute('SELECT * FROM glyph_documents WHERE id=?',(doc,)).fetchone()
                        if row is None:
                            raise ValueError('Unknown document in this output')
                        check_document(row)
                        return row
                    if post:
                        if url.path=='/api/save': result=catalogue.mutate(db,selected_document(body['doc']),body['entries'])
                        elif url.path=='/api/undo': result=catalogue.undo(db,selected_document(body['doc']),body)
                        elif url.path=='/api/line-review':
                            row=selected_document(body['doc'])
                            db.execute('BEGIN IMMEDIATE')
                            data=deepcopy(layout_data(row))
                            if not data:
                                raise ValueError('No current page-layout.json; run dex page-layout')
                            result=line_review.save(db,row,data,body)
                            _layout_snapshot.cache_clear()
                        else: raise ValueError('Unknown action')
                    elif url.path == '/api/select':
                        row=selected_document(q['doc'])
                        result=dict(id=row['id'],source=row['source'])
                    elif url.path == '/api/page':
                        row=selected_document(q['doc'])
                        result = registered_page(db, row, int(q['page']))
                    elif url.path in ('/api/rag','/api/rag-export'):
                        row=selected_document(q['doc'])
                        result=layout_data(row)
                        if not result:
                            raise ValueError('No current page-layout.json; run dex page-layout')
                        if url.path=='/api/rag-export':
                            check_document(row)
                            from cli_rag import rag_path
                            path=rag_path(row)
                            if not path.is_file():
                                raise ValueError('No RAG export; run dex rag')
                            exported=json.loads(path.read_text(encoding='utf-8'))
                            if (not isinstance(exported,dict) or exported.get('format')!='dex-rag' or
                                    exported.get('layout_sha256')!=layout_digest(result)):
                                raise ValueError('RAG export is outdated; run dex rag')
                            result=exported
                    elif url.path == '/api/unresolved':
                        # Order occurrences by physical page and native trace
                        # ordinal, never by lexicographic occurrence ID.
                        row=selected_document(q['doc'])
                        result = review_navigation(db,row)
                    elif url.path=='/api/list':
                        rows=catalogue.effective_rows(db,selected_document(q['doc']))
                        result=[public(r) for r in rows.values() if reviewable(r['char'])]
                    elif url.path=='/api/previews':
                        ids=q.get('ids','').split(',')
                        if len(ids)>50: raise ValueError('At most 50 previews')
                        doc=selected_document(q['doc'])
                        result={r['id']:json.loads(r['preview']) for r in db.execute('''SELECT g.id,g.preview FROM document_glyphs g WHERE g.preview IS NOT NULL AND g.id IN (SELECT value FROM json_each(?)) AND EXISTS (SELECT 1 FROM glyph_occurrences o WHERE o.doc=? AND o.glyph=g.id)''',(packed(ids),doc['id']))}
                    elif url.path=='/api/glyph':
                        key=q['id']
                        doc=selected_document(q['doc'])
                        corrections=catalogue.read_corrections(doc)
                        r=catalogue.effective_rows(db,doc,corrections,keys=[key]).get(key)
                        if not r: raise ValueError('Unknown glyph')
                        result=public(r)
                        ink=db.execute('SELECT preview,evidence FROM document_glyphs WHERE id=?',(key,)).fetchone()
                        result['preview']=json.loads(ink['preview']) if ink['preview'] else None
                        result['evidence']=json.loads(ink['evidence'])
                        result['pages']=[dict(x) for x in db.execute('SELECT o.doc,d.source,o.page,COUNT(*) AS count,MIN(o.occurrence) AS example FROM glyph_occurrences o JOIN glyph_documents d ON o.doc=d.id WHERE o.glyph=? AND o.doc=? GROUP BY o.doc,o.page ORDER BY d.source,o.page',(key,doc['id']))]
                        result['history']=[dict(at=x['at'],before=packed(x['before']),after=packed(x['after']),undone=x['undone']) for x in reversed(corrections['history']) if x['glyph']==key]
                    elif url.path=='/api/occurrences':
                        doc=selected_document(q['doc'])
                        result=[dict(x) for x in db.execute('SELECT occurrence,visual FROM glyph_occurrences WHERE glyph=? AND doc=? AND page=? ORDER BY occurrence',(q['id'],doc['id'],int(q['page'])))]
                    elif url.path == '/api/examples':
                        # First occurrence of each document, then other pages, then
                        # remaining occurrences. Return at most three records.
                        doc=selected_document(q['doc'])
                        start = max(0, int(q.get('start', 0)))
                        result = [dict(r) for r in db.execute("""
                            WITH ranked AS (
                              SELECT o.doc,d.source,o.page,o.occurrence,
                                ROW_NUMBER() OVER (PARTITION BY o.doc,o.page ORDER BY o.occurrence) AS within_page,
                                ROW_NUMBER() OVER (PARTITION BY o.doc ORDER BY o.page,o.occurrence) AS within_doc
                              FROM glyph_occurrences o JOIN glyph_documents d ON o.doc=d.id
                              WHERE o.glyph=? AND o.doc=?
                            )
                            SELECT doc,source,page,occurrence FROM ranked
                            ORDER BY CASE WHEN within_doc=1 THEN 0 WHEN within_page=1 THEN 1 ELSE 2 END,
                                     source,doc,page,occurrence LIMIT 3 OFFSET ?
                            """, (q['id'], doc['id'], start))]
                    elif url.path=='/api/last-batch':
                        history=catalogue.read_corrections(selected_document(q['doc']))['history']
                        result={'batch':next((r['batch'] for r in reversed(history) if not r['undone']),None)}
                    else:
                        self.reply({'error':'Not found'},404);return
                self.reply(result)
            except (ValueError,KeyError,TypeError,OSError,sqlite3.Error) as e:
                self.reply({'error':str(e)},400)
        ## @brief Route a read-only HTTP request.
        # @details Keep reviewer actions tied to the selected document and its current physical revision.
        # @param self Current instance and its local state.
        # @return None; effects are applied to the explicitly provided state or destination.
        def do_GET(self): self.route()
        ## @brief Route an HTTP request that may persist an explicit review action.
        # @details Keep reviewer actions tied to the selected document and its current physical revision.
        # @param self Current instance and its local state.
        # @return None; effects are applied to the explicitly provided state or destination.
        def do_POST(self): self.route(True)

    with closing(db), ThreadingHTTPServer(('127.0.0.1',8765),Handler) as server:
        print('Document and glyph review: http://127.0.0.1:8765/ (Ctrl+C to stop)',flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
    return 0
