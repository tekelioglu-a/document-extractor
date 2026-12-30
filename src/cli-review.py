"""Review the physical glyph catalogue, without OCR or document regeneration.

Read existing document glyph records from glyphs.sqlite3.
A character identity is distinct from a placement and from a typography override.
Exact embedded font programs can share a glyph identity; opaque fonts are scoped
to the document/font resource (or page-local SVG font if the resource is unknown).
Conflicting document Unicode values are kept distinct. Do not group by glyph ID
alone or by visual similarity. The original renderer tree is never changed.
Both review modes read indexed pages from the same physical JSON.
Human corrections and undo history are committed in SQLite, one batch at a time.
No old recognition code, OCR, formula parsing or automatic regeneration is used.
"""
import json
import re
from threading import Lock
from emitter import atomic_json, read_layout as layout_data, layout_digest
import secrets
import sqlite3
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from contextlib import closing
from urllib.parse import parse_qs, urlsplit

from importlib import import_module
catalogue = import_module('glyph-catalogue')
from pdf2json import read_page, check_document
import line_review

# All dictionary access uses the common catalogue.
SCHEMA, packed, connect, catalogued_documents = (
    catalogue.SCHEMA, catalogue.packed, catalogue.connect, catalogue.catalogued_documents)


def unicode_name(text):
    return ' + '.join(unicodedata.name(c, f'U+{ord(c):04X}') for c in text) if text is not None else '—'


def reviewable(char):
    return char is None or not char.isspace()


def public(row):
    result = dict(row)
    result['name'] = unicode_name(result['char'])
    result['reviewable'] = reviewable(result['char'])
    return result


def registered_page(db, document, number):
    """One page reader for both document and occurrence review."""
    offsets = catalogue.page_index(db, document)
    if not 1 <= number <= len(offsets):
        raise ValueError('Page outside document')
    # Include current dictionary decisions as a read-only preview. Glyph refresh
    # remains the only operation that writes those decisions to JSON.
    rows = list(db.execute("""SELECT o.occurrence,g.id,g.char,g.bold,g.italic,g.revision
        FROM glyph_occurrences o JOIN document_glyphs g ON g.id=o.glyph
        WHERE o.doc=? AND o.page=?""", (document['id'], number)))
    identities = {r['occurrence']: r['id'] for r in rows}
    labels = {r['id']: dict(r) for r in rows}
    for label in labels.values():
        label.pop('occurrence')
        label['reviewable'] = reviewable(label['char'])
    data=layout_data(document)
    sheet=next((p for p in data.get('document',{}).get('children',[]) if p.get('type')=='physical_page' and p['number']==number),None)
    return dict(source=document['source'], count=len(offsets),
                page=read_page(document, offsets[number-1]), identities=identities, labels=labels,
                layout=sheet,line_review=line_review.status(db,document,data))


def layout_sheets(document):
    return {p['number']:p for p in layout_data(document).get('document',{}).get('children',[]) if p.get('type')=='physical_page'}


def review_navigation(db, document):
    """One viewport per logical page, without changing physical occurrence IDs."""
    sheets=layout_sheets(document)
    views=[]; owners={}; first={}
    def occurrences(node):
        yield from node.get('objects',[])
        yield from node.get('unassigned_glyphs',[])
        for child in node['children']:
            yield from occurrences(child)
    for number,_,_ in catalogue.page_index(db,document):
        sheet=sheets.get(number)
        first[number]=len(views)
        pages=sheet['children'] if sheet else [None]
        for page in pages:
            box=page['bbox'] if page else None
            label=str(number)
            if page and box!=sheet['bbox']:
                label+='-b' if box[0]>=(sheet['bbox'][0]+sheet['bbox'][2])/2 else '-a'
            if len(pages)>1:
                owners.update(((number,g),len(views)) for g in occurrences(page))
            views.append(dict(page=number,label=label,bbox=box,logical=page['number'] if page else None,
                              total=0,unresolved=0,unique_unknown=0))
    unknown=[[] for _ in views]
    # The parser owns the split; use its occurrence memberships, not a second
    # geometry heuristic. Sheet-only records stay reachable on the first view.
    for r in db.execute("""SELECT o.page,o.occurrence,o.glyph,g.char IS NULL AS unresolved
        FROM glyph_occurrences o JOIN document_glyphs g ON g.id=o.glyph WHERE o.doc=?
        ORDER BY o.page,CAST(substr(o.occurrence,instr(o.occurrence,'-g')+2) AS INTEGER)
        """,(document['id'],)):
        i=owners.get((r['page'],r['occurrence']),first[r['page']])
        views[i]['total']+=1
        if r['unresolved']:
            views[i]['unresolved']+=1
            unknown[i].append(dict(page=r['page'],occurrence=r['occurrence'],glyph=r['glyph'],view=i+1))
    for v,rows in zip(views,unknown):
        v['unique_unknown']=len({r['glyph'] for r in rows})
    rows=[r for bucket in unknown for r in bucket]
    return dict(views=views,occurrences=rows,distinct=len({r['glyph'] for r in rows}))


def grammar_productions(markdown):
    """Extract documented productions from Markdown's ANTLR code fences."""
    grammar='\n'.join(re.findall(r'^```antlr\s*\n(.*?)^```[ \t]*$',markdown,re.M|re.S))
    return dict(re.findall(r'^([a-z_]+)\s*\n\s*:(.*?);',grammar,re.M|re.S))


def layout_tree(grammar, classes):
    """Project the grammar onto visible classes at their shallowest rank."""
    productions=grammar_productions(grammar)
    def children(name,trail=()):
        body=productions.get(name,'')
        names=re.findall(r'[a-z_]+',body)
        if '|' in body and all(len(re.findall(r'[a-z_]+',part))==1 for part in body.split('|')):
            names.sort()
        for n in names:
            if n in classes:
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


def review(directory, output, config_path=None):
    """Serve the existing dictionary; retrieve page context only on request."""
    database=catalogue.database_path(directory)
    if not database.is_file():
        raise ValueError('No glyph database; run dex run first')
    with closing(connect(database)) as db, db:
        db.executescript(SCHEMA)
        # Restrict the catalogue to the selected output corpus using stored
        # paths only. No directory traversal or document reads at startup.
        active_paths = [r['path'] for r in catalogued_documents(db, output)]
    if not active_paths:
        raise ValueError('No catalogued documents in this output; run dex run first')
    token=secrets.token_urlsafe(24)
    config_path=Path(config_path or Path(__file__).resolve().parent.parent/'dex.conf')
    config_lock=Lock()
    def preferences(update=None):
        with config_lock:
            config=json.loads(config_path.read_text(encoding='utf-8'))
            classes=config.get('reviewer',{}).get('layout_classes',{})
            # Rename saved palette keys once; retain the user's colours,
            # patterns, opacity and enabled state, not a new default.
            renamed=False
            for old,new in (('subfigure','image'),('subfigure_marker','image_marker'),
                            ('figure_text_label','figure_text')):
                if old in classes:
                    classes.setdefault(new,classes.pop(old))
                    renamed=True
            if renamed:
                atomic_json(config_path,config)
            def normalized(value):
                if not isinstance(value,dict) or not {'enabled','color'}<=set(value) or set(value)-{'enabled','color','pattern','opacity'}:
                    raise ValueError('Invalid layout preference')
                value={'pattern':'none','opacity':35,**value}
                if type(value['enabled']) is not bool or not re.fullmatch(r'#[0-9a-fA-F]{6}',str(value['color'])):
                    raise ValueError('Invalid layout preference')
                if min(int(value['color'][i:i+2],16) for i in (1,3,5))<150:
                    raise ValueError('Select a light colour')
                if value['pattern'] not in ('none','dots','circles','herringbone','pinstripe','diagonal','broken-pinstripe','broken-diagonal','crosses') or type(value['opacity']) is not int or not 0<=value['opacity']<=100:
                    raise ValueError('Invalid layout pattern or opacity')
                return value
            if update is not None:
                if not isinstance(update,dict) or set(update)!=set(classes):
                    raise ValueError('Unknown layout class')
                classes={name:normalized(value) for name,value in update.items()}
                config.setdefault('reviewer',{})['layout_classes']=classes
                atomic_json(config_path,config)
            return {name:normalized(value) for name,value in classes.items()}
    source=Path(__file__).parent
    tree=layout_tree((source.parent/'grammar.md').read_text(encoding='utf-8'),preferences())
    html=(source/'review.html').read_text(encoding='utf-8').replace('__LAYOUT_TREE__',json.dumps(tree)).replace('__SCENE_JS__',(source/'scene.js').read_text(encoding='utf-8')).replace('__TOKEN__',token)

    class Handler(BaseHTTPRequestHandler):
        def reply(self,data,status=200,kind='application/json; charset=utf-8'):
            out=(packed(data) if kind.startswith('application/json') else data).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type',kind)
            self.send_header('Content-Length',str(len(out)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.end_headers()
            self.wfile.write(out)
        def log_message(self,*args):
            pass
        def route(self,post=False):
            # No remote origin or DNS rebinding access to the local dictionary.
            if self.headers.get('Host') not in ('127.0.0.1:8765','localhost:8765'):
                self.reply({'error':'Local access only'},403);return
            try:
                url=urlsplit(self.path)
                q={k:v[0] for k,v in parse_qs(url.query).items()}
                if not post and url.path=='/':
                    self.reply(html,kind='text/html; charset=utf-8');return
                with closing(connect(database)) as db, db:
                    active_paths = [r['path'] for r in catalogued_documents(db, output)]
                    if post:
                        if self.headers.get('X-Glyph-Session')!=token:
                            self.reply({'error':'Invalid session'},403);return
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<size<=2_000_000:
                            raise ValueError('Invalid request size')
                        body=json.loads(self.rfile.read(size))
                        if url.path=='/api/save': result=catalogue.mutate(db,body['entries'])
                        elif url.path=='/api/undo': result=catalogue.undo(db,body)
                        elif url.path=='/api/layout-preferences': result=preferences(body)
                        elif url.path=='/api/line-review':
                            db.execute('BEGIN IMMEDIATE')
                            row=db.execute('SELECT * FROM glyph_documents WHERE id=?',(body['doc'],)).fetchone()
                            if not row or row['path'] not in active_paths:
                                raise ValueError('Unknown document in this output')
                            check_document(row)
                            data=layout_data(row)
                            if not data:
                                raise ValueError('No current page-layout.json; run dex page-layout')
                            result=line_review.save(db,row,data,body)
                        else: raise ValueError('Unknown action')
                    elif url.path == '/api/layout-preferences':
                        result=preferences()
                    elif url.path == '/api/documents':
                        result = [dict(id=r['id'], source=r['source'])
                                  for r in catalogued_documents(db, output)]
                    elif url.path == '/api/page':
                        row = db.execute('SELECT * FROM glyph_documents WHERE id=?', (q['doc'],)).fetchone()
                        if not row or row['path'] not in active_paths:
                            raise ValueError('Unknown document in this output')
                        result = registered_page(db, row, int(q['page']))
                    elif url.path in ('/api/rag','/api/rag-export'):
                        row=db.execute('SELECT * FROM glyph_documents WHERE id=?',(q['doc'],)).fetchone()
                        if not row or row['path'] not in active_paths:
                            raise ValueError('Unknown document in this output')
                        result=layout_data(row)
                        if not result:
                            raise ValueError('No current page-layout.json; run dex page-layout')
                        if url.path=='/api/rag-export':
                            check_document(row)
                            path=Path(row['path']).with_name('rag.json')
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
                        row = db.execute('SELECT * FROM glyph_documents WHERE id=?',(q['doc'],)).fetchone()
                        if not row or row['path'] not in active_paths:
                            raise ValueError('Unknown document in this output')
                        result = review_navigation(db,row)
                    elif url.path=='/api/list':
                        result=[public(r) for r in db.execute('''SELECT g.id,g.scope,g.font,g.gid,g.original,g.char,g.status,g.bold,g.italic,g.revision,g.preview IS NOT NULL AS has_preview,COUNT(o.occurrence) AS uses
                            FROM document_glyphs g JOIN glyph_occurrences o ON g.id=o.glyph JOIN glyph_documents d ON d.id=o.doc WHERE d.path IN (SELECT value FROM json_each(?)) GROUP BY g.id''',(packed(active_paths),)) if reviewable(r['char'])]
                    elif url.path=='/api/unicode-names':
                        chars=q.get('chars','')
                        if len(chars)>1024:
                            raise ValueError('Too many Unicode characters')
                        result={c:unicode_name(c) for c in chars}
                    elif url.path=='/api/previews':
                        ids=q.get('ids','').split(',')
                        if len(ids)>50: raise ValueError('At most 50 previews')
                        result={r['id']:json.loads(r['preview']) for r in db.execute('SELECT id,preview FROM document_glyphs WHERE preview IS NOT NULL AND id IN ('+','.join('?' for _ in ids)+')',ids)}
                    elif url.path=='/api/glyph':
                        key=q['id']
                        r=db.execute('SELECT * FROM document_glyphs WHERE id=?',(key,)).fetchone()
                        if not r: raise ValueError('Unknown glyph')
                        result=public(r)
                        result['preview']=json.loads(r['preview']) if r['preview'] else None
                        result['evidence']=json.loads(r['evidence'])
                        result['pages']=[dict(x) for x in db.execute('SELECT o.doc,d.source,o.page,COUNT(*) AS count,MIN(o.occurrence) AS example FROM glyph_occurrences o JOIN glyph_documents d ON o.doc=d.id WHERE o.glyph=? AND d.path IN (SELECT value FROM json_each(?)) GROUP BY o.doc,o.page ORDER BY d.source,o.page',(key,packed(active_paths)))]
                        result['history']=[dict(x) for x in db.execute('SELECT at,before,after,undone FROM glyph_history WHERE glyph=? ORDER BY id DESC',(key,))]
                    elif url.path=='/api/occurrences':
                        result=[dict(x) for x in db.execute('SELECT occurrence,visual FROM glyph_occurrences WHERE glyph=? AND doc=? AND page=? ORDER BY occurrence',(q['id'],q['doc'],int(q['page'])))]
                    elif url.path == '/api/examples':
                        # First occurrence of each document, then other pages, then
                        # remaining occurrences. Return at most three records.
                        start = max(0, int(q.get('start', 0)))
                        result = [dict(r) for r in db.execute("""
                            WITH ranked AS (
                              SELECT o.doc,d.source,o.page,o.occurrence,
                                ROW_NUMBER() OVER (PARTITION BY o.doc,o.page ORDER BY o.occurrence) AS within_page,
                                ROW_NUMBER() OVER (PARTITION BY o.doc ORDER BY o.page,o.occurrence) AS within_doc
                              FROM glyph_occurrences o JOIN glyph_documents d ON o.doc=d.id
                              WHERE o.glyph=? AND d.path IN (SELECT value FROM json_each(?))
                            )
                            SELECT doc,source,page,occurrence FROM ranked
                            ORDER BY CASE WHEN within_doc=1 THEN 0 WHEN within_page=1 THEN 1 ELSE 2 END,
                                     source,doc,page,occurrence LIMIT 3 OFFSET ?
                            """, (q['id'], packed(active_paths), start))]
                    elif url.path=='/api/last-batch':
                        row=db.execute('SELECT batch FROM glyph_history WHERE NOT undone ORDER BY id DESC LIMIT 1').fetchone()
                        result={'batch':row[0] if row else None}
                    else:
                        self.reply({'error':'Not found'},404);return
                self.reply(result)
            except (ValueError,KeyError,TypeError,OSError,sqlite3.Error) as e:
                self.reply({'error':str(e)},400)
        def do_GET(self): self.route()
        def do_POST(self): self.route(True)

    with ThreadingHTTPServer(('127.0.0.1',8765),Handler) as server:
        print('Document and glyph review: http://127.0.0.1:8765/ (Ctrl+C to stop)',flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
    return 0
