"""Extract PDF physical data, then identify unresolved glyphs before layout.

Output: one <relative PDF stem>/physical.json per PDF. UTF-8 object with
format='dex-physical', source (relative path), metadata (PDF metadata),
source_metadata (manifest metadata), fonts (xref-keyed PDF font records),
and pages (ordered array). Each page has number (one-based), width, height,
rotation, rotation_matrix, scene, glyphs, operations, paths, images, fonts.
Scene is the authoritative visual tree: each node has id, tag, attributes,
text, children (ordered); SVG attributes retain transforms, clipping,
paint, reusable definitions and embedded image data. No page screenshot.
Glyphs retain native trace properties, Unicode candidate (integer), glyph
ID, origin, bbox, and paint sequence. Operations retain native paint order
and bounding boxes; paths and images retain native MuPDF geometry and
properties. These native inspection records are not a second renderer.
Coordinates in native records are unrotated MuPDF points, top-left origin;
rotation_matrix maps them to displayed page coordinates. Scene coordinates
are already rotated. Font data is base64 where extractable. IDs are unique
within each document. Native trace and SVG nodes do not always correspond
one-to-one (e.g. Type 3 fonts, invisible text); association records link only
uniquely matched occurrences. Unicode source and raw candidate are separate.
"""
import base64
import json
import math
from importlib import import_module
catalogue = import_module("glyph-catalogue")
from collections import Counter, defaultdict
import re
import sys
import traceback
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from time import monotonic
from xml.etree import ElementTree as ET
from fontTools import agl
from geometry import measure_glyphs
from physical_profiles import physical_paragraph_profiles
from emitter import elapsed, atomic_json
import pymupdf as pdf


def associate_glyphs(doc, page, glyphs, scene, font_records):
    """Associate the text trace with the actual graphical glyph occurrences.

    The PDF renderer emits reusable glyph definitions (outlines or Type 3
    graphics) and positioned SVG uses. Its separate text trace provides font,
    glyph ID, origin, bounding box, direction, size, style and decoded code.
    Join these two descriptions of the SAME occurrence using glyph ID and
    transformed origin, not letter recognition or neighbouring text. Keep
    the original trace and the complete scene unchanged. The only distance
    tolerance is for floating-point rounding, not for document layout.

    Record a link only when the association is unique in both directions.
    Preserve ambiguous candidates, unlinked graphics and unlinked text
    (including invisible text, spaces and possible ligature continuations).
    A graphical definition may itself contain several paths or images; the
    whole definition is retained as one reusable occurrence. Do not assume
    that an arbitrary drawing or an individual path is a character.

    Extract available document Unicode separately from the physical link.
    MuPDF's decoded code is evidence, not an independently verified mapping
    or the original PDF content-stream character code. An opaque Type 3
    encoding can return plausible but false Latin characters: retain those
    candidates without assigning their identities. Do not guess a missing
    Unicode value, font reference or association. No dictionary lookup, OCR,
    typography reconstruction, layout grouping or formula parsing occurs here.

    Args: doc and page are the open MuPDF objects; glyphs is the native trace
        record list; scene is the visual JSON tree; font_records is the page
        font resource list. Only additional glyph properties are written.
    Returns: association records for visual glyph uses, including unmatched
        and ambiguous ones, with references back to original scene nodes.
    """
    # Native trace positions are in unrotated coordinates; SVG is displayed.
    # 0.001 point absorbs the renderer's decimal serialization roundoff.
    tolerance = 0.001
    rotation = page.rotation_matrix
    positions = defaultdict(list)

    def cell(x, y):
        return math.floor(x / tolerance), math.floor(y / tolerance)

    # Resolve trace font names against the page resources without mistaking
    # a subset-prefix for the family name or inventing a font xref.
    def name(font):
        return re.sub(r'^[A-Z]{6}\+', '', font)

    fonts = defaultdict(dict)
    for record in font_records:
        xref, _, kind, base = record[:4]
        if xref:
            cmap = doc.xref_get_key(xref, 'ToUnicode')[0] != 'null'
            # Type 3 glyph IDs index the character procedures. Where the
            # document gives a meaningful glyph name in Differences, accept
            # a decoded value only when the Adobe name agrees with it.
            named = {}
            if kind == 'Type3' and not cmap:
                _, differences = doc.xref_get_key(xref, 'Encoding/Differences')
                index = None
                for token in re.findall(r'/[^\s/\[\]]+|\d+', differences):
                    if token.isdigit():
                        index = int(token)
                    elif index is not None:
                        value = agl.toUnicode(token[1:])
                        if value:
                            named[index] = value
                        index += 1
            fonts[name(base)][xref] = (kind, cmap, named)

    for g in glyphs:
        g['font_xref_candidates'] = sorted(fonts[name(g['font'])])
        g['font_xref'] = (g['font_xref_candidates'][0]
                          if len(g['font_xref_candidates']) == 1 else None)
        # Keep the raw integer code even when it cannot represent Unicode.
        code = g['code']
        candidate = chr(code) if 0 <= code <= 0x10ffff and not 0xd800 <= code <= 0xdfff else None
        g['unicode_candidate'] = candidate
        # Non-printing controls, private-use, replacement and unassigned
        # codes are not identified characters. Ordinary spaces are valid.
        usable = catalogue.valid_text(candidate)
        evidence = fonts[name(g['font'])].values()
        # If there is no ToUnicode for a Type 3 font, the raw decoded
        # character may just be its numeric code. Leave it for recognition.
        opaque = not evidence or any(
            kind == 'Type3' and not cmap and named.get(g['glyph_id']) != candidate
            for kind, cmap, named in evidence)
        g['unicode'] = candidate if usable and not opaque else None
        g['unicode_source'] = 'From document' if g['unicode'] is not None else 'Unidentified'
        g['unicode_evidence'] = ('MuPDF decoded PDF character; not independently verified'
                                 if g['unicode'] is not None else
                                 'No reliable decoded character' if not usable else
                                 'Font mapping not established')
        g['association'] = 'unmatched'
        g['visual_id'] = None
        # Invisible text has no visible occurrence, and gid -1 is not a
        # painted glyph ID (e.g. a continuation of a multi-character mapping).
        if g['glyph_id'] < 0 or g['type'] == 3:
            continue
        x, y = pdf.Point(g['origin']) * rotation
        if math.isfinite(x) and math.isfinite(y):
            positions[g['glyph_id'], *cell(x, y)].append((g, x, y))

    definitions, uses = {}, []

    def walk(n, parent, definition=False):
        a = n['attributes']
        tag = n['tag'].split('}')[-1]
        definition = definition or tag in ('defs', 'clipPath', 'mask', 'pattern', 'symbol')
        if 'id' in a:
            definitions[a['id']] = n['id']
        # MuPDF emits SVG matrix transforms. Compose any ancestor matrices
        # as well; unsupported transform syntax cannot yield a guessed link.
        transform = parent
        if 'transform' in a and parent is not None:
            m = re.fullmatch(r'matrix\(([^()]*)\)', a['transform'])
            try:
                values = [float(v) for v in re.split(r'[\s,]+', m[1].strip())] if m else []
                transform = pdf.Matrix(*values) * parent if len(values) == 6 and all(map(math.isfinite, values)) else None
            except ValueError:
                transform = None
        href = a.get('{http://www.w3.org/1999/xlink}href', a.get('href', ''))
        match = re.fullmatch(r'#(font_\d+)_(-?\d+)', href)
        if tag == 'use' and not definition and (match or 'data-text' in a):
            use = dict(scene_id=n['id'], definition=href[1:] if href.startswith('#') else None,
                       definition_id=None, svg_font=match[1] if match else None,
                       glyph_id=int(match[2]) if match else None, data_text=a.get('data-text'),
                       origin=None, transform=None, glyph_id_ref=None, candidates=[])
            if transform is not None:
                try:
                    # SVG use x/y is a local translation before its transform.
                    placed = pdf.Matrix(1, 0, 0, 1, float(a.get('x', 0)), float(a.get('y', 0))) * transform
                    x, y = pdf.Point(0, 0) * placed
                    if math.isfinite(x) and math.isfinite(y):
                        use.update(origin=[x, y], transform=list(placed))
                        if match:
                            ix, iy = cell(x, y)
                            for i in range(ix-1, ix+2):
                                for j in range(iy-1, iy+2):
                                    for g, gx, gy in positions.get((use['glyph_id'], i, j), ()):
                                        if abs(x-gx) <= tolerance and abs(y-gy) <= tolerance:
                                            use['candidates'].append(g['id'])
                except ValueError:
                    pass
            uses.append(use)
        for child in n['children']:
            walk(child, transform, definition)

    walk(scene, pdf.Matrix(1, 0, 0, 1, 0, 0))
    by_id = {g['id']: g for g in glyphs}
    # Derive a page-local SVG-font-to-trace-font correspondence only from
    # unambiguous positional evidence. It can resolve otherwise coincident
    # glyphs of different fonts, but a conflicting correspondence cannot.
    names = defaultdict(set)
    for u in uses:
        if len(u['candidates']) == 1:
            names[u['svg_font']].add(by_id[u['candidates'][0]]['font'])
    for u in uses:
        known = names[u['svg_font']]
        if len(known) == 1 and len(u['candidates']) > 1:
            filtered = [gid for gid in u['candidates'] if by_id[gid]['font'] in known]
            if filtered:
                u['position_candidates'] = u['candidates']
                u['candidates'] = filtered

    # Both sides must be unique; no greedy matching of overlapping glyphs.
    counts = Counter(gid for u in uses for gid in u['candidates'])
    for u in uses:
        u['definition_id'] = definitions.get(u['definition'])
        candidates = u['candidates']
        matched = len(candidates) == 1 and counts[candidates[0]] == 1 and u['definition_id'] is not None
        u['association'] = 'matched' if matched else 'ambiguous' if candidates else 'unmatched'
        if matched:
            g = by_id[candidates[0]]
            g.update(association='matched', visual_id=u['scene_id'])
            u['glyph_id_ref'] = g['id']
        else:
            for gid in candidates:
                by_id[gid]['association'] = 'ambiguous'
    return uses


def page_links(page,glyphs,prefix):
    """PDF link annotations use displayed coordinates, unlike text traces."""
    links=page.get_links()
    if not links:
        return []
    names={pdf.LINK_GOTO:'internal',pdf.LINK_URI:'uri',pdf.LINK_LAUNCH:'file',
           pdf.LINK_NAMED:'named',pdf.LINK_GOTOR:'remote'}
    textpage=page.get_textpage()
    def centre(g):
        r=pdf.Rect(g['ink_bbox']) if g.get('ink_bbox') else pdf.Rect(g['bbox'])*page.rotation_matrix
        return (r.tl+r.br)/2
    centres=[(g['id'],centre(g)) for g in glyphs]
    result=[]
    for link in links:
        destination={k:v for k,v in link.items() if k not in ('from','id','xref','kind')}
        if 'page' in destination and destination['page']>=0:
            destination['page']+=1
        box=link['from']
        native=box*page.derotation_matrix
        kind=link['kind']
        result.append(dict(id=prefix+f'l{len(result)+1}',kind=kind,kind_name=names.get(kind,'unknown'),
                           bbox=list(box),destination=destination,xref=link.get('xref'),
                           anchor_objects=[i for i,c in centres if box.contains(c)],
                           anchor_text=page.get_textbox(native,textpage=textpage).strip()))
    return result


def page_data(task):
    """Open an independent PDF handle in a worker and extract one page."""
    filename, index, *evidence = task
    with pdf.open(filename) as doc:
        p = doc[index]
        prefix = f'p{index+1}-'
        serial = 0
        def node(e):
            """Retain SVG hierarchy, including definitions and paint order."""
            nonlocal serial
            serial += 1
            return dict(id=prefix+f's{serial}', tag=e.tag, attributes=e.attrib,
                        text=e.text, children=[node(c) for c in e])
        # MuPDF can emit XML-forbidden control references in data-text labels.
        # Preserve the numeric code in native traces; remove only invalid XML
        # references, not the glyph outlines or their placement.
        def xml_reference(match):
            code = int(match[1][1:], 16) if match[1].startswith('x') else int(match[1])
            valid = code in (9, 10, 13) or 32 <= code <= 0xD7FF or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF
            return match[0] if valid else '\ufffd'
        svg = re.sub(r'&#(x[0-9a-fA-F]+|[0-9]+);', xml_reference, p.get_svg_image(text_as_path=True))
        scene = node(ET.fromstring(svg))
        glyphs = []
        for span in p.get_texttrace():
            props = {k:v for k,v in span.items() if k != 'chars'}
            for code, gid, origin, bbox in span['chars']:
                glyphs.append(dict(props, id=prefix+f'g{len(glyphs)+1}',
                                   code=code, glyph_id=gid, origin=origin, bbox=bbox))
        font_records = p.get_fonts(full=True)
        glyph_uses = associate_glyphs(doc, p, glyphs, scene, font_records)
        result = dict(number=index+1, width=p.rect.width, height=p.rect.height,
                    rotation=p.rotation, rotation_matrix=list(p.rotation_matrix), scene=scene,
                    glyphs=glyphs, glyph_uses=glyph_uses, operations=[dict(id=prefix+f'o{i}', kind=k, bbox=b)
                    for i,(k,b) in enumerate(p.get_bboxlog())],
                    paths=[dict(d,id=prefix+f'v{i}') for i,d in enumerate(p.get_drawings(extended=True))],
                    images=[dict(d,id=prefix+f'i{i}') for i,d in enumerate(p.get_image_info(xrefs=True))],
                    fonts=font_records)
        measure_glyphs(result)
        result['links']=page_links(p,glyphs,prefix)
        layout=import_module('parser')
        params=evidence[0] if evidence else layout.load_parameters()
        if evidence:
            from layout_entities import consolidate
            result['raw_layout_proposals']=evidence[1]
            result['layout_proposals']=evidence[1]
            result['layout_proposals'],result['native_figure_entities']=consolidate(result,params)
        result['paragraph_profiles']=physical_paragraph_profiles(result,params)
        return result


def encode(value):
    """Serialize MuPDF geometry and binary values without dropping fields."""
    if isinstance(value, bytes):
        return {'base64':base64.b64encode(value).decode('ascii')}
    if isinstance(value, (pdf.Rect,pdf.Point,pdf.Quad,pdf.Matrix)):
        return list(value)
    raise TypeError(type(value).__name__)


def document_directory(output, source):
    """Preserve relative source directories and remove the PDF extension."""
    return Path(output) / Path(source).with_suffix('')


def read_document(path):
    """Read the complete physical document for catalogue and glyph refresh operations."""
    return json.loads(Path(path).read_bytes())


def check_document(document):
    """Reject stale catalogue offsets before reading or updating a document."""
    stat = Path(document['path']).stat()
    if (stat.st_size, stat.st_mtime_ns) != (document['size'], document['stamp']):
        raise ValueError('Physical JSON changed outside the catalogue; run dex run first')


def write_document(path, header, pages, encoder=None):
    """Write ordinary UTF-8 JSON; retain byte ranges of each page, not copies.

    The pages iterable may come directly from extraction workers. Binary mode
    gives real byte offsets even when glyphs contain multi-byte Unicode text.
    """
    offsets = []
    with Path(path).open('wb') as out:
        out.write((json.dumps(header, ensure_ascii=False, default=encoder, allow_nan=False)[:-1] + ',"pages":[\n').encode('utf-8'))
        for page in pages:
            if offsets:
                out.write(b',\n')
            payload = json.dumps(page, ensure_ascii=False, default=encoder, allow_nan=False).encode('utf-8')
            offsets.append((page['number'], out.tell(), len(payload)))
            out.write(payload)
        out.write(b'\n]}\n')
    return offsets


def physical_header(path, offsets=None, visit=None):
    """Read compact writer output page by page, with legacy JSON fallback."""
    with Path(path).open('rb') as stream:
        first=stream.readline()
        if first.endswith(b',"pages":[\n'):
            header=json.loads(first[:-len(b',"pages":[\n')]+b'}')
            if offsets is None:
                offsets=[]
                while True:
                    start=stream.tell()
                    line=stream.readline()
                    payload=line.rstrip(b'\r\n,')
                    if payload==b']}':
                        break
                    if not payload:
                        raise ValueError('Incomplete physical JSON')
                    page=json.loads(payload)
                    offsets.append((page['number'],start,len(payload)))
                    if visit is not None:
                        visit(page)
            return header,offsets
    data=read_document(path)
    if visit is not None and offsets is None:
        for page in data['pages']:
            visit(page)
    data.pop('pages')
    return data,index_pages(path) if offsets is None else offsets


def index_pages(path):
    """One-time index of old physical JSON, using the JSON grammar, not HTML.

    Decode top-level values and individual page objects; record actual UTF-8
    byte lengths. This works with older compact JSON and arbitrary whitespace.
    """
    text = Path(path).read_bytes().decode('utf-8')
    decoder = json.JSONDecoder()
    pos = 0
    byte = 0
    def skip():
        nonlocal pos, byte
        while pos < len(text) and text[pos] in ' \t\r\n':
            pos += 1
            byte += 1
    def token(expected):
        nonlocal pos, byte
        skip()
        if text[pos:pos+1] != expected:
            raise ValueError('Invalid physical JSON')
        pos += 1
        byte += 1
    def value():
        nonlocal pos, byte
        skip()
        start = byte
        obj, end = decoder.raw_decode(text, pos)
        byte += len(text[pos:end].encode('utf-8'))
        pos = end
        return obj, start, byte-start
    token('{')
    while True:
        key, _, _ = value()
        token(':')
        if key == 'pages':
            token('[')
            offsets = []
            skip()
            while text[pos:pos+1] != ']':
                page, start, length = value()
                offsets.append((page['number'], start, length))
                skip()
                if text[pos:pos+1] != ',':
                    break
                token(',')
            token(']')
            return offsets
        value()
        token(',')


def read_page(document, offset):
    """Seek directly to one indexed physical page, checking file freshness."""
    check_document(document)
    number, start, length = offset
    with Path(document['path']).open('rb') as stream:
        stream.seek(start)
        page = json.loads(stream.read(length))
    check_document(document)
    if page['number'] != number:
        raise ValueError('Stale page index; run dex run first')
    return page


def prepare_glyph_recognition(glyph_directory, disabled):
    """Do not even open the persistent dictionary or initialise disabled OCR."""
    database = None
    if 'd' not in disabled:
        database = catalogue.database_path(glyph_directory, create=True)
        catalogue.prepare_reference(database)
    ocr = catalogue.LocalOCR() if 'o' not in disabled else None
    return database, ocr


def recognition_counts(rows):
    """Each identity and all its occurrences belong to exactly one bucket."""
    groups={}
    for row in rows.values():
        status=row['status'] if row['char'] is not None else 'Unidentified'
        status={'Reference outline':'Dictionary','Reference raster':'Dictionary','From geometry':'Geometric whitespace'}.get(status,status)
        group=groups.setdefault(status,dict(identities=0,occurrences=0))
        group['identities']+=1
        group['occurrences']+=row['uses']
    return dict(identities=len(rows),occurrences=sum(r['uses'] for r in rows.values()),by_source=groups)


def recognise_glyphs(db, document, path, database, ocr, languages, disabled):
    methods={name:dict(enabled=letter not in disabled,attempted_identities=0,seconds=0)
             for letter,name in zip('dto',('dictionary','tesseract','glm_ocr'))}
    for name in ('tesseract','glm_ocr'):
        methods[name].update(calls=0,available=None)
    initial=recognition_counts(catalogue.base_rows(db,document))
    dictionary=methods['dictionary']
    dictionary.update(eligible_identities=0,accepted_identities=0)
    if database is not None:
        from glyph_recognition import reference_recognition
        start=monotonic()
        dictionary['accepted_identities']=reference_recognition(catalogue,db,document,database,dictionary)
        dictionary['seconds']=monotonic()-start
    result={}
    if database is not None or 't' not in disabled or ocr is not None:
        import os
        result=catalogue.recognise_document(db,document,path,ocr,languages,tesseract='t' not in disabled,
                                             database=database,diagnostics=os.environ.get('DEX_GLYPH_DIAGNOSTICS')=='1')
        dictionary['raster_attempted_identities']=result.get('raster_attempted_identities',0)
        dictionary['raster_accepted_identities']=result.get('raster_accepted_identities',0)
        dictionary['accepted_identities']+=dictionary['raster_accepted_identities']
        dictionary['raster_seconds']=result.get('raster_seconds',0)
        dictionary['raster_index_seconds']=result.get('raster_index_seconds',0)
        dictionary['seconds']+=dictionary['raster_seconds']+dictionary['raster_index_seconds']
        for prefix,name in (('tesseract','tesseract'),('glm','glm_ocr')):
            methods[name].update({key[len(prefix)+1:]:value for key,value in result.items() if key.startswith(prefix+'_')})
    automatic=recognition_counts(catalogue.base_rows(db,document))
    for name,label in (('tesseract','Tesseract'),('glm_ocr','GLM-OCR')):
        methods[name]['accepted_identities']=(automatic['by_source'].get(label,{}).get('identities',0)
                                             -initial['by_source'].get(label,{}).get('identities',0))
    return dict(initial=initial,automatic=automatic,
                effective=recognition_counts(catalogue.effective_rows(db,document)),
                methods=methods,recognition_reasons=result.get('reasons',{}),
                **({'diagnostics':result['diagnostics']} if 'diagnostics' in result else {}),
                manual_unknown_identities=sum(
                    'char' in r and r['char'] is None for r in catalogue.read_corrections(document)['glyphs'].values()))


def extract(source, output, manifest, glyph_directory, workers, fast=False, languages='eng', disabled=()):
    """Process manifest-owned PDFs, with page-level parallelism and direct output."""
    source, output = Path(source).resolve(), Path(output).resolve()
    root = source if source.is_dir() else source.parent
    if output == root or root in output.parents:
        raise ValueError('Output must be outside the source directory')
    disabled = set(disabled) | (set('to') if fast else set())
    database, ocr = prepare_glyph_recognition(glyph_directory, disabled)
    layout = import_module('parser')
    params = layout.load_parameters()
    params['_require_v4']=True
    failures = 0
    refresh = import_module('cli-refresh')
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for record in manifest['documents']:
            for row in record['attachments']:
                if row['status'] != 'exported' or not row['file'].lower().endswith('.pdf'):
                    continue
                path = (root / row['file']).resolve()
                if source.is_file() and path != source:
                    continue
                start = monotonic()
                try:
                    if root not in path.parents:
                        raise ValueError('PDF outside source directory')
                    with pdf.open(path) as doc:
                        if not doc.is_pdf or doc.needs_pass:
                            raise ValueError('Not a readable unencrypted PDF')
                        fonts = {}
                        for p in doc:
                            for f in p.get_fonts(full=True):
                                if f[0] not in fonts:
                                    fonts[f[0]] = dict(record=f, extracted=doc.extract_font(f[0]) if f[0] else None)
                        data = dict(format='dex-physical', source=row['file'], metadata=doc.metadata,
                                    source_metadata=record['metadata'], fonts=fonts)
                        count = len(doc)
                    from layout_detector import detect
                    proposals = detect(path, count)
                    target = document_directory(output, row['file']) / 'physical.json'
                    target.parent.mkdir(parents=True, exist_ok=True)
                    # Stream one physical copy, then register its page byte ranges.
                    from contextlib import closing
                    with closing(catalogue.memory_index()) as db:
                        if target.exists():
                            catalogue.catalogue_document(db,target.resolve())
                        def pages():
                            yield from pool.map(page_data, ((str(path), i, params, boxes) for i,boxes in enumerate(proposals)))
                        offsets = write_document(target, data, pages(), encode)
                        catalogue.catalogue_document(db, target.resolve(), offsets, disabled=disabled)
                        document = db.execute('SELECT * FROM glyph_documents WHERE path=?',
                                            (str(target.resolve()),)).fetchone()
                        extracted=monotonic()
                        try:
                            stats=recognise_glyphs(db,document,path,database,ocr,languages,disabled)
                        finally:
                            refresh.apply_document(db, document, params)
                        document = db.execute('SELECT * FROM glyph_documents WHERE id=?',
                                              (document['id'],)).fetchone()
                        recognised=monotonic()
                        layout.write_layout(document,params,db)
                        stats.update(source=row['file'],format='dex-recognition-stats',
                                     physical_stamp=target.stat().st_mtime_ns,
                                     disabled=''.join(sorted(disabled)),
                                     seconds=dict(extraction=extracted-start,recognition=recognised-extracted,
                                                  parsing=monotonic()-recognised,total=monotonic()-start))
                        atomic_json(target.with_name('recognition_stats.json'),stats)
                    print(f'{row["file"]}: {elapsed(monotonic()-start)}',flush=True)
                except Exception as exc:
                    failures += 1
                    traceback.print_exc()
                    print(f'ERROR {row["file"]}: {exc}',file=sys.stderr)
    return int(bool(failures))
