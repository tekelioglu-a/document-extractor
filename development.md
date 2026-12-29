# DEX — Document Extractor v0.1
## Development history, architecture and operating instructions

**Project:** Local LLM — Scientific document extraction  
**Repository:** [tekelioglu-a/document-extractor](https://github.com/tekelioglu-a/document-extractor)  
**Report date:** 29 December 2026  
**Scope:** The new, simplified DEX project from its initial GitHub commit through the completed glyph-association source package.  
**Application version:** 0.1

## 1. Purpose and design principles

DEX is being developed to convert a collection of scientific documents into a reliable, machine-readable representation suitable for subsequent retrieval-augmented generation (RAG) with local language models, including Qwen3 under Ollama. Ultimately it must preserve the author's prose, mathematics, typography, figures, tables, captions, reading order and bibliographic metadata.

The present implementation deliberately does **not** attempt to accomplish all these tasks in one operation. We restarted the project after the earlier extractor became difficult to maintain and repeatedly introduced regressions during layout and formula reconstruction. The new architecture separates the physical representation of a PDF from its semantic interpretation.

The governing principles are:

- Keep the code short, readable and extensively commented where the purpose or algorithm is not obvious.
- Implement each rule in one authoritative place. Do not duplicate layout, recognition or rendering decisions in independent code paths.
- Use the PDF renderer's own representation of the page rather than reconstructing the visual page from a transcription or OCR output.
- Retain the original glyph shapes, graphical objects, geometry and transformation information before attempting to identify characters.
- Use information supplied by the document itself before consulting reference fonts or calling OCR.
- Avoid running OCR repeatedly for identical glyphs. Persist validated identities so that future processing can reuse them.
- Do not invent characters, formula structures or document-specific corrections. Uncertainty must remain visible.
- Apply general rules to all documents, not rules specific to one benchmark paper.
- Use all available logical CPU processors where possible; use the GPU when appropriate in the future recognition stages.
- Keep physical extraction, glyph recognition, document layout and semantic parsing separate, without competing interpretations of the same page.


An important consequence is that a page can already be reproduced visually even when the Unicode identity of some of its glyphs is unknown. This is expected: a PDF viewer needs the shape of a character to paint it, while a language model needs its textual meaning.

## 2. Verified GitHub development history

Five commits were returned by the GitHub repository lookup. The history is shown below in chronological order, using Türkiye time (UTC+03:00). The commit links lead to the actual GitHub revisions and their changes.

| Date and time (Türkiye) | Commit | Commit message | Main changed files |
| --- | --- | --- | --- |
| 29 Dec 2026, 07:46:16 | [52acbaf](https://github.com/tekelioglu-a/document-extractor/commit/52acbafa5a2af43a1da7f0e959b637dbfd53ffea) | initial commit | `dex`, `src/cli-check-tools.py`, `requirements.txt`, `.gitignore` |
| 29 Dec 2026, 08:05:52 | [a0b70ce](https://github.com/tekelioglu-a/document-extractor/commit/a0b70ce1d702a53bab1e55b91b21038fc56ca927) | file manifest | `dex`, `src/cli-manifest.py` |
| 29 Dec 2026, 08:47:13 | [db7cea3](https://github.com/tekelioglu-a/document-extractor/commit/db7cea3a7b6f547b375b1393cb643ccc00ba8b94) | JSON extraction from PDF + browser to view the JSON | `dex`, `src/cli-manifest.py`, `src/pdf2json.py`, `src/json_browser.py` |
| 29 Dec 2026, 08:59:40 | [5d5cde1](https://github.com/tekelioglu-a/document-extractor/commit/5d5cde1c8df4b348a012da20c827606ce0614c5f) | page-by-page JSON reviews | `src/pdf2json.py`, `src/json_browser.py` |
| 29 Dec 2026, 09:44:11 | [fde05f6](https://github.com/tekelioglu-a/document-extractor/commit/fde05f6eea976188dab00524f848f64f992df0a4) | loading standard fonts into glyph recognition db | `dex`, `dex.conf`, `src/cli-glyph-reference.py` |

### 2.1 Initial commit — command-line framework and dependency checking

We established a new Python application with a single executable entry point, `dex`, keeping individual command implementations in the `src` directory. Initially only `check-tools` was implemented; the other commands were placeholders which printed the invoked function's name.

The main program uses Python's standard `argparse` module. It prints the application version before dispatching each valid ordinary command. The `-v` and `-h` switches display the version and help respectively.

The dependency checker was placed in its own file, `src/cli-check-tools.py`. It checks the existing Python libraries, external tools, logical CPUs and the local Ollama model inventory without installing packages or launching an OCR model.

We also retained the Python dependency list in `requirements.txt` and excluded the local virtual environment and Python bytecode from version control. The project can therefore be committed without copying thousands of files from the virtual environment.

### 2.2 File manifest

The next milestone implemented one authoritative manifest module shared by `dex manifest` and `dex run`.

The purpose is to let DEX process collections produced either by our NSF connector or from ordinary directories of scientific documents, while keeping the same metadata and attachment relationships.

If a manifest already exists, the code reads and validates it. If no manifest exists, the code recursively inventories the source directory and produces `manifest.json` and `manifest.jsonl`. It does not overwrite existing manifests, copy source documents, fabricate bibliographic data or run OCR.

An early version checked the schema number rigidly and rejected a manifest with the error “Expected NSFConnector-compatible schema 11”. During the next commit, that exact version-number check was removed in favour of validating the required structure, relationships and counters. New manifests are still generated using the schema-11 format. This improves compatibility with structurally compatible manifests, but is not a universal conversion mechanism for every older or different manifest schema.

### 2.3 Physical PDF-to-JSON extraction and browser

We introduced `pdf2json.py` as the PDF-specific extraction module and `json_browser.py` as the viewer generator.

Instead of running OCR on almost every page, the code opens each PDF using PyMuPDF (MuPDF) and extracts the renderer's vector and image representation, along with native text traces and other physical information. It serializes these into JSON.

This is a raw physical extraction, not a layout classification or final document transcription. The corresponding browser reconstructs the visual page from JSON rather than embedding the original PDF.

Intermediate output-path problems were identified and corrected: the output directory is now created before writing, and the final `physical.json` is opened directly for creation or overwriting. The review generator no longer depends on a temporary physical file being renamed or on finding the final JSON before it exists. The output location mirrors source-relative paths and gives each paper its own directory.

### 2.4 Page-by-page JSON review

The initial browser embedded too much information in a single HTML page; a large document such as IntroCyb was difficult to open. We changed the review design so that each document gets an index and one HTML file per physical page.

The main JSON is still one document file, but the web browser loads only the selected page's data. Previous, Index and Next navigation use ordinary hyperlinks, rather than relying on browser-side fetching of local files or buttons.

The extraction writer and the review writer receive the same page record. This avoids extracting the PDF a second time just to create the review, and ensures that the review page contains the same physical data as the corresponding page in `physical.json`.

### 2.5 Configuration and reference fonts

The next commit introduced the JSON configuration file `dex.conf`, the fully implemented `glyph-reference` command and the `-s` and `-j` options.

The font-reference database is deliberately outside the source-code directory so that replacing the program does not require rebuilding the font inventory.

The importer supports installed Linux fonts, Windows fonts under WSL, both collections or a user-selected directory. It handles TrueType, OpenType, font collections and PostScript Type 1 fonts. Earlier errors from trying to treat Type 1 fonts as TrueType files were resolved by using the appropriate FontTools readers.

Font files are fingerprinted with SHA-256, and the face index distinguishes members of a font collection. Existing fingerprints and face indices are reused; font data need not be imported again merely because the same file is encountered on another path.

Import processing is parallel. Font parsing and outline extraction are distributed among worker processes, with only the parent writing to SQLite. Harmless warning messages about unusually low font creation or modification timestamps are filtered specifically; genuine font warnings and errors remain visible.

### 2.6 Latest development package — glyph association

After the most recent GitHub commit, development continued with the saved package `dex_v0.1_Glyph_Association_Source.zip`.

**This package has not yet been committed to GitHub as of this report's lookup.** I compared all nine files in the package against the latest committed file blobs. Seven are byte-identical. Only these files have changed:

- `src/pdf2json.py`: adds `associate_glyphs()` and calls it during page extraction.
- `src/json_browser.py`: displays the associations and associated identity information in the physical inspection pane.

The application version remains 0.1. No changes were pushed to the repository while preparing this report.

## 3. Current source-code structure

```text
doc_extractor/
├── dex
├── dex.conf
├── requirements.txt
├── .gitignore
└── src/
    ├── cli-check-tools.py
    ├── cli-manifest.py
    ├── cli-glyph-reference.py
    ├── pdf2json.py
    └── json_browser.py

glyphs/                     # Default sibling directory
└── glyphs.sqlite3
```

The font database is generated independently by the application and is not distributed within the source ZIP. The virtual environment is also installed locally rather than being distributed or committed.

The latest source package contains approximately 1,051 lines across the executable and the five Python modules, including comments, docstrings, blank lines and embedded HTML/JavaScript. This is a physical-extraction foundation, not the whole future RAG application.

| Source file | Lines | Responsibility in latest package |
| --- | ---: | --- |
| `dex` | 90 | CLI parsing, configuration, version reporting and dispatch |
| `src/cli-check-tools.py` | 39 | Dependency and processor/model availability checks |
| `src/cli-manifest.py` | 300 | Manifest read, generation, validation and conversion between JSON/JSONL |
| `src/cli-glyph-reference.py` | 214 | Parallel reference-font import and persistent SQLite storage |
| `src/pdf2json.py` | 318 | Physical PDF extraction, glyph association and output orchestration |
| `src/json_browser.py` | 90 | Offline, page-by-page JSON reconstruction and inspection interface |
| **Total** | **1,051** | |

### 3.1 `dex` — main program

The entry point implements `main()`, which interprets the command line and loads the shared configuration. Input and output paths can be overridden on the command line. It invokes the appropriate implementation module instead of containing the extraction and font methods itself.

Both the manifest command and run command call the same `manifest()` implementation. When `run` is selected, the returned manifest is passed to `pdf2json.extract()`. The browser command calls `json_browser.browse()` to regenerate offline reviews from existing physical JSON.

The glyph-review, glyph-audit and relabel commands are still placeholders; they are not yet implemented in the rewritten DEX.

### 3.2 `src/cli-check-tools.py` — environment inspection

The `check_tools()` function checks actual Python imports, not merely the existence of modules. At present it checks PyMuPDF, pypdf, NumPy, Pillow, FontTools, CuPy and pix2tex. CuPy and pix2tex are treated as optional by this check. It also checks the executable paths of `pdftops`, `tesseract` and `ollama`; `pdftops` is treated as required by the current diagnostic.

CPU availability is taken from the process affinity where supported. CuPy is queried for CUDA devices if it imports successfully. The command runs `ollama list` to report locally installed models, with a timeout, rather than downloading or running a model.

The tools reserved for future conversion or recognition are not necessarily used by physical extraction. At this stage, PyMuPDF and FontTools perform the actual PDF/character-shape work; the OCR programs and GPU are not needed to generate physical JSON.

### 3.3 `src/cli-manifest.py` — collection inventory

The module starts with a detailed description of its purpose and of the compatible manifest format. Both JSON forms describe the same information.

The hierarchy is:

- A database or source-collection record, including source type, identifiers and export metadata.
- A set of document records identified by replica ID and universal document ID.
- Document metadata, such as Subject, Authors, Institutions, Publishers, DatePublished, Keywords, Abstract, Categories, Review Status and Rating.
- Child collections for body text, images, HTML, DXL and attachments.
- Issue records and summary counters.

For ordinary filesystem documents, each regular file becomes a document record with one attachment. The generated replica and document identifiers are deterministic local values, not genuine Lotus Notes IDs. Unknown bibliographic fields are null. File paths are relative to the source root. The generation process excludes the top-level manifest files themselves and skips symbolic/non-regular files.

Important functions:

- `manifest()`: shared entry point; chooses reuse or generation.
- `generate()`: recursively inventories regular source files.
- `validate()`: checks complete/unlimited export markers, ownership, IDs, relative-path safety, duplicates, child indices and counters.
- `counts()`: calculates the checkable summary counters from the records.
- `from_jsonl()` and `to_jsonl()`: convert between record-oriented and hierarchical representations without losing the defined document relationships.
- `identity()` and `require()`: shared identity and validation helpers.

If both manifest files exist, their reconstructed trees must agree. If an existing manifest is invalid, the application reports an error rather than silently replacing it. Reusing a manifest does not rescan or hash the actual source bytes, and it does not automatically discover later additions to the source directory. To create a fresh inventory after deliberately changing a filesystem collection, first back up or move both existing manifest files. An authoritative NSF connector export should not be discarded merely to avoid a validation error.

The manifest can describe non-PDF attachments. Physical extraction in the current release only processes exported PDF attachments; legacy office, HTML or text extraction will need separate modules.

### 3.4 `src/cli-glyph-reference.py` — reference-font inventory

This module builds a permanent reference library of known character shapes from available operating-system fonts.

Main functions:

- `discover()`: identifies font files and collection face indices. Linux discovery uses Fontconfig's `fc-list`. Windows discovery uses `/mnt/c/Windows/Fonts` when enabled. A selected directory is traversed recursively.
- `read_face()`: reads each font face. Standard sfnt fonts use FontTools' `TTFont`; PostScript Type 1 fonts use `t1Lib`. It reads available family, style and character mappings and extracts native outlines with `SVGPathPen`.
- `process_face()`: worker function that returns the parsed font or its error to the parent.
- `configure_worker()` / `TimestampFilter`: suppress only the known irrelevant low-timestamp diagnostics.
- `parallel_faces()`: schedules bounded outstanding worker tasks so that completed results can be written without keeping every font in memory.
- `glyph_reference()`: creates or opens the database, computes fingerprints, skips known faces, dispatches new font work, commits the results and prints a read-only inventory.

No OCR is performed while importing fonts. Where a font supplies an unambiguous Unicode mapping, we retain it. Unmapped glyphs, including some symbol-font glyphs, are retained with a null codepoint. This preserves useful shape data without inventing an identity. TrueType/OpenType outlines are retained in font units; Type 1 FontMatrix is applied to normalize their units to 1,000 units per em.

Font style information is retained per face, so bold, italic, bold italic and other forms can later contribute to typography recognition independently of character identity. If a font uses a glyph name that is not a known Unicode name, the importer does not simply treat that name as a character.

The following persistent tables currently exist in the new database schema:

| Table | Key fields and contents |
| --- | --- |
| `reference_faces` | SHA-256 fingerprint, face index, source path, family, style, units per em, sample count |
| `reference_glyphs` | Fingerprint, face index, Unicode codepoint or null, glyph name, glyph ID, outline |

The identity of an imported face is the fingerprint together with its face index. Different files with the same family name are not automatically assumed identical. Duplicate imports of identical faces are skipped. A single glyph can have more than one encoded Unicode mapping; therefore the sample count is a count of stored records, not necessarily of distinct visible shapes.

The final inventory is read from SQLite using a read-only connection and corresponds to:

```sql
SELECT family, samples, path
FROM reference_faces;
```

The database currently contains reference-font information, not the fully implemented document-glyph recognition dictionary. Neither Tesseract nor GLM-OCR reads this database directly. DEX's future recognition stage will be responsible for consulting it.

### 3.5 `src/pdf2json.py` — physical extraction and glyph association

This module opens a PDF using MuPDF and extracts the physical objects that were used to reproduce the pages. It is intentionally independent of the RAG document grammar, paragraph recognition and formula recognition.

Its principal functions are:

- `extract(source, output, manifest)`: selects exported PDF attachments, checks safe source paths, opens each readable PDF, extracts metadata/font resources, creates the destination directory, starts page work, writes physical JSON and generates review pages. It reports one elapsed-time line for a successfully completed document and reports exceptions on failure.
- `page_data(task)`: opens an independent PDF handle in a worker, extracts one physical page and calls `associate_glyphs()`.
- `associate_glyphs(doc, page, glyphs, scene, font_records)`: connects native glyph trace records to their rendered graphic counterparts and retains available Unicode evidence. Its detailed algorithm is described in Section 7.
- `encode(value)`: serializes binary font data and MuPDF geometry into JSON-compatible forms.

The extraction uses multiple process workers for pages. The parent writes the final page records in the original order. The worker count is determined from available CPU affinity, or the reported CPU count when affinity is unavailable. Each worker independently opens the PDF instead of sharing a PDF handle across workers. In the current CLI, `-j` controls the font importer only, not physical extraction.

Important MuPDF calls and their purpose:

| API | Purpose |
| --- | --- |
| `get_svg_image(text_as_path=True)` | Obtain the page's SVG scene with text represented as graphical glyph shapes |
| `get_texttrace()` | Obtain native glyph traces with candidate character codes, glyph IDs, origins, bounding boxes and span properties |
| `get_bboxlog()` | Record native paint operations and bounding boxes |
| `get_drawings(extended=True)` | Extract native vector geometry and drawing properties |
| `get_image_info(xrefs=True)` | Record image occurrences and available image references |
| `get_fonts(full=True)` | Inventory font resources used on pages |
| `extract_font()` | Obtain extractable font data for document-level font records |
| `rotation_matrix` | Transform native unrotated page coordinates into displayed coordinates |

The SVG scene is the authoritative visual tree. Instead of replacing a character with similar-looking HTML text, we preserve the graphical definition that the PDF renderer used. This is why a Greek symbol or a custom mathematical glyph can be displayed before we know what Unicode character it represents.

### 3.6 `src/json_browser.py` — local visual review

The module contains the browser's HTML, CSS and JavaScript template and the small Python functions that generate it.

- `document_directory()`: maps the relative source PDF path to its output directory, preserving subdirectories and removing the PDF extension.
- `write_review()`: writes the document index and the corresponding page's review HTML using the exact physical page record.
- `browse()`: regenerates reviews from existing physical JSON files without re-extracting the PDF; supports migrating older physical JSON output locations without overwriting an already existing destination JSON.
- Browser JavaScript rebuilds the SVG scene recursively, handles navigation/zoom, overlays native glyph boxes and in the new package inspects matching trace and visual-use records.

The viewer renders the visual objects and displays their physical data. It is read-only at present. Glyph editing, formula editing, automatic correction persistence and semantic text review are later stages.

## 4. Configuration: `dex.conf`

The current file is a UTF-8 JSON object located beside the executable:

```json
{
    "WSL": "Y",
    "glyph_directory": "../glyphs",
    "default_input": "/mnt/c/QtProjects/NSFTest/samples",
    "default_output": "/mnt/c/QtProjects/NSFTest/output"
}
```

| Parameter | Meaning |
| --- | --- |
| `WSL` | Use `"Y"` when running under Windows Subsystem for Linux and Windows fonts are to be available. Use `"N"` on ordinary Linux. |
| `glyph_directory` | Directory for the persistent SQLite database `glyphs.sqlite3`. The default is the sibling directory of the code directory. |
| `default_input` | Source directory used when `-i` is omitted. |
| `default_output` | Output directory used when `-o` is omitted. |

Relative configuration paths are resolved relative to the directory containing `dex.conf`, not relative to an arbitrary working directory. Home-directory expansion with `~` is supported. Explicit command-line paths retain their conventional working-directory semantics.

For example, when DEX is installed in:

```text
~/airesearch/doc_extractor/
```

the standard glyph database resides at:

```text
~/airesearch/glyphs/glyphs.sqlite3
```

The configuration currently requires these four exact keys. Do not add undocumented settings or change the names without updating the parser. Set the appropriate `WSL`, input and output values before running on a native Linux computer.

## 5. Command-line user interface and operation

### 5.1 Preparation

From the project directory, activate the existing correctly installed Python environment:

```bash
cd ~/airesearch/doc_extractor
source .math_venv/bin/activate
which python
python -m pip --version
./dex check-tools
```

If setting up a new environment, install the required system programs using the operating-system package manager and the Python packages into that environment. The repository's `requirements.txt` records the established environment, including some dependencies intended for later OCR work. It is not a minimal list of dependencies required for physical extraction alone. The report does not assume the pinned environment can be recreated on every Python/platform combination without checking compatibility.

### 5.2 Options

```text
./dex COMMAND [OPTIONS]
```

| Option | Meaning | Current behaviour |
| --- | --- | --- |
| `-h` | Show usage/help | Implemented |
| `-v` | Display version | Prints Document Extractor Version 0.1 |
| `-i SOURCE` | Input file or directory | Overrides default_input |
| `-o OUTPUT` | Output directory | Overrides default_output |
| `-l LANGUAGE` | Requested language, e.g. en | Accepted by CLI; language filtering is not implemented by physical extraction |
| `-s FONT_SOURCE` | Reference-font source | Used only with glyph-reference |
| `-j WORKERS` | Positive worker limit | Used only with glyph-reference; default is all available logical CPUs |

The source options are `linux`, `windows`, `all` or a directory path. When `-s` is omitted, `all` is selected. With `WSL: "Y"`, this searches Linux and Windows fonts; with `WSL: "N"`, it searches Linux fonts. Explicit `-s windows` requires WSL to be enabled. The earlier name `win11` is no longer the command option.

### 5.3 Commands

| Command | Implemented? | Purpose |
| --- | --- | --- |
| `check-tools` | Yes | Check libraries, tools, CPU availability and local Ollama models |
| `manifest` | Yes | Reuse or create the collection inventory |
| `glyph-reference` | Yes | Build or incrementally update installed-font reference database |
| `run` | Yes | Run manifest processing, extract physical PDF data, generate per-page reviews; new package also associates glyphs |
| `json-browser` | Yes | Regenerate reviews from existing physical JSON |
| `glyph-review` | No | Planned human glyph identification and editing interface |
| `glyph-audit` | No | Planned audit of identified/unidentified document glyphs |
| `relabel` | No | Planned application of corrected glyph identities without repeating physical extraction |

### 5.4 Example invocations

Check the version and options:

```bash
./dex -v
./dex -h
./dex check-tools
```

Generate or reuse a manifest, using the configured defaults or an explicit directory:

```bash
./dex manifest
./dex manifest -i /mnt/c/QtProjects/NSFTest/samples
```

Populate the persistent font-reference database using all available font sources:

```bash
./dex glyph-reference
```

Other examples:

```bash
./dex glyph-reference -s linux
./dex glyph-reference -s windows
./dex glyph-reference -s all -j 2
./dex glyph-reference -s /path/to/extra/fonts
```

The final read-only inventory can also be requested directly:

```bash
sqlite3 -readonly -header -column ~/airesearch/glyphs/glyphs.sqlite3 "
SELECT family, samples, path
FROM reference_faces;"
```

Run extraction on all PDFs owned by the manifest:

```bash
./dex run
```

Or specify the directories explicitly:

```bash
./dex run \
    -i /mnt/c/QtProjects/NSFTest/samples \
    -o /mnt/c/QtProjects/NSFTest/output
```

Process a single PDF:

```bash
./dex run \
    -i /mnt/c/QtProjects/NSFTest/samples/6424.pdf \
    -o /mnt/c/QtProjects/NSFTest/output
```

For single-PDF input, the manifest of its parent directory is used and processing is restricted to the specified PDF. If an existing manifest does not contain that PDF, it is not selected; the manifest is not silently rewritten.

Regenerate the offline reviews:

```bash
./dex json-browser
```

or:

```bash
./dex json-browser -o /mnt/c/QtProjects/NSFTest/output
```

The browser-only command cannot add new glyph associations to old physical JSON. To obtain the new association data for previously processed documents, rerun `dex run` using the latest package. No OCR is involved at this stage.

### 5.5 Output and overwrite policy

A typical result is:

```text
output/
├── 6424/
│   ├── physical.json
│   ├── index.html
│   ├── page-00001.html
│   ├── page-00002.html
│   └── ...
├── abdi.primer/
│   ├── physical.json
│   ├── index.html
│   └── ...
└── bullier04rivage/
    ├── physical.json
    ├── index.html
    └── ...
```

Existing target JSON and corresponding page HTML files are opened for direct overwriting. Output must be outside the source directory.

This direct-write arrangement was implemented to avoid the earlier temporary-file/rename failure on the WSL-mounted filesystem. Its trade-off is that an interrupted extraction can leave an incomplete physical JSON file; it should be regenerated by rerunning the document. Unused old page files from a previous longer revision are not explicitly purged by the current code, although the newly generated index refers only to the current pages. Input source documents are not modified; new manifest files can be created alongside them.

## 6. Physical JSON and web review interface

### 6.1 Document representation

The current `physical.json` is a UTF-8 JSON object with these principal members:

| Field | Meaning |
| --- | --- |
| `format` | Identifies the physical DEX format, `dex-physical` |
| `source` | Source-relative PDF path |
| `metadata` | Metadata read from the PDF |
| `source_metadata` | Metadata supplied through the owning manifest document record |
| `fonts` | Font-resource records keyed by PDF cross-reference ID, with extractable font data |
| `pages` | Ordered array of physical pages |

Each page records its number, width, height, rotation and rotation matrix, together with the ordered `scene`, `glyphs`, `glyph_uses` (new package), native paint operations, vector paths, images and font resources.

The SVG is stored as a hierarchical tree of nodes with IDs, tag names, attributes, text and ordered children. Definitions, glyph outlines, placement transforms, image data and graphical grouping are retained by this representation. Binary data is encoded as Base64 where required for serialization.

This SVG tree is not the scientific document grammar. At this point it describes what the renderer painted, rather than identifying paragraphs, tables, captions, equations or their intended semantic connections.

Native records use unrotated MuPDF page coordinates in points, with a top-left origin. The SVG uses displayed page coordinates. The stored page rotation matrix connects the two coordinate spaces. The underlying renderer still supplies glyphs and positions even where a character identity is unknown.

### 6.2 Using the JSON browser

Open the `index.html` inside an individual paper's directory using Firefox or another compatible browser. Under Windows, the example path is:

```text
C:\QtProjects\NSFTest\output\6424\index.html
```

The interface is a local HTML/JavaScript viewer, not a browser-based PDF plug-in. It does not require a server, Ollama, an external JavaScript library or downloading the original PDF.

| Interface item | Operation |
| --- | --- |
| Document name | Identifies the source PDF associated with the review |
| Previous / Next | Navigate to the preceding or following physical page; unavailable at the respective boundaries |
| Index | Return to the current document's list of pages |
| Page-number field | Enter another physical page number |
| Page total | Shows the number of physical pages |
| Zoom | Scale the visual reconstruction from 25% to 250% |
| Glyph boxes | Overlay clickable native glyph bounding rectangles |
| Visual page | Displays the SVG reconstructed from the physical JSON |
| Physical properties pane | Shows page information or the details of an inspected graphical object/glyph |

In the latest package, clicking a matched glyph or its box shows its native trace properties together with the associated graphical-use record, including the Unicode source. Clicking an unmatched graphical occurrence or other scene node shows the evidence that exists, without manufacturing a matching trace.

The viewer carries the zoom and glyph-box settings in the Previous/Next page links. Only the selected page's embedded JSON is parsed; the full document does not need to be held in the browser to display one page. The explicit browser-regeneration command does read the whole stored document JSON in Python.

## 7. Glyph association — the completed next step

### 7.1 What problem does it solve?

A glyph is a graphical form used to represent a character or group of characters. Its Unicode identity is a separate piece of information. For example, a PDF may draw a lower-case Greek nu without storing a reliable Unicode mapping to U+03BD.

A page's visual scene may contain a reusable glyph definition and numerous references to that definition, each painted with its own affine transformation. Independently, MuPDF produces a text trace containing glyph IDs, positions and character-code candidates.

Neither representation alone provides everything required for our future recognition pipeline:

- The visual definition tells us what a glyph looks like and how it is placed.
- The text trace provides the native font and character-code evidence, as well as the origin, bounding box, direction, paint sequence and available span properties.
- The font resource table describes the font objects used by the PDF.

Glyph association joins these records where the correspondence is uniquely supported. It is **not OCR** and does not change the shape that is rendered. It creates the necessary bridge between the page's visual representation and its future Unicode representation.

### 7.2 Algorithm implemented in `associate_glyphs()`

The documented function is invoked once by `page_data()` after both the SVG scene and native text trace are available.

**Step 1 — Collect the font evidence.**  
For each native font resource, the function records the corresponding PDF cross-reference ID (xref), font kind and whether a ToUnicode entry is present. It strips the conventional six-capital-letter subset prefix from font names when comparing them, rather than treating every subset prefix as part of the family name. Candidate xrefs are retained. A single `font_xref` is assigned only when the resource correspondence is unique.

A glyph ID has meaning within its font; glyph ID 37 in one font does not prove that glyph ID 37 in another font represents the same character.

**Step 2 — Preserve the native trace and code candidate.**  
Each trace record retains its original renderer properties and receives a unique occurrence ID for the document. The existing numeric `code` returned by MuPDF is retained. A valid Unicode scalar is also represented as a character candidate, separately from the accepted `unicode` field.

The code returned by `get_texttrace()` is a decoded candidate. It is not necessarily the original character code from a PDF content stream. The current code does not reconstruct that original code separately.

**Step 3 — Examine available Unicode evidence.**  
The association function assigns the source label **From document** when its checks allow the decoded Unicode value to be retained. Replacement characters, invalid scalars, private-use characters and unsuitable control or unassigned characters are not accepted as identified characters.

Opaque Type 3 fonts deserve special treatment. Some such fonts return apparently valid Latin characters even though the underlying font encoding uses arbitrary names for its graphical shapes. Without a suitable ToUnicode entry, the current function checks any meaningful Encoding/Differences names using FontTools' Adobe Glyph List and accepts a decoded value only where the relevant name agrees. If the evidence is insufficient, it retains the candidate but leaves the identity **Unidentified**.

This is deliberately conservative. Even a value classified From document is not independently certified correct: a PDF may contain a wrong Unicode mapping, and the presence of a ToUnicode entry is not a proof that every individual mapping was decoded correctly.

**Step 4 — Create a spatial lookup index.**  
For each eligible native glyph, transform its origin into displayed page coordinates using the PDF's rotation matrix. Index the occurrence by glyph ID and a small coordinate cell. The current rounding tolerance is 0.001 PDF point, used to absorb numerical serialization roundoff. It is not a paragraph-gap rule or a formula-distance heuristic.

Native invisible text and records without a painted glyph ID are retained, but are not forced into visible graphical matches.

**Step 5 — Traverse the SVG scene recursively.**  
The function walks the scene tree, collecting reusable graphical definitions and painted glyph-use references. Definitions inside non-painted definition scopes (such as reusable definitions, clipping paths and masks) are not counted as separate painted occurrences. Visible references to their contents are considered where applicable.

A glyph definition can itself contain multiple paths or images. The whole reference is preserved. The function does not mistake each stroke of an integral, each part of a Type 3 glyph, or an unrelated arbitrary graphical line for an independent character.

The applicable SVG matrix transforms from ancestor and local nodes are composed. Any x/y placement of a glyph use is included in the transform. Unsupported or unreliable transform information is not replaced with a guessed position.

**Step 6 — Match occurrence candidates.**  
Compare the displayed origin and glyph ID of a visible graphical use with the native trace lookup. Candidate origins must agree within the rounding tolerance. The search uses the neighbouring coordinate cells rather than comparing every glyph with every graphical reference on the page.

Unambiguous matches can establish a page-local correspondence between the renderer's SVG font reference and a trace font name. Where that correspondence is consistent, it can narrow coincident matches involving different font names. The original positional candidates are retained when narrowed.

**Step 7 — Require uniqueness in both directions.**  
A definitive match is stored only if:

1. There is exactly one eligible candidate trace record for that graphical use.
2. The trace occurrence is not also a candidate for another graphical use.
3. The referenced graphical definition is present.

If these conditions are not satisfied, the association is marked ambiguous or unmatched. Overlapping draws of the same glyph at exactly the same location are a typical reason why a forced one-to-one link would be unjustified.

**Step 8 — Record the result, without replacing the visual scene.**  
The JSON stage retains the original trace fields and graphical definitions and adds fields describing the association, candidates and Unicode evidence. The JSON browser uses those fields for inspection. A change to a Unicode candidate does not repaint the original physical glyph.

### 7.3 Important fields

Additional fields on native glyph trace records include:

| Field | Meaning |
| --- | --- |
| `font_xref_candidates` | Possible matching PDF font-resource IDs |
| `font_xref` | Unique font-resource ID, or null |
| `unicode_candidate` | MuPDF's decoded candidate represented as a Unicode character, where valid |
| `unicode` | Retained Unicode identity, or null when not established |
| `unicode_source` | From document or Unidentified |
| `unicode_evidence` | Explanation of the evidence or the remaining uncertainty |
| `association` | matched, ambiguous or unmatched |
| `visual_id` | ID of the matched graphical-use scene node, or null |

The page's new `glyph_uses` records retain the scene node and reference-definition identifiers, SVG font token, recorded glyph ID, displayed origin, composed transform, original data-text hint, candidate trace IDs, association status and matched native occurrence ID (`glyph_id_ref`, when unique).

The two association directions are complementary. A trace record can lead to its graphical-use record, and that graphical record can lead back to the trace. The graphical definition itself is already present in the SVG scene; its outline is not duplicated for every occurrence.

### 7.4 Example: a Greek character without a reliable mapping

Suppose the PDF uses a particular graphical definition for Greek nu in 500 places. The renderer has the graphical shape, and every occurrence has a placement transform. If the association is unambiguous, the function links the corresponding native glyph traces to those graphical occurrences, even if their Unicode identities remain unknown.

When the future recognition stage establishes that the relevant glyph identity is nu (U+03BD), that conclusion can be reused for the other matching occurrences rather than sending 500 independent copies to OCR. The character is still shown in the physical review exactly as it was originally represented by the renderer.

There is an important distinction here: the current association code establishes occurrence-level links. It does not yet implement persistent document-glyph fingerprints, grouping of unique glyph identities across documents, reference-shape matching, foreign-font equivalence, GLM-OCR calls or application of corrections. Those are the next developments. A fingerprint for the same glyph shape must be designed carefully because separate contexts, font encodings or glyphs with similar visual forms can have different semantic meanings.

Typing, font style, and script position also remain distinct. A raised nu is not a different underlying Unicode letter simply because it appears as a superscript. The future semantic parser must assign the relationship between that letter and its base expression using geometry and mathematical structure, not by changing the character's identity.

## 8. Validation and results to date

The glyph-association package was tested on all pages of four available scientific papers during its development. The table reports physical glyph occurrence associations, not unique font glyphs or Unicode recognition accuracy.

| Document | Physical pages | Glyph occurrences | Matched | Ambiguous |
| --- | ---: | ---: | ---: | ---: |
| 6424.pdf | 7 | 36,151 | 36,135 | 16 |
| abdi.primer.pdf | 36 | 110,373 | 110,373 | 0 |
| bullier04rivage.pdf | 78 | 216,043 | 216,039 | 4 |
| wallis96model.pdf | 32 | 116,090 | 115,986 | 104 |
| **Total** | **153** | **478,657** | **478,533** | **124** |

The observed occurrence association rate was approximately **99.974%**. No association was forced for the remaining 124 ambiguous occurrences in that benchmark.

The previous development run also checked:

- Synthetic pages rotated at 0, 90, 180 and 270 degrees, including overlapping and invisible text.
- Preservation of the original SVG scene and original physical fields on representative pages from all four papers.
- Equality between the seven physical page records and their embedded HTML review data for 6424.pdf.
- Successful single-document extraction and repeat processing with direct overwrite.
- Python compilation, JavaScript syntax and source ZIP integrity.

On the four-paper benchmark, the conservative Unicode evidence policy retained a document-derived identity for 43,969 occurrences and left 434,688 unidentified. Many of the latter are repeated glyph occurrences in fonts lacking reliable mappings, not distinct recognition problems. The large number does not mean that the page shapes or geometry have disappeared, or that OCR must be called hundreds of thousands of times.

These figures were recorded during the development of the glyph-association package; this report did not rerun the benchmarks. IntroCyb.pdf was unavailable in that development run and therefore cannot be included in the results. No result in the table demonstrates that the scientific equations or reading order have yet been semantically reconstructed correctly.

## 9. Overall processing workflow

The current and planned pipeline can be understood as follows.

```text
Source directory / NSF connector export
                   |
                   v
     Read or generate manifest                 IMPLEMENTED
                   |
                   v
      Physical PDF extraction                  IMPLEMENTED
                   |
          +--------+--------+
          |                 |
          v                 v
  Native glyph traces   SVG graphical scene
          |                 |
          +--------+--------+
                   |
                   v
      Glyph association + document             IMPLEMENTED
             Unicode evidence                  in latest package
                   |
                   +----------------------> Per-page JSON review
                   |                         IMPLEMENTED
                   v
      Unique document-glyph identities        PLANNED
                   |
                   v
      Consult persistent database and         PLANNED
       imported reference-font records <--- Installed font import
                   |                        (glyph-reference / SQLite)
                   |                        IMPLEMENTED
                   v
      Targeted OCR for remaining              PLANNED
      unknown identities; reuse results
                   |
                   v
         Human glyph review and relabel       PLANNED
                   |
                   v
      Geometry-aware document layout          PLANNED
                   |
                   v
      Recursive semantic grammar / MathML     PLANNED
                   |
                   v
      RAG-ready JSON and other formats        PLANNED
```

## 10. What remains to be developed

The next task is recognition of the still unidentified document glyphs. The reference inventory and physical associations now provide the preliminary data for that stage.

The intended recognition sequence is:

1. Collect the document's own trustworthy Unicode evidence and retain its provenance.
2. Establish consistent unique glyph identities and occurrences within a document, taking care not to confuse equal numeric glyph IDs in different fonts.
3. Consult existing persistent document-glyph identifications and the reference font library.
4. Use contextual or isolated OCR only for the remaining unidentified identities, with appropriate CPU/GPU processing.
5. Record evidence, conflicts and results in a persistent document-glyph dictionary.
6. Provide a practical browser-based glyph review interface that supports corrections and applies a corrected identity to the appropriate recurring occurrences.
7. Implement glyph-audit and relabel so that correction does not require running expensive recognition again.

After glyph recognition, the next large problem is document layout and semantic parsing. The agreed design includes physical pages, layout regions and columns; headings, paragraphs, lists, figures and their captions/labels; tables, footnotes, headers, footers and mathematical expressions. The parser must use geometry, reading direction, fonts, baselines and the agreed structural boundaries. It must not allow grouping across siblings, and should treat paragraph as the default semantic classification where no other structure is justified. Mathematical structure must preserve right and left indices, nested subscripts and superscripts, accents and large-operator limits. Presentation MathML remains the planned representation for mathematical expressions.

That will allow the author-intended logical content to be written in a suitable semantic JSON structure and subsequently rendered or exported for RAG, HTML, Markdown, plain-text access and other required formats. These are design objectives, not features claimed to be implemented in the current source.

## 11. Summary and current status

The five GitHub commits establish a new compact command-line program, dependency checking, a single manifest mechanism, physical PDF-to-JSON extraction, page-by-page browser reviews, shared configuration and a parallel persistent reference-font importer.

The latest, not-yet-committed package adds the physical association between the PDF renderer's graphical glyph references and its native glyph trace records. This establishes links for nearly all tested occurrences without using OCR and preserves uncertainty instead of manufacturing character identities.

The major distinction from the previous extractor is the separation of faithfully retained visual information from its interpretation. We now have the physical material to build the later glyph-recognition and recursive parsing stages without allowing OCR or a classification heuristic to change the reconstructed appearance of the original page.

The current system is **not yet ready to replace the semantic RAG extractor**: it has not reconstructed the scientific text, equations, tables or reading order. Its job today is to collect, preserve and expose the physical evidence from which those structures can be reconstructed.

## 12. Source verification

This report was prepared from the actual five GitHub commits linked in Section 2, their changed-file patches, and the individual committed source blobs at `fde05f6eea976188dab00524f848f64f992df0a4`. The latest saved package, `dex_v0.1_Glyph_Association_Source.zip`, was inspected directly and its file blobs compared to the committed baseline.

Latest package SHA-256:

```text
4c4b5d7df50bff5b08dc792a3c21841b429ad920801adb6ac9f58848a9b5cbfc
```

The report does not infer additional Git commits from the intermediate ZIP packages. All changes described after the fifth commit refer to saved development source rather than a falsely attributed GitHub commit.
