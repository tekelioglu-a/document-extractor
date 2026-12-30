"""Persistent glyph catalogue shared by extraction and review.

Only extraction populates document identities and occurrences. The reviewer
uses the same schema and connection helpers without scanning output files.
"""
import hashlib
import json
import re
import sqlite3
import secrets
import time
import unicodedata
from importlib import import_module
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_glyphs(
 id TEXT PRIMARY KEY, scope TEXT NOT NULL, font TEXT NOT NULL, gid INTEGER NOT NULL,
 original TEXT, char TEXT, status TEXT NOT NULL, bold INTEGER, italic INTEGER,
 preview TEXT, evidence TEXT, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS glyph_documents(
 id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, source TEXT NOT NULL,
 size INTEGER NOT NULL, stamp INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS glyph_occurrences(
 doc TEXT NOT NULL, page INTEGER NOT NULL, occurrence TEXT NOT NULL,
 glyph TEXT NOT NULL, visual TEXT, bbox TEXT NOT NULL,
 PRIMARY KEY(doc,page,occurrence));
CREATE INDEX IF NOT EXISTS glyph_occurrences_identity ON glyph_occurrences(glyph,doc,page);
CREATE TABLE IF NOT EXISTS glyph_history(
 id INTEGER PRIMARY KEY, batch TEXT NOT NULL, glyph TEXT NOT NULL,
 at REAL NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL, undone INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS glyph_history_identity ON glyph_history(glyph,id);
CREATE TABLE IF NOT EXISTS line_edits(
 id INTEGER PRIMARY KEY, doc TEXT NOT NULL, sheet INTEGER NOT NULL,
 anchor TEXT NOT NULL, value TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS line_edits_document ON line_edits(doc,sheet,id);
CREATE TABLE IF NOT EXISTS line_bases(
 doc TEXT NOT NULL, sheet INTEGER NOT NULL, size INTEGER NOT NULL,
 stamp INTEGER NOT NULL, tree TEXT NOT NULL, PRIMARY KEY(doc,sheet));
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

def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def digest(value):
    return hashlib.sha256(packed(value).encode('utf-8')).hexdigest()


def walk(node):
    """Yield the renderer's existing nodes, without interpreting page layout."""
    yield node
    for child in node['children']:
        yield from walk(child)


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


def database_path(directory, create=False):
    """Resolve the single persistent dictionary location."""
    directory = Path(directory).resolve()
    if create:
        directory.mkdir(parents=True, exist_ok=True)
    return directory / 'glyphs.sqlite3'


def valid_text(value):
    """Accept Unicode characters, ligatures and combining marks, not controls."""
    return isinstance(value, str) and 1 <= len(value) <= 32 and all(
        unicodedata.category(c) not in ('Cc', 'Cs', 'Co', 'Cn') and c != '\ufffd'
        for c in value)


def connect(database):
    conn = sqlite3.connect(database, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def catalogued_documents(db, output):
    """Select registered documents belonging to an output directory.

    Paths are absolute and resolved when registered. Use the database rather
    than walking the filesystem, so review and glyph-refresh select the same corpus.
    """
    root = Path(output).resolve()
    return [row for row in db.execute('SELECT * FROM glyph_documents ORDER BY path')
            if root in Path(row['path']).parents]


def matches_source(record,source):
    """One selection rule for registered-document commands."""
    path=Path(record['path']).resolve()
    selected=Path(source).resolve()
    name=str(source).rstrip('/')
    return (selected==path or selected.is_dir() and selected in path.parents
            or record['source']==str(source) or record['source'].startswith(name+'/')
            or str(Path(source)).endswith('/'+record['source']))


def save_page_index(db, doc, offsets):
    """Replace only the derived byte offsets; never duplicate page contents."""
    db.execute('DELETE FROM glyph_pages WHERE doc=?', (doc,))
    db.executemany('INSERT INTO glyph_pages VALUES(?,?,?,?)',
                   ((doc, number, start, length) for number, start, length in offsets))


def page_index(db, document):
    """Index pre-upgrade JSON on first access, without invoking PDF extraction."""
    reader = import_module('pdf2json')
    reader.check_document(document)
    rows = db.execute('SELECT page,offset,length FROM glyph_pages WHERE doc=? ORDER BY page',
                      (document['id'],)).fetchall()
    if not rows:
        offsets = reader.index_pages(Path(document['path']))
        reader.check_document(document)
        save_page_index(db, document['id'], offsets)
        return offsets
    return [tuple(row) for row in rows]


def catalogue_document(db, path, offsets=None):
    """Index one immutable physical document; retain prior manual decisions.

    The scene hashes identify the source independently of later Unicode edits.
    An exact embedded font program permits cross-document reuse with the same
    gid and original decoded identity; non-embedded/Type 3 fonts stay scoped.
    Never infer an identity for unrelated artwork.
    """
    stat = path.stat()
    if db.execute("SELECT 1 FROM glyph_documents WHERE path=? AND size=? AND stamp=?",
                  (str(path), stat.st_size, stat.st_mtime_ns)).fetchone():
        return False
    reader = import_module('pdf2json')
    data = reader.read_document(path)
    if data.get('format') != 'dex-physical' or any('glyph_uses' not in p for p in data['pages']):
        raise ValueError(f'{path}: run the glyph-association release of dex first')
    content = digest([data['source'], [digest(p['scene']) for p in data['pages']]])
    # The content identity scopes opaque glyphs; a registration identifies a particular output.
    doc = digest([content, str(path)])
    fonts = data.get('fonts', {})
    programs = {}
    for xref, entry in fonts.items():
        extracted = entry.get('extracted')
        if extracted and extracted[-1].get('base64'):
            programs[int(xref)] = digest(extracted[-1]['base64'])
    with db:
        # Remove obsolete occurrence locations if the same output was replaced;
        # retain old identity records and their correction history.
        for row in db.execute('SELECT id FROM glyph_documents WHERE path=?',
                              (str(path),)).fetchall():
            db.execute('DELETE FROM glyph_occurrences WHERE doc=?', (row['id'],))
            db.execute('DELETE FROM glyph_pages WHERE doc=?', (row['id'],))
            db.execute('DELETE FROM glyph_documents WHERE id=?', (row['id'],))
        db.execute('INSERT INTO glyph_documents VALUES(?,?,?,?,?)',
                   (doc, str(path), data['source'], stat.st_size, stat.st_mtime_ns))
        save_page_index(db, doc, offsets if offsets is not None else reader.index_pages(path))
        existing = {r[0] for r in db.execute('SELECT id FROM document_glyphs')}
        with_preview = {r[0] for r in db.execute('SELECT id FROM document_glyphs WHERE preview IS NOT NULL')}
        for page in data['pages']:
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
                key = digest([scope, gid, original])
                if key not in existing:
                    kind = fonts.get(str(xref), {}).get('record', [None,None,None])[2]
                    flags = g.get('flags', 0)
                    bold, italic = ((int(bool(flags & 16)), int(bool(flags & 2)))
                                    if kind and kind != 'Type3' else (None, None))
                    sample = preview(u, nodes, svg_ids)
                    db.execute('INSERT INTO document_glyphs VALUES(?,?,?,?,?,?,?,?,?,?,?,0)',
                               (key, scope, g['font'], gid, original, original,
                                'From document' if original is not None else 'Unidentified',
                                bold, italic, packed(sample) if sample else None,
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
                # A blank graphical procedure with positive advance is spacing,
                # not an unknown painted glyph. Keep the original identity key.
                if original is None and g.get('empty_ink') and g['bbox'][2]>g['bbox'][0]:
                    db.execute("UPDATE document_glyphs SET char=' ',status='From geometry' "
                               "WHERE id=? AND char IS NULL AND revision=0",(key,))
                occurrences.append((doc, page['number'], g['id'], key, g.get('visual_id'), packed(g['bbox'])))
            db.executemany('INSERT INTO glyph_occurrences VALUES(?,?,?,?,?,?)', occurrences)
        if path.stat().st_mtime_ns != stat.st_mtime_ns or path.stat().st_size != stat.st_size:
            raise ValueError(f'{path} changed during indexing; run dex run again')
    return True



class LocalOCR:
    """One local Ollama connection policy per extraction run."""
    def __init__(self):
        self.available = True

    def recognise(self, png):
        import base64
        import sys
        from urllib.request import Request, build_opener, ProxyHandler
        if not self.available:
            return None
        body = dict(model='glm-ocr', stream=False, options={'temperature':0},
                    messages=[dict(role='user', content='Text Recognition:',
                                   images=[base64.b64encode(png).decode('ascii')])])
        try:
            request = Request('http://127.0.0.1:11434/api/chat',
                              data=packed(body).encode(), headers={'Content-Type':'application/json'})
            with build_opener(ProxyHandler({})).open(request, timeout=120) as response:
                value=json.load(response)['message']['content'].strip()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.available=False
            print(f'WARNING: local GLM-OCR unavailable: {error}; unresolved glyphs retained',file=sys.stderr)
            return None
        # A single glyph is being recognised, not a line or a formula.
        return value if len(value)==1 and valid_text(value) and not value.isspace() else None


def recognise_document(db, document, source, ocr):
    """Resolve unique unknown identities from their measured original ink.
    A saved correction (including an explicit unknown) always takes precedence.
    """
    import pymupdf as pdf
    from PIL import Image, ImageOps
    from io import BytesIO
    if not ocr.available:
        return
    pending = {(r['page'],r['occurrence']):r['glyph'] for r in db.execute("""
        SELECT o.page,o.occurrence,o.glyph FROM glyph_occurrences o
        JOIN document_glyphs g ON g.id=o.glyph
        WHERE o.doc=? AND g.char IS NULL AND g.revision=0 AND o.visual IS NOT NULL
        """,(document['id'],))}
    if not pending:
        return
    attempted=set()
    data=import_module('pdf2json').read_document(document['path'])
    with pdf.open(source) as original:
        for page in data['pages']:
            p=original[page['number']-1]
            display=None
            for g in page['glyphs']:
                identity=pending.get((page['number'],g['id']))
                if not identity or identity in attempted or not g.get('ink_bbox') or g.get('type')==3:
                    continue
                box=pdf.Rect(g['ink_bbox']) & p.rect
                if box.is_empty or min(box.width,box.height)<=0:
                    continue
                attempted.add(identity)
                scale=96/max(box.width,box.height)
                if display is None:
                    display=p.get_displaylist()
                pix=display.get_pixmap(matrix=pdf.Matrix(scale,scale),clip=box,colorspace=pdf.csRGB)
                image=ImageOps.expand(Image.frombytes('RGB',(pix.width,pix.height),pix.samples),border=16,fill='white')
                png=BytesIO()
                image.save(png,format='PNG')
                value=ocr.recognise(png.getvalue())
                if not ocr.available:
                    return
                if value is not None:
                    with db:
                        db.execute("""UPDATE document_glyphs SET char=?,status='GLM-OCR'
                                      WHERE id=? AND char IS NULL AND revision=0""",(value,identity))


# One owner for human edits and correction history.
EDIT_FIELDS = ("char", "status", "bold", "italic")

def state(row):
    return {k: row[k] for k in EDIT_FIELDS}


def mutate(db, entries):
    """Atomic batch with revision checks; typography alone never approves a glyph."""
    if not isinstance(entries,list) or not 1 <= len(entries) <= 500:
        raise ValueError('Select 1–500 glyphs per batch')
    batch = secrets.token_hex(12)
    db.execute('BEGIN IMMEDIATE')
    with db:
        if len({e['id'] for e in entries}) != len(entries):
            raise ValueError('Duplicate glyph in batch')
        for e in entries:
            row = db.execute('SELECT * FROM document_glyphs WHERE id=?',(e['id'],)).fetchone()
            if not row or row['revision'] != e['revision']:
                raise ValueError('Glyph changed; refresh before saving')
            before = state(row)
            after = dict(before)
            if 'char' in e:
                value = e['char']
                if value is not None and not valid_text(value):
                    raise ValueError('Enter 1–32 valid Unicode characters')
                after.update(char=value,status='Human verified' if value is not None else 'Unidentified')
            elif e.get('approve'):
                if before['char'] is None:
                    raise ValueError('Assign a character before approving an unidentified glyph')
                after['status'] = 'Human verified'
            for k in ('bold','italic'):
                if k in e:
                    if e[k] not in (True,False,None):
                        raise ValueError('Invalid style')
                    after[k] = e[k]
            db.execute('UPDATE document_glyphs SET char=?,status=?,bold=?,italic=?,revision=revision+1 WHERE id=?',
                       (*[after[k] for k in EDIT_FIELDS], e['id']))
            db.execute('INSERT INTO glyph_history(batch,glyph,at,before,after) VALUES(?,?,?,?,?)',
                       (batch,e['id'],time.time(),packed(before),packed(after)))
    return {'batch':batch,'count':len(entries)}


def undo(db, body):
    """Undo the latest individual change or a whole batch, without clobbering newer work."""
    db.execute('BEGIN IMMEDIATE')
    with db:
        if 'glyph' in body:
            rows = db.execute('SELECT * FROM glyph_history WHERE glyph=? AND NOT undone ORDER BY id DESC LIMIT 1',
                              (body['glyph'],)).fetchall()
        else:
            rows = db.execute('SELECT * FROM glyph_history WHERE batch=? AND NOT undone',(body['batch'],)).fetchall()
        if not rows:
            raise ValueError('No change to undo')
        for r in rows:
            current = db.execute('SELECT * FROM document_glyphs WHERE id=?',(r['glyph'],)).fetchone()
            latest = db.execute('SELECT MAX(id) FROM glyph_history WHERE glyph=? AND NOT undone',(r['glyph'],)).fetchone()[0]
            if latest != r['id'] or state(current) != json.loads(r['after']):
                raise ValueError('A newer change exists; undo it first')
            before = json.loads(r['before'])
            db.execute('UPDATE document_glyphs SET char=?,status=?,bold=?,italic=?,revision=revision+1 WHERE id=?',
                       (*[before[k] for k in EDIT_FIELDS],r['glyph']))
            db.execute('UPDATE glyph_history SET undone=1 WHERE id=?',(r['id'],))
    return {'count':len(rows)}


