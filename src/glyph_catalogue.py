"""Transient document indexes and the persistent reference-font dictionary."""
import hashlib
import json
import re
import sqlite3
import secrets
import time
import unicodedata

from functools import lru_cache
from copy import deepcopy
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_glyphs(
 id TEXT PRIMARY KEY, scope TEXT NOT NULL, font TEXT NOT NULL, gid INTEGER NOT NULL,
 original TEXT, preview TEXT, evidence TEXT);
CREATE TABLE IF NOT EXISTS glyph_documents(
 id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, source TEXT NOT NULL,
 size INTEGER NOT NULL, stamp INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS glyph_occurrences(
 doc TEXT NOT NULL, page INTEGER NOT NULL, occurrence TEXT NOT NULL,
 glyph TEXT NOT NULL, visual TEXT, bbox TEXT NOT NULL,
 PRIMARY KEY(doc,page,occurrence));
CREATE INDEX IF NOT EXISTS glyph_occurrences_identity ON glyph_occurrences(glyph,doc,page);
CREATE TABLE IF NOT EXISTS glyph_document_labels(
 doc TEXT NOT NULL, glyph TEXT NOT NULL, char TEXT, status TEXT NOT NULL,
 bold INTEGER, italic INTEGER, PRIMARY KEY(doc,glyph));
CREATE TABLE IF NOT EXISTS glyph_pages(
 doc TEXT NOT NULL, page INTEGER NOT NULL, offset INTEGER NOT NULL,
 length INTEGER NOT NULL, PRIMARY KEY(doc,page));
"""
REFERENCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS reference_faces (
 path TEXT, face_index INTEGER, family TEXT, style TEXT, fingerprint TEXT NOT NULL,
 units_per_em INTEGER, samples INTEGER, PRIMARY KEY(fingerprint, face_index));
CREATE TABLE IF NOT EXISTS reference_glyphs (
 fingerprint TEXT, face_index INTEGER, codepoint INTEGER, glyph_name TEXT,
 glyph_id INTEGER, outline TEXT, PRIMARY KEY(fingerprint, face_index, glyph_id, codepoint));
"""

## @brief Encode a value deterministically for stable catalogue storage.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param value Input value to inspect, normalize, serialize or store.
# @return Deterministic serialized representation of the supplied value.
def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


## @brief Calculate a stable digest for the supplied identity or outline.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param value Input value to inspect, normalize, serialize or store.
# @return Stable digest of the supplied identity value.
def digest(value):
    return hashlib.sha256(packed(value).encode('utf-8')).hexdigest()


## @brief Yield the renderer's existing nodes, without interpreting page layout.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param node Current semantic or scene node to traverse.
# @return Yields the matching records in traversal order; does not return a materialized collection.
def walk(node):
    """Yield the renderer's existing nodes, without interpreting page layout."""
    yield node
    for child in node['children']:
        yield from walk(child)


## @brief Retain the actual definition and any external definition dependencies.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param use Native SVG glyph use record associated with a physical occurrence.
# @param nodes Ordered collection of semantic or scene nodes.
# @param svg_ids Mapping of original scene identifiers to stable physical identities.
# @return Preview image bytes or data representation for the requested glyph.
def preview(use, nodes, svg_ids):
    """Retain the actual definition and any external definition dependencies."""
    if not use or use.get('definition_id') not in nodes or not use.get('transform'):
        return None
    definition = nodes[use['definition_id']]
    definitions, seen = [definition], set()
    for root in definitions:
        children = list(walk(root))
        seen.update(n['attributes'].get('id') for n in children)
        for node in children:
            for v in node['attributes'].values():
                # Only local SVG definition references are needed here.
                refs = re.findall(r'url\(#([^)]*)\)', v)
                if v.startswith('#') and v[1:] in svg_ids:
                    refs.append(v[1:])
                for ref in refs:
                    if ref in svg_ids and ref not in seen:
                        seen.add(ref)
                        definitions.append(svg_ids[ref])
    a = nodes[use['scene_id']]['attributes']
    return dict(definitions=definitions, name=use['definition'], transform=use['transform'][:4],
                fill=a.get('fill', '#000000'), stroke=a.get('stroke', 'none'))


## @brief Resolve the single persistent dictionary location.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param directory Directory containing the selected project data or catalogue.
# @param create Whether a missing local resource may be created.
# @return Path to the local glyph database.
def database_path(directory, create=False):
    """Resolve the single persistent dictionary location."""
    directory = Path(directory).resolve()
    if create:
        directory.mkdir(parents=True, exist_ok=True)
    return directory / 'glyphs.sqlite3'


## @brief Accept Unicode characters, ligatures and combining marks, not controls.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param value Input value to inspect, normalize, serialize or store.
# @return Boolean result of the stated condition.
def valid_text(value):
    """Accept Unicode characters, ligatures and combining marks, not controls."""
    return isinstance(value, str) and 1 <= len(value) <= 32 and all(
        unicodedata.category(c) not in ('Cc', 'Cs', 'Co', 'Cn') and c != '\ufffd'
        for c in value)


## @brief Open a SQLite catalogue connection with the expected row representation.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param database Path of the persistent glyph reference database.
# @return Open SQLite connection with the required row factory.
def connect(database):
    conn = sqlite3.connect(database, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


## @brief Migrate the old mixed database once, preserving a recovery copy.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param database Path of the persistent glyph reference database.
# @return None; effects are applied to the explicitly provided state or destination.
def prepare_reference(database):
    """Migrate the old mixed database once, preserving a recovery copy."""
    from contextlib import closing
    import sys
    with closing(connect(database)) as db, db:
        db.executescript(REFERENCE_SCHEMA)
        names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        obsolete=names & {'document_glyphs','glyph_documents','glyph_occurrences','glyph_document_labels',
                          'glyph_history','line_edits','line_bases','refresh_pending','glyph_pages'}
        if names-obsolete-{'reference_faces','reference_glyphs','reference_outline_index','reference_outline_faces','reference_raster_v1','reference_raster_v1_faces'}:
            raise ValueError('Unrecognised tables in glyph database; migrate manually')
        if not obsolete:
            return
        backup=Path(database).with_name('glyphs.v0.1-backup.sqlite3')
        if backup.exists():
            raise ValueError(f'Migration backup already exists: {backup}; retain it and resolve the old database')
        with closing(connect(backup)) as target:
            db.backup(target)
        if 'glyph_documents' in names and 'line_edits' in names:
            for record in db.execute('SELECT * FROM glyph_documents'):
                edits=[{k:r[k] for k in ('id','sheet','anchor','value','undone')}
                       for r in db.execute('SELECT * FROM line_edits WHERE doc=? ORDER BY id',(record['id'],))]
                if not edits:
                    continue
                if not Path(record['path']).is_file():
                    print(f'WARNING: moved/missing document: recover line edits from {backup}',file=sys.stderr)
                    continue
                data=deepcopy(read_corrections(record))
                if data.get('line_edits') and data['line_edits']!=edits:
                    raise ValueError('Conflicting line journals; migration backup retained')
                data['line_edits']=edits
                data['line_bases']={str(r['sheet']):dict(size=r['size'],stamp=r['stamp'],tree=json.loads(r['tree']))
                                    for r in db.execute('SELECT * FROM line_bases WHERE doc=?',(record['id'],))}
                write_corrections(record,data)
        for name in obsolete:
            db.execute('DROP TABLE "'+name.replace('"','""')+'"')
        db.commit()
        db.execute('VACUUM')
        print(f'DEX: migrated document data; recovery archive: {backup}',flush=True)


## @brief Locate physical JSON files under an output root, respecting explicit document selection.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param output Output destination for the requested operation.
# @param document Selected document or registered document record.
# @return Sorted paths for the selected physical output documents.
def physical_paths(output, document=None):
    root=Path(output).resolve()
    paths=sorted(p for p in root.rglob('physical.json')
                 if not any(q.startswith('.dex-stage-') for q in p.relative_to(root).parts))
    if document is not None:
        name=Path(document)
        stem=name.with_suffix('') if name.suffix.lower()=='.pdf' else name
        paths=[p for p in paths if (p.parent.relative_to(root)==stem or
                                    (len(stem.parts)==1 and p.parent.name==stem.name))]
        if len(paths)!=1:
            raise ValueError(f'{"Ambiguous" if paths else "No matching"} document: {document}')
    return paths


## @brief Build a disposable index; never persist document samples or occurrences.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param output Output destination for the requested operation.
# @param document Selected document or registered document record.
# @return Disposable in-memory document index.
def memory_index(output=None, document=None):
    """Build a disposable index; never persist document samples or occurrences."""
    db=sqlite3.connect(':memory:',check_same_thread=False)
    db.row_factory=sqlite3.Row
    db.executescript(SCHEMA)
    try:
        if output is not None:
            for path in physical_paths(output,document):
                catalogue_document(db,path)
    except BaseException:
        db.close()
        raise
    return db


## @brief Select registered documents belonging to an output directory.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param output Output destination for the requested operation.
# @return List of resulting values in the order established by the implementation.
def catalogued_documents(db, output):
    """Select registered documents belonging to an output directory.

    Paths are absolute and resolved when indexed for the current command.
    """
    root = Path(output).resolve()
    return [row for row in db.execute('SELECT * FROM glyph_documents ORDER BY path')
            if root in Path(row['path']).parents]


## @brief One selection rule for registered-document commands.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param record Registered document, glyph or dependency record for this operation.
# @param source Input document, source path or source metadata identifier.
# @return Boolean result of the stated condition.
def matches_source(record,source):
    """One selection rule for registered-document commands."""
    path=Path(record['path']).resolve()
    selected=Path(source).resolve()
    name=str(source).rstrip('/')
    return (selected==path or selected.is_dir() and selected in path.parents
            or record['source']==str(source) or record['source'].startswith(name+'/')
            or str(Path(source)).endswith('/'+record['source']))


## @brief Replace only the derived byte offsets; never duplicate page contents.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param doc Input document handle or selected registered document identifier.
# @param offsets Sequence of offsets locating physical page records.
# @return None; effects are applied to the explicitly provided state or destination.
def save_page_index(db, doc, offsets):
    """Replace only the derived byte offsets; never duplicate page contents."""
    db.execute('DELETE FROM glyph_pages WHERE doc=?', (doc,))
    db.executemany('INSERT INTO glyph_pages VALUES(?,?,?,?)',
                   ((doc, number, start, length) for number, start, length in offsets))


## @brief Index pre-upgrade JSON on first access, without invoking PDF extraction.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @return Physical page byte offsets for the registered document revision.
def page_index(db, document):
    """Index pre-upgrade JSON on first access, without invoking PDF extraction."""
    import pdf2json as reader
    reader.check_document(document)
    rows = db.execute('SELECT page,offset,length FROM glyph_pages WHERE doc=? ORDER BY page',
                      (document['id'],)).fetchall()
    if not rows:
        offsets = reader.index_pages(Path(document['path']))
        reader.check_document(document)
        save_page_index(db, document['id'], offsets)
        return offsets
    return [tuple(row) for row in rows]


## @brief Index one physical document; keep stable identities for local corrections.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param path File path or physical path record for the current operation.
# @param offsets Sequence of offsets locating physical page records.
# @param disabled Recognition switches that disable the named evidence sources.
# @param identity_path Optional canonical identity path distinct from the actual file location.
# @return Boolean result of the stated condition.
def catalogue_document(db, path, offsets=None, disabled=(), identity_path=None):
    """Index one physical document; keep stable identities for local corrections.

    The scene hashes identify the source independently of later Unicode edits.
    An exact embedded font program permits cross-document reuse with the same
    gid and original decoded identity; non-embedded/Type 3 fonts stay scoped.
    Never infer an identity for unrelated artwork.
    """
    stat = path.stat()
    if db.execute("SELECT 1 FROM glyph_documents WHERE path=? AND size=? AND stamp=?",
                  (str(path), stat.st_size, stat.st_mtime_ns)).fetchone():
        return False
    import pdf2json as reader
    scene_hashes=[]
    data, offsets = reader.physical_header(path, offsets, lambda p: scene_hashes.append(digest(p['scene'])))
    pages=lambda: (reader.read_page(dict(path=str(path),size=stat.st_size,stamp=stat.st_mtime_ns),o) for o in offsets)
    if data.get('format') != 'dex-physical':
        raise ValueError(f'{path}: run the glyph-association release of dex first')
    content = digest([data['source'], scene_hashes or [digest(p['scene']) for p in pages()]])
    # The content identity scopes opaque glyphs; a registration identifies a particular output.
    doc = digest([content, str(identity_path or path)])
    fonts = data.get('fonts', {})
    programs = {}
    for xref, entry in fonts.items():
        extracted = entry.get('extracted')
        if extracted and extracted[-1].get('base64'):
            programs[int(xref)] = digest(extracted[-1]['base64'])
    with db:
        # Replace occurrence locations; retain automatic labels for an unchanged source.
        for row in db.execute('SELECT id FROM glyph_documents WHERE path IN (?,?)',
                              (str(path),str(identity_path or path))).fetchall():
            db.execute('DELETE FROM glyph_occurrences WHERE doc=?', (row['id'],))
            db.execute('DELETE FROM glyph_pages WHERE doc=?', (row['id'],))
            if row['id']!=doc:
                db.execute('DELETE FROM glyph_document_labels WHERE doc=?',(row['id'],))
            db.execute('DELETE FROM glyph_documents WHERE id=?', (row['id'],))
        db.execute('INSERT INTO glyph_documents VALUES(?,?,?,?,?)',
                   (doc, str(path), data['source'], stat.st_size, stat.st_mtime_ns))
        save_page_index(db, doc, offsets)
        existing = {r[0] for r in db.execute('SELECT id FROM document_glyphs')}
        with_preview = {r[0] for r in db.execute('SELECT id FROM document_glyphs WHERE preview IS NOT NULL')}
        labels={}
        # Repeated occurrences of a font/gid/original character have exactly
        # the same identity. Memoize the existing digest, not its inputs' meaning.
        @lru_cache(maxsize=16384)
        def glyph_key(scope,gid,original):
            return digest([scope,gid,original])
        old={r['glyph']:dict(r) for r in db.execute('SELECT * FROM glyph_document_labels WHERE doc=?',(doc,))}
        for page in pages():
            nodes = {n['id']: n for n in walk(page['scene'])}
            svg_ids = {n['attributes']['id']: n for n in nodes.values() if 'id' in n['attributes']}
            uses = {u['scene_id']: u for u in page['glyph_uses']}
            occurrences = []
            for g in page['glyphs']:
                # Negative IDs are not independent painted characters.
                if g['glyph_id'] < 0:
                    continue
                u = uses.get(g.get('visual_id'))
                xref = g.get('font_xref')
                gid = g['glyph_id']
                # Relabel may change the effective Unicode, never its original
                # identity. This keeps previously approved keys stable.
                original = g.get('unicode_original', g.get('unicode'))
                if xref in programs and u:
                    scope = 'embedded font ' + programs[xref]
                elif xref is not None:
                    scope = f'document {content} · font {xref}'
                elif u:
                    scope = f'document {content} · page {page["number"]} · {u["svg_font"]}'
                else:
                    # Without a font resource or graphical link, do not equate
                    # ambiguous occurrences just because their IDs are equal.
                    scope = f'document {content} · occurrence {g["id"]}'
                key = glyph_key(scope, gid, original)
                if key not in existing:
                    sample = preview(u, nodes, svg_ids)
                    db.execute('INSERT INTO document_glyphs VALUES(?,?,?,?,?,?,?)',
                               (key, scope, g['font'], gid, original, packed(sample) if sample else None,
                                packed({'candidate': g.get('unicode_candidate'),
                                        'evidence': g.get('unicode_evidence'),
                                        'association': g.get('association')})))
                    existing.add(key)
                    if sample:
                        with_preview.add(key)
                elif u and key not in with_preview:
                    # A non-visible first occurrence must not hide later ink.
                    sample = preview(u,nodes,svg_ids)
                    if sample:
                        db.execute('UPDATE document_glyphs SET preview=? WHERE id=?',(packed(sample),key))
                        with_preview.add(key)
                occurrences.append((doc, page['number'], g['id'], key, g.get('visual_id'), packed(g['bbox'])))
                if key not in labels:
                    labels[key]=glyph_label(doc,key,g,fonts,old,disabled)
            db.executemany('INSERT INTO glyph_occurrences VALUES(?,?,?,?,?,?)', occurrences)
        db.execute('DELETE FROM glyph_document_labels WHERE doc=?',(doc,))
        db.executemany('INSERT INTO glyph_document_labels VALUES(?,?,?,?,?,?)',labels.values())
        if path.stat().st_mtime_ns != stat.st_mtime_ns or path.stat().st_size != stat.st_size:
            raise ValueError(f'{path} changed during indexing; run dex run again')
    return True



## @brief Derive a glyph label and identity from source evidence, stored decisions and enabled
#   recognisers.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param doc Input document handle or selected registered document identifier.
# @param key Stable field or record identifier.
# @param g Physical glyph or object to inspect.
# @param fonts Mapping of PDF font references to the extracted font information.
# @param old Existing recognition records used to recover stable identities.
# @param disabled Recognition switches that disable the named evidence sources.
# @return Tuple of the computed values in the order established by the implementation.
def glyph_label(doc,key,g,fonts,old,disabled=()):
    char=g.get('unicode')
    status=g.get('unicode_source') or ('From document' if char is not None else 'Unidentified')
    style=g.get('label') or {}
    flags=g.get('flags',0)
    kind=fonts.get(str(g.get('font_xref')),{}).get('record',[None,None,None])[2]
    bold,italic=(int(bool(flags&16)),int(bool(flags&2))) if kind and kind!='Type3' else (None,None)
    if char is None and g.get('empty_ink') and g['bbox'][2]>g['bbox'][0]:
        char,status=' ','From geometry'
    method={'GLM-OCR':'o','Tesseract':'t','Reference outline':'d'}.get(old.get(key,{}).get('status'))
    if char is None and method is not None and method not in disabled:
        char,status=old[key]['char'],old[key]['status']
    return doc,key,char,status,style.get('bold',bold),style.get('italic',italic)


## @brief Retrieve the registered base glyph rows for a document and optional identity subset.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param keys Optional subset of stable identities to retrieve.
# @return Mapping of the resulting fields.
def base_rows(db, document, keys=None):
    sql="""SELECT g.id,g.scope,g.font,g.gid,g.original,g.preview IS NOT NULL AS has_preview,
                  l.char,l.status,l.bold,l.italic"""
    join=""" FROM glyph_document_labels l JOIN document_glyphs g ON g.id=l.glyph"""
    if keys is None:
        sql+= ",COUNT(o.occurrence) AS uses"+join+"""
            JOIN glyph_occurrences o ON o.doc=l.doc AND o.glyph=l.glyph
            WHERE l.doc=? GROUP BY g.id"""
        args=(document['id'],)
    else:
        sql+=join+" WHERE l.doc=? AND l.glyph IN (SELECT value FROM json_each(?))"
        args=(document['id'],packed(list(keys)))
    return {r['id']:dict(r) for r in db.execute(sql,args)}


class LocalOCR:
    """Recover service availability at document boundaries; never cache a failed answer."""
    ## @brief Initialize the document OCR client and its connection state.
    # @details Keep recognition evidence, stable identities and document-local review decisions distinct.
    # @param self Current instance and its local state.
    # @return None; effects are applied to the explicitly provided state or destination.
    def __init__(self):
        self.available=True
        self.calls=0
        self.seconds=0
        self.last_raw=None
        self.last_error=None

    ## @brief Reset document-local OCR state without destroying shared reference data.
    # @details Keep recognition evidence, stable identities and document-local review decisions distinct.
    # @param self Current instance and its local state.
    # @return None; effects are applied to the explicitly provided state or destination.
    def begin_document(self):
        from urllib.request import Request, build_opener, ProxyHandler
        self.last_error=None
        try:
            with build_opener(ProxyHandler({})).open(Request('http://127.0.0.1:11434/api/tags'),timeout=5) as response:
                models=json.load(response)['models']
            self.available=any(m.get('name',m.get('model','')).split(':')[0]=='glm-ocr' for m in models)
            if not self.available:
                self.last_error='glm-ocr model not installed'
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as error:
            self.available=False
            self.last_error=str(error)
        if not self.available:
            import sys
            print(f'WARNING: local GLM-OCR unavailable for this document: {self.last_error}',file=sys.stderr)

    ## @brief Perform recognition using the currently enabled evidence sources and acceptance conditions.
    # @details Keep recognition evidence, stable identities and document-local review decisions distinct.
    # @param self Current instance and its local state.
    # @param png Encoded PNG crop of the relevant glyph or region.
    # @return OCR response for the isolated PNG crop, or no usable result.
    def recognise(self,png):
        import base64
        import sys
        from urllib.request import Request, build_opener, ProxyHandler
        from glyph_recognition import glyph_text
        self.last_raw=None;self.last_error=None
        if not self.available:
            return None
        self.calls+=1
        start=time.monotonic()
        body=dict(model='glm-ocr',stream=False,options={'temperature':0},
                  messages=[dict(role='user',content='Text Recognition:',
                                 images=[base64.b64encode(png).decode('ascii')])])
        try:
            request=Request('http://127.0.0.1:11434/api/chat',data=packed(body).encode(),
                            headers={'Content-Type':'application/json'})
            with build_opener(ProxyHandler({})).open(request,timeout=120) as response:
                self.last_raw=json.load(response)['message']['content'].strip()
            return glyph_text(self.last_raw)
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as error:
            self.available=False
            self.last_error=str(error)
            print(f'WARNING: local GLM-OCR interrupted: {error}; retry on next document',file=sys.stderr)
            return None
        finally:
            self.seconds+=time.monotonic()-start


## @brief Run the recognition cascade for the catalogue's pending document glyphs.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param source Input document, source path or source metadata identifier.
# @param ocr Configured OCR client for the current recognition run.
# @param languages Configured OCR language selection.
# @param tesseract Whether the Tesseract recognizer is enabled, or its supplied client.
# @param diagnostics Whether detailed recognition diagnostics are enabled.
# @return Recognition statistics for the requested document.
def recognise_document(db,document,source,ocr,languages='eng',tesseract=True,diagnostics=False):
    from glyph_attempts import recognise
    import sys
    return recognise(sys.modules[__name__],db,document,source,ocr,languages,tesseract,diagnostics)


# One document-local owner for edits, revisions and undo.
## @brief Read a correction file using its file revision as the cache key.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param path File path or physical path record for the current operation.
# @param inode File inode included in a revision-sensitive cache identity.
# @param stamp File modification timestamp used in revision checks.
# @param size Size value or number of elements supplied by the caller.
# @return Decoded document-local correction record cached by file identity.
@lru_cache(maxsize=32)
def cached_corrections(path, inode, stamp, size):
    return json.loads(path.read_text(encoding='utf-8'))


## @brief Load document-local corrections, preserving the empty initial state when none exist.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param document Selected document or registered document record.
# @return Decoded document-local correction journal or empty initial correction state.
def read_corrections(document):
    path=Path(document['path']).with_name('corrections.json')
    try:
        st=path.stat()
    except FileNotFoundError:
        return dict(document=document['id'],glyphs={},revisions={},history=[])
    data=cached_corrections(path,st.st_ino,st.st_mtime_ns,st.st_size)
    if data.get('document')!=document['id']:
        raise ValueError(f'{path}: corrections belong to a different document')
    return data


## @brief Hash the glyph correction state to detect a changed semantic layout.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param data Structured request, response or persistent record for the operation.
# @return Digest representing the glyph correction state.
def correction_digest(data):
    return digest(data['glyphs']) if data['glyphs'] else None


## @brief Hash the semantic line corrections separately from glyph corrections.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param data Structured request, response or persistent record for the operation.
# @return Digest representing the line correction state.
def line_digest(data):
    active={(r['sheet'],r['anchor']):r['value'] for r in data.get('line_edits',[]) if not r['undone']}
    return digest(sorted((sheet,anchor,value) for (sheet,anchor),value in active.items())) if active else None


## @brief Combine base glyph evidence with the effective document-local correction records.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param corrections Effective document-local correction journal.
# @param keys Optional subset of stable identities to retrieve.
# @return Mapping of glyph identities to rows including their effective corrections.
def effective_rows(db,document,corrections=None,keys=None):
    data=read_corrections(document) if corrections is None else corrections
    rows=base_rows(db,document,keys)
    for key,row in rows.items():
        row.update(data['glyphs'].get(key,{}),revision=data['revisions'].get(key,0))
    return rows


## @brief Resolve saved glyph corrections to exact physical occurrence IDs.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param changes Set of explicit changes to apply.
# @return Mapping of physical occurrence IDs to the corresponding local corrections.
def occurrence_overrides(db,document,changes):
    result={}
    matched=set()
    for r in db.execute('SELECT page,occurrence,glyph FROM glyph_occurrences WHERE doc=?',(document['id'],)):
        if r['glyph'] in changes:
            result.setdefault(r['page'],{})[r['occurrence']]=changes[r['glyph']]
            matched.add(r['glyph'])
    if matched!=set(changes):
        raise ValueError('Corrections contain unregistered glyphs; review the document again')
    return result


## @brief Apply effective glyph labels without disturbing original geometry or physical identities.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param page Physical page record containing original objects and displayed geometry.
# @param changes Set of explicit changes to apply.
# @return None; effects are applied to the explicitly provided state or destination.
def apply_overrides(page,changes):
    if changes:
        page['_profiles_invalid']=True
    for g in page['glyphs']:
        change=changes.get(g['id'])
        if not change:
            continue
        if 'char' in change:
            g['unicode']=change['char']
        if 'status' in change:
            g['unicode_source']=change['status']
        for k in ('bold','italic'):
            if k in change:
                g.setdefault('label',{})[k]=change[k]
                if change[k] is not None:
                    g['label']['style_corrected']=True


## @brief Apply explicit local overrides to temporary parser input.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param physical Physical JSON record or document header supplied by the caller.
# @param corrections Effective document-local correction journal.
# @return Physical document with effective document-local glyph corrections applied.
def corrected_physical(db,document,physical,corrections):
    """Apply explicit local overrides to temporary parser input."""
    changes=occurrence_overrides(db,document,corrections['glyphs'])
    for page in physical['pages']:
        apply_overrides(page,changes.get(page['number'],{}))
    return physical


## @brief Atomically persist the document-local correction journal.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param document Selected document or registered document record.
# @param data Structured request, response or persistent record for the operation.
# @return None; effects are applied to the explicitly provided state or destination.
def write_corrections(document,data):
    from emitter import atomic_json
    atomic_json(Path(document['path']).with_name('corrections.json'),data)
    cached_corrections.cache_clear()


## @brief Update a glyph correction and advance its optimistic revision.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param data Structured request, response or persistent record for the operation.
# @param key Stable field or record identifier.
# @param value Input value to inspect, normalize, serialize or store.
# @return None; effects are applied to the explicitly provided state or destination.
def set_override(data,key,value):
    if value:
        data['glyphs'][key]=value
    else:
        data['glyphs'].pop(key,None)
    data['revisions'][key]=data['revisions'].get(key,0)+1


## @brief Validate all members, then atomically publish one local batch.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param entries Explicit batch entries to validate and commit.
# @return Batch ID and count of successfully saved glyph corrections.
def mutate(db,document,entries):
    """Validate all members, then atomically publish one local batch."""
    if not isinstance(entries,list) or not 1<=len(entries)<=500:
        raise ValueError('Select 1–500 glyphs per batch')
    if len({e['id'] for e in entries})!=len(entries):
        raise ValueError('Duplicate glyph in batch')
    db.execute('BEGIN IMMEDIATE')
    with db:
        from pdf2json import check_document
        check_document(document)
        data=deepcopy(read_corrections(document))
        rows=effective_rows(db,document,data,{e["id"] for e in entries})
        batch=secrets.token_hex(12)
        for e in entries:
            key=e['id'];row=rows.get(key)
            if not row or row['revision']!=e['revision']:
                raise ValueError('Glyph changed or is outside this document; refresh before saving')
            before=data['glyphs'].get(key,{})
            after=dict(before)
            if 'char' in e:
                value=e['char']
                if value is not None and not valid_text(value):
                    raise ValueError('Enter 1–32 valid Unicode characters')
                after.update(char=value,status='Human verified' if value is not None else 'Unidentified')
            elif e.get('approve'):
                if row['char'] is None:
                    raise ValueError('Assign a character before approving an unidentified glyph')
                after.update(char=row['char'],status='Human verified')
            for k in ('bold','italic'):
                if k in e:
                    if e[k] not in (True,False,None):
                        raise ValueError('Invalid style')
                    after[k]=e[k]
            set_override(data,key,after)
            data['history'].append(dict(batch=batch,glyph=key,at=time.time(),before=before,after=after,undone=False))
        write_corrections(document,data)
    return dict(batch=batch,count=len(entries))


## @brief Reverse an eligible saved correction batch using its recorded prior values.
# @details Keep recognition evidence, stable identities and document-local review decisions distinct.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param body Body-region recognition context.
# @return Result describing the reversed correction batch.
def undo(db,document,body):
    db.execute('BEGIN IMMEDIATE')
    with db:
        from pdf2json import check_document
        check_document(document)
        data=deepcopy(read_corrections(document))
        active=[r for r in data['history'] if not r['undone']]
        if 'glyph' in body:
            rows=[r for r in active if r['glyph']==body['glyph']][-1:]
        else:
            rows=[r for r in active if r['batch']==body['batch']]
        if not rows:
            raise ValueError('No change to undo')
        for r in rows:
            key=r['glyph']
            if next(x for x in reversed(active) if x['glyph']==key) is not r:
                raise ValueError('A newer change exists; undo it first')
            set_override(data,key,r['before'])
            r['undone']=True
        write_corrections(document,data)
    return dict(count=len(rows))
