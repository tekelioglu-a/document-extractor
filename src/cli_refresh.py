"""Refresh affected registered documents from document-local glyph corrections.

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
from emitter import elapsed, read_layout, layout_digest
from physical_profiles import physical_paragraph_profiles

import glyph_catalogue as catalogue
from pdf2json import physical_header, read_page, check_document, write_document


## @brief Publish automatic recognition during physical extraction only.
# @details Refresh registered physical outputs without reopening the original PDF or rerunning OCR.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return Tuple of the computed values in the order established by the implementation.
def apply_document(db, document, params=None):
    """Publish automatic recognition during physical extraction only.

    db is the existing SQLite connection, document a glyph_documents row.
    Return the number of changed occurrences and pages. A zero return means
    the output was already current or there were no automatic results. Validate
    the registered file and occurrences before writing. This function is not
    used by the refresh command. Do not run review concurrently with extraction.
    """
    path = Path(document['path'])
    db.execute('BEGIN IMMEDIATE')
    with db:
        # Extraction alone publishes document-local automatic recognition.
        rows = db.execute('''
            SELECT o.page, o.occurrence, g.id, g.gid, g.original,
                   l.char, l.status, l.bold, l.italic, 0 AS revision
            FROM glyph_occurrences o
            JOIN document_glyphs g ON g.id = o.glyph
            JOIN glyph_document_labels l ON l.doc=o.doc AND l.glyph=o.glyph
            WHERE o.doc = ? AND l.status IN ('GLM-OCR','From geometry','Reference outline','Reference raster','Tesseract')
        ''', (document['id'],))
        decisions = {(r['page'], r['occurrence']): r for r in rows}
        if not decisions:
            return 0, 0

        # Do not apply catalogue positions to externally changed or replaced
        # JSON. Check the original file signature again before writing.
        check_document(document)
        header,offsets=physical_header(path,catalogue.page_index(db,document))
        if header.get('format')!='dex-physical' or header.get('source')!=document['source']:
            raise ValueError(f'{path}: document does not match its catalogue')
        changed=changed_pages=0
        ## @brief Yield physical pages lazily so callers need not build a second full document in memory.
        # @details Refresh registered physical outputs without reopening the original PDF or rerunning
        #   OCR.
        # @return Yields the matching records in traversal order; does not return a materialized
        #   collection.
        def pages():
            nonlocal changed,changed_pages,params
            for offset in offsets:
                page=read_page(document,offset)
                previous=changed
                for glyph in page['glyphs']:
                    decision=decisions.pop((page['number'],glyph['id']),None)
                    if decision is None:
                        continue
                    original=glyph.get('unicode_original',glyph.get('unicode'))
                    if original!=decision['original'] or glyph['glyph_id']!=decision['gid']:
                        raise ValueError(f'{path}: glyph identity changed; run dex run first')
                    update=dict(unicode_original=original,
                                unicode_source_original=glyph.get('unicode_source_original',glyph.get('unicode_source')),
                                unicode=decision['char'],unicode_source=decision['status'],
                                label=dict(identity=decision['id'],revision=decision['revision'],
                                           bold=decision['bold'],italic=decision['italic']))
                    if any(k not in glyph or glyph[k]!=v for k,v in update.items()):
                        glyph.update(update)
                        changed+=1
                changed_pages+=changed!=previous
                if changed!=previous and 'paragraph_profiles' in page:
                    from geometry import load_parameters
                    if params is None:
                        params=load_parameters()
                    page['paragraph_profiles']=physical_paragraph_profiles(page,params)
                yield page
        # Stage in the same directory; partial OCR output is never published.
        import tempfile
        with tempfile.TemporaryDirectory(dir=path.parent,prefix='.physical-') as tmp:
            staged=Path(tmp)/'physical.json'
            offsets=write_document(staged,header,pages())
            if decisions:
                raise ValueError(f'{path}: registered occurrences missing; run dex run first')
            if not changed:
                return 0,0
            check_document(document)
            staged.replace(path)
        catalogue.save_page_index(db, document['id'], offsets)
        stat = path.stat()
        # Keep the occurrence registry valid after our authorized rewrite.
        # Identity, source and occurrence geometry are not recatalogued.
        db.execute('UPDATE glyph_documents SET size=?,stamp=? WHERE id=?',
                   (stat.st_size, stat.st_mtime_ns, document['id']))
        return changed, changed_pages


## @brief Update only registered output documents; return nonzero on failures.
# @details Refresh registered physical outputs without reopening the original PDF or rerunning OCR.
# @param directory Directory containing the selected project data or catalogue.
# @param output Output destination for the requested operation.
# @param require_v4 Require saved detector evidence instead of silently accepting an absent layout proposal.
# @return Zero if all requested refresh operations succeeded, otherwise one.
def refresh(directory, output, require_v4=False):
    """Update only registered output documents; return nonzero on failures.

    directory points to the persistent glyph database and output identifies
    the desired corpus. This command never reads the source PDFs, manifest,
    OCR services or the reference-font catalogue.
    """
    catalogue.prepare_reference(catalogue.database_path(directory,create=True))
    import parser as layout
    from parser_context import NoMatch
    import cli_rag as exporter
    params=layout.load_parameters()
    params['_require_v4']=require_v4
    failures=documents=0
    with closing(catalogue.memory_index(output)) as db:
        records=catalogue.catalogued_documents(db,output)
        if not records:
            raise ValueError('No physical documents in this output; run dex run first')
        for record in records:
            start=monotonic()
            try:
                corrections=catalogue.read_corrections(record)
                path=Path(record['path'])
                saved=read_layout(record)
                rag=exporter.rag_path(record)
                legacy=path.with_name('rag.json')
                correction_changed=(not saved or path.with_name('corrections.json').exists() and
                                    (not saved or saved.get('corrections_sha256')!=catalogue.correction_digest(corrections) or
                                     saved.get('line_corrections_sha256')!=catalogue.line_digest(corrections)))
                if correction_changed:
                    layout.write_layout(record,params,db)
                    saved=read_layout(record)
                export_changed=legacy.exists() or (rag.exists() and
                    json.loads(rag.read_text(encoding='utf-8')).get('layout_sha256')!=layout_digest(saved))
                if export_changed:
                    if exporter.write_rag(db,record):
                        print(f'WARNING: {record["source"]}: older physical JSON has no hyperlink annotations; re-extract to obtain them')
                if not (correction_changed or export_changed):
                    continue
                documents+=1
                print(f'{record["source"]}: {elapsed(monotonic()-start)} | refreshed',flush=True)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, NoMatch) as error:
                failures+=1
                print(f'[problem] {record["source"]}: {error}',file=sys.stderr)
    print(f'Refresh: {documents} document(s) refreshed; {failures} failure(s)',flush=True)
    return int(bool(failures))
