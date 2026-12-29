"""Extract PDF physical data without OCR or semantic interpretation.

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
one-to-one (e.g. Type 3 fonts, invisible text); no guessed links are stored.
"""
import base64
import json
import os
import re
import sys
import traceback
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from time import monotonic
from xml.etree import ElementTree as ET
import pymupdf as pdf


def page_data(task):
    """Open an independent PDF handle in a worker and extract one page."""
    filename, index = task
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
        return dict(number=index+1, width=p.rect.width, height=p.rect.height,
                    rotation=p.rotation, rotation_matrix=list(p.rotation_matrix), scene=scene,
                    glyphs=glyphs, operations=[dict(id=prefix+f'o{i}', kind=k, bbox=b)
                    for i,(k,b) in enumerate(p.get_bboxlog())],
                    paths=[dict(d,id=prefix+f'v{i}') for i,d in enumerate(p.get_drawings(extended=True))],
                    images=[dict(d,id=prefix+f'i{i}') for i,d in enumerate(p.get_image_info(xrefs=True))],
                    fonts=p.get_fonts(full=True))


def encode(value):
    """Serialize MuPDF geometry and binary values without dropping fields."""
    if isinstance(value, bytes):
        return {'base64':base64.b64encode(value).decode('ascii')}
    if isinstance(value, (pdf.Rect,pdf.Point,pdf.Quad,pdf.Matrix)):
        return list(value)
    raise TypeError(type(value).__name__)


def extract(source, output, manifest):
    """Process manifest-owned PDFs, with page-level parallelism and direct output."""
    source, output = Path(source).resolve(), Path(output).resolve()
    root = source if source.is_dir() else source.parent
    if output == root or root in output.parents:
        raise ValueError('Output must be outside the source directory')
    workers = len(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else os.cpu_count() or 1
    from json_browser import document_directory, write_review
    failures = 0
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
                    target = document_directory(output, row['file']) / 'physical.json'
                    target.parent.mkdir(parents=True, exist_ok=True)
                    # Open the final filename directly: create or overwrite.
                    # No temporary file, rename or unlink on the mounted filesystem.
                    # Generate each review from the same page record while streaming
                    # JSON; no whole-document read or second extraction is needed.
                    with target.open('w', encoding='utf-8') as out:
                        out.write(json.dumps(data,ensure_ascii=False,default=encode)[:-1]+',"pages":[')
                        for i,page in enumerate(pool.map(page_data, ((str(path),i) for i in range(count)))):
                            if i: out.write(',')
                            json.dump(page,out,ensure_ascii=False,default=encode,allow_nan=False)
                            write_review(target, data['source'], page, count, encode)
                        out.write(']}\n')
                    print(f'{row["file"]}: {monotonic()-start:.2f} s',flush=True)
                except Exception as exc:
                    failures += 1
                    traceback.print_exc()
                    print(f'ERROR {row["file"]}: {exc}',file=sys.stderr)
    return int(bool(failures))
