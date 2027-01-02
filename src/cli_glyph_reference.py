"""Build a local reference inventory from Linux, Windows or a selected font directory.

Database: glyphs.sqlite3 in the configured glyph directory.
Font faces are identified by SHA-256 file fingerprint and collection index.
Glyph records retain native outlines, glyph IDs, names and Unicode mappings;
unmapped glyphs have NULL codepoints. Outlines use font units (Y upwards;
Type 1 normalized to 1000 units/em). Samples counts stored glyph records.
Empty outlines are valid for spaces. No recognition or OCR is performed.
Only the parent process writes the database, one transaction per face.
Previously imported faces are skipped. The final report is read-only.
"""

import hashlib
import logging
import os
import platform
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
import sqlite3
import subprocess
import sys
from pathlib import Path
from fontTools.ttLib import TTFont, TTCollection
from fontTools import t1Lib, agl
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.svgPathPen import SVGPathPen


## @brief Detect native Linux, WSL (including WSL2) and native Windows.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @return Tuple of the computed values in the order established by the implementation.
def font_sources():
    """Detect native Linux, WSL (including WSL2) and native Windows."""
    system = platform.system()
    if system == 'Windows':
        return False, Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    if system == 'Linux':
        if 'microsoft' in platform.release().lower() or 'wsl' in platform.release().lower():
            try:
                root = subprocess.check_output(['wslpath', '-u', r'C:\Windows\Fonts'], text=True).strip()
            except (OSError, subprocess.SubprocessError):
                root = '/mnt/c/Windows/Fonts'
            return True, Path(root)
        return True, None
    return False, None


## @brief Return unique installed font faces, or faces in an explicit directory.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @param source Input document, source path or source metadata identifier.
# @return Discovered font files and any associated discovery information.
def discover(source):
    """Return unique installed font faces, or faces in an explicit directory."""
    linux, windows = font_sources()
    faces = set()
    if source == 'linux' and not linux:
        raise ValueError('Linux font source requires Linux or WSL')
    if source == 'windows' and windows is None:
        raise ValueError('Windows font source requires Windows or WSL; specify a font directory instead')
    if linux and source in ('linux', 'all'):
        listing = subprocess.check_output(['fc-list', '-f', '%{file}\t%{index}\n'], text=True)
        for line in listing.splitlines():
            path, index = line.rsplit('\t', 1)
            faces.add((str(Path(path).resolve()), int(index)))
    root = windows if source in ('all', 'windows') else None if source == 'linux' else Path(source).expanduser()
    if root is not None and not root.is_dir():
        if source != 'all':
            raise ValueError(f'Font directory does not exist: {root}')
        print(f'WARNING: Windows font directory unavailable: {root}', file=sys.stderr)
        root = None
    if root is not None:
        # Enumerate all faces of collections, not just their first font.
        for path in sorted(root.rglob('*')):
            if not path.is_file() or path.suffix.lower() not in ('.ttf', '.otf', '.ttc', '.otc', '.pfb', '.pfa'):
                continue
            try:
                if path.suffix.lower() in ('.ttc', '.otc'):
                    with TTCollection(path, lazy=True) as collection:
                        count = len(collection.fonts)
                else:
                    count = 1
                faces.update((str(path.resolve()), index) for index in range(count))
            except Exception as error:
                print(f'WARNING {path}: {error}', file=sys.stderr)
    if not faces:
        raise ValueError('No fonts found in selected source')
    return sorted(faces)


## @brief Decode a font into common metadata and Unicode/outline records.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @param path File path or physical path record for the current operation.
# @param index Index or reference catalogue lookup used by the current operation.
# @return Tuple of the computed values in the order established by the implementation.
def read_face(path, index):
    """Decode a font into common metadata and Unicode/outline records.

    Type 1 names use Adobe Glyph List mappings; ambiguous multi-character
    names and unmapped names are not assigned invented Unicode values.
    Type 1 glyph IDs are CharStrings order indices, not sfnt glyph IDs.
    Type 1 FontMatrix is applied to express outlines in 1000 units/em.
    """
    ## @brief Yield reference glyph records using the font's Unicode mapping and native outline geometry.
    # @details Maintain the shared reference catalogue independently of document-local glyph decisions.
    # @param glyphs Physical glyph records or reference glyphs to inspect.
    # @param cmap Font character-to-glyph mapping.
    # @param ids Physical IDs or mapping of identifiers for the current operation.
    # @param matrix Optional affine transformation matrix.
    # @return Font reference glyph records selected by the character map.
    def records(glyphs, cmap, ids, matrix=None):
        # One outline extraction mechanism for both font formats.
        outlines = {}
        # Preserve unmapped glyphs without assigning a Unicode character.
        for name in glyphs:
            pen = SVGPathPen(glyphs)
            glyphs[name].draw(TransformPen(pen, matrix) if matrix else pen)
            outlines[name] = pen.getCommands()
        mapped = set(cmap.values())
        return ([(cp, name, ids[name], outlines[name]) for cp, name in cmap.items()] +
                [(None, name, ids[name], outlines[name]) for name in glyphs if name not in mapped])

    if Path(path).suffix.lower() in ('.pfb', '.pfa'):
        font = t1Lib.T1Font(path)
        glyphs = font.getGlyphSet()
        info = font['FontInfo']
        cmap = {}
        ambiguous = set()
        for name in glyphs:
            value = agl.toUnicode(name)
            if len(value) == 1:
                cp = ord(value)
                if cp in cmap and cmap[cp] != name:
                    ambiguous.add(cp)
                cmap[cp] = name
        for cp in ambiguous:
            del cmap[cp]
        matrix = tuple(value * 1000 for value in font['FontMatrix'])
        return (info.get('FamilyName', font['FontName']), info.get('FullName', ''), 1000,
                records(glyphs, cmap, {name: i for i, name in enumerate(glyphs)}, matrix))
    with TTFont(path, fontNumber=index) as font:
        cmap = font.getBestCmap() or {}
        names = font['name']
        return (names.getBestFamilyName() or Path(path).stem, names.getBestSubFamilyName() or '',
                font['head'].unitsPerEm, records(font.getGlyphSet(), cmap, font.getReverseGlyphMap()))


class TimestampFilter(logging.Filter):
    """Suppress only the irrelevant low timestamp diagnostic."""
    ## @brief Select eligible reference glyph records rather than indexing unusable outlines.
    # @details Maintain the shared reference catalogue independently of document-local glyph decisions.
    # @param self Current instance and its local state.
    # @param record Registered document, glyph or dependency record for this operation.
    # @return Boolean result of the stated condition.
    def filter(self, record):
        return record.getMessage() not in (
            "'created' timestamp seems very low; regarding as unix timestamp",
            "'modified' timestamp seems very low; regarding as unix timestamp")


## @brief Decode one face in a worker; return errors to the central writer.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @param task One extraction or font import work item.
# @return Tuple of the computed values in the order established by the implementation.
def process_face(task):
    """Decode one face in a worker; return errors to the central writer."""
    path, index, digest = task
    try:
        return task, read_face(path, index), None
    except Exception as error:
        return task, None, str(error)


## @brief Install the diagnostic filter once per worker process.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @return None; effects are applied to the explicitly provided state or destination.
def configure_worker():
    """Install the diagnostic filter once per worker process."""
    logging.getLogger('fontTools.ttLib.tables._h_e_a_d').addFilter(TimestampFilter())


## @brief Bound outstanding results to the worker count to limit memory usage.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @param tasks Work items to process using the selected worker pool.
# @param workers Maximum workers requested for extraction.
# @return Yields the matching records in traversal order; does not return a materialized collection.
def parallel_faces(tasks, workers):
    """Bound outstanding results to the worker count to limit memory usage."""
    with ProcessPoolExecutor(max_workers=workers, initializer=configure_worker) as pool:
        pending = set()
        tasks = iter(tasks)
        for _ in range(workers):
            task = next(tasks, None)
            if task is not None:
                pending.add(pool.submit(process_face, task))
        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                yield future.result()
                task = next(tasks, None)
                if task is not None:
                    pending.add(pool.submit(process_face, task))


## @brief The same read-only inventory for import and list-only operation.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @param database Path of the persistent glyph reference database.
# @return Number or status returned by the font-listing operation.
def print_fonts(database):
    """The same read-only inventory for import and list-only operation."""
    with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as db:
        rows = db.execute('SELECT family, samples, path FROM reference_faces ORDER BY family COLLATE NOCASE, path, face_index').fetchall()
    headers = ('family', 'samples', 'path')
    widths = [max([len(h)] + [len(str(row[i])) for row in rows]) for i, h in enumerate(headers)]
    for row in [headers, tuple('-' * w for w in widths), *rows]:
        print('  '.join(str(value).ljust(width) for value, width in zip(row, widths)).rstrip())
    return len(rows)


## @brief Read the installed font catalogue without reimporting font files.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @param directory Directory containing the selected project data or catalogue.
# @return Command exit status after displaying the installed catalogue.
def list_fonts(directory):
    database = Path(directory).resolve() / 'glyphs.sqlite3'
    try:
        count = print_fonts(database)
        print(f'{count} indexed font face(s).')
        return 0
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f'ERROR glyph-reference: {error}', file=sys.stderr)
        return 1


## @brief Import selected faces into directory and print their inventory; return status.
# @details Maintain the shared reference catalogue independently of document-local glyph decisions.
# @param directory Directory containing the selected project data or catalogue.
# @param source Input document, source path or source metadata identifier.
# @param workers Maximum workers requested for extraction.
# @return Command exit status of the reference-font catalogue operation.
def glyph_reference(directory, source, workers):
    """Import selected faces into directory and print their inventory; return status."""
    try:
        faces = discover(source)
        import glyph_catalogue as catalogue
        database = catalogue.database_path(directory, create=True)
        catalogue.prepare_reference(database)
        with catalogue.connect(database) as db:
            db.executescript(catalogue.REFERENCE_SCHEMA)
            # Reference tables are maintained in the catalogue module.
            # Reject obsolete schemas explicitly; never delete a user's database.
            if 'fingerprint' not in {row[1] for row in db.execute('PRAGMA table_info(reference_faces)')}:
                raise ValueError('Old reference schema: back up glyphs.sqlite3 before creating a new database')
            failures = imported = skipped = 0
            known = {tuple(row) for row in db.execute('SELECT fingerprint, face_index FROM reference_faces')}
            hashes = {}
            tasks = []
            for path, index in faces:
                try:
                    if path not in hashes:
                        with open(path, 'rb') as stream:
                            hashes[path] = hashlib.file_digest(stream, 'sha256').hexdigest()
                    digest = hashes[path]
                except OSError as error:
                    failures += 1
                    print(f'WARNING {path} [{index}]: {error}', file=sys.stderr)
                    continue
                if (digest, index) in known:
                    skipped += 1
                    continue
                known.add((digest, index))
                tasks.append((path, index, digest))
            for (path, index, digest), result, error in parallel_faces(tasks, min(workers, max(1, len(tasks)))):
                if error is not None:
                    failures += 1
                    print(f'WARNING {path} [{index}]: {error}', file=sys.stderr)
                    continue
                family, style, units, rows = result
                if not any(row[0] is not None for row in rows):
                    failures += 1
                    print(f'WARNING {path} [{index}]: no unambiguous Unicode mappings', file=sys.stderr)
                # Only the parent writes SQLite; each completed face is committed once.
                with db:
                    db.executemany('INSERT INTO reference_glyphs VALUES (?,?,?,?,?,?)',
                        ((digest, index, *row) for row in rows))
                    db.execute('INSERT INTO reference_faces VALUES (?,?,?,?,?,?,?)',
                        (path, index, family, style, digest, units, len(rows)))
                imported += 1
        print_fonts(database)
        print(f'Imported {imported} font face(s); {skipped} skipped; {failures} warning(s).')
        return int(not (imported or skipped))
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(f'ERROR glyph-reference: {error}', file=sys.stderr)
        return 1
