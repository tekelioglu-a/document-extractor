"""Apply persistent glyph decisions to existing physical JSON.

Original document Unicode and raw glyph properties remain available as
evidence. The effective Unicode and identification status change, but the
renderer scene, glyph ID, position and raw font flags do not. Reuse exact
occurrence identities in SQLite; never rematch by appearance or run OCR.
"""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from time import monotonic
from emitter import elapsed

from importlib import import_module
catalogue = import_module('glyph-catalogue')
from pdf2json import read_document, check_document, write_document


def apply_document(db, document):
    """Apply the current decisions to one registered document.

    db is the existing SQLite connection, document a glyph_documents row.
    Return the number of changed occurrences and pages. A zero return means
    the output was already current or there were no saved decisions. A write
    transaction prevents simultaneous reviewer changes to this document's
    labels. Validate its registered file and all edited occurrences before
    writing anything. Do not run this concurrently with extraction.
    """
    path = Path(document['path'])
    db.execute('BEGIN IMMEDIATE')
    with db:
        # Automatic recognition and reviewer changes share this writer.
        # Revisions also advance on Undo, so undone corrections are applied.
        rows = db.execute('''
            SELECT o.page, o.occurrence, g.id, g.gid, g.original,
                   g.char, g.status, g.bold, g.italic, g.revision
            FROM glyph_occurrences o
            JOIN document_glyphs g ON g.id = o.glyph
            WHERE o.doc = ? AND (g.revision > 0 OR g.status IN ('GLM-OCR','From geometry'))
        ''', (document['id'],))
        decisions = {(r['page'], r['occurrence']): r for r in rows}
        if not decisions:
            return 0, 0

        # Do not apply catalogue positions to externally changed or replaced
        # JSON. Check the original file signature again before writing.
        check_document(document)
        data = read_document(path)
        if data.get('format') != 'dex-physical' or data.get('source') != document['source']:
            raise ValueError(f'{path}: document does not match its catalogue')

        changed_pages = []
        changed = 0
        for page in data['pages']:
            page_changed = False
            for glyph in page['glyphs']:
                decision = decisions.pop((page['number'], glyph['id']), None)
                if decision is None:
                    continue

                # Preserve the original identification even after repeated
                # glyph refreshes. Verify identity against the registered occurrence.
                original = glyph.get('unicode_original', glyph.get('unicode'))
                if original != decision['original'] or glyph['glyph_id'] != decision['gid']:
                    raise ValueError(f'{path}: glyph identity changed; run dex run first')
                original_source = glyph.get('unicode_source_original', glyph.get('unicode_source'))
                update = {
                    'unicode_original': original,
                    'unicode_source_original': original_source,
                    'unicode': decision['char'],
                    'unicode_source': decision['status'],
                    # Independent typography overrides; raw flags remain
                    # untouched and NULL continues to mean unknown style.
                    'label': {
                        'identity': decision['id'], 'revision': decision['revision'],
                        'bold': decision['bold'], 'italic': decision['italic'],
                    },
                }
                if any(key not in glyph or glyph[key] != value for key, value in update.items()):
                    glyph.update(update)
                    changed += 1
                    page_changed = True
            if page_changed:
                changed_pages.append(page)
        if decisions:
            raise ValueError(f'{path}: registered occurrences missing; run dex run first')
        if not changed:
            return 0, 0

        # Validate before touching the original file, then use the same writer
        # as extraction. Only the JSON and its derived offset index change.
        json.dumps(data, ensure_ascii=False, allow_nan=False)
        check_document(document)
        pages = data.pop('pages')
        offsets = write_document(path, data, pages)
        catalogue.save_page_index(db, document['id'], offsets)
        stat = path.stat()
        # Keep the occurrence registry valid after our authorized rewrite.
        # Identity, source and occurrence geometry are not recatalogued.
        db.execute('UPDATE glyph_documents SET size=?,stamp=? WHERE id=?',
                   (stat.st_size, stat.st_mtime_ns, document['id']))
        return changed, len(changed_pages)


def glyph_refresh(directory, output):
    """Update only registered output documents; return nonzero on failures.

    directory points to the persistent glyph database and output identifies
    the desired corpus. This command never reads the source PDFs, manifest,
    OCR services or the reference-font catalogue.
    """
    database = catalogue.database_path(directory)
    if not database.is_file():
        raise ValueError('No glyph database; run dex run first')
    failures = documents = occurrences = pages = 0
    with closing(catalogue.connect(database)) as db:
        try:
            db.executescript(catalogue.SCHEMA)
            records = catalogue.catalogued_documents(db, output)
        except sqlite3.OperationalError as error:
            raise ValueError('Cannot read the document catalogue; run dex run first') from error
        if not records:
            raise ValueError('No catalogued documents in this output; run dex run first')
        for record in records:
            start = monotonic()
            try:
                count, num_pages = apply_document(db, record)
                if count:
                    documents += 1
                    occurrences += count
                    pages += num_pages
                    print(f'{record["source"]}  {elapsed(monotonic()-start)} | '
                          f'{count} glyph occurrences, {num_pages} pages updated', flush=True)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
                failures += 1
                print(f'[problem] {record["source"]}: {error}', file=sys.stderr)
    print(f'Glyph refresh: {documents} document(s), {pages} page(s), '
          f'{occurrences} glyph occurrence(s) updated; {failures} failure(s)', flush=True)
    return int(bool(failures))
