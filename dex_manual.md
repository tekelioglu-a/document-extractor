# DEX — Document Extractor v0.1

**Purpose, operating manual and source-code reference**  
Project: Local LLM — scientific document extraction  
Repository: [tekelioglu-a/document-extractor](https://github.com/tekelioglu-a/document-extractor)  
Date: 29 December 2026

This manual describes the v0.1 page-layout development build. Version 0.1
is deliberately unchanged. The original development history and previously
reported benchmarks are retained separately from current functionality.
Review runs through one localhost server. Physical JSON remains authoritative;
the new derived `page-layout.json` is not a replacement for it. No duplicate
per-page HTML is generated.

## Contents

1. [Purpose, operating principles and intended use][link-1]
2. [User interface and operating examples][link-2]
3. [Source code, data structures and development history][link-3]

## 1. Purpose, operating principles and intended use

### 1.1 Purpose and fundamental principles

DEX is being developed to convert a collection of scientific documents into a
reliable, machine-readable representation suitable for subsequent
retrieval-augmented generation (RAG) with local language models, including Qwen3
under Ollama. Ultimately it must preserve the author's prose, mathematics,
typography, figures, tables, captions, reading order and bibliographic metadata.

The present implementation deliberately does **not** attempt to accomplish all
these tasks in one operation. We restarted the project after the earlier
extractor became difficult to maintain and repeatedly introduced regressions
during layout and formula reconstruction. The new architecture separates the
physical representation of a PDF from its semantic interpretation.

The governing principles are:

- Keep the code short, readable and extensively commented where the purpose or
  algorithm is not obvious.
- Implement each rule in one authoritative place. Do not duplicate layout,
  recognition or rendering decisions in independent code paths.
- Use the PDF renderer's own representation of the page rather than
  reconstructing the visual page from a transcription or OCR output.
- Retain the original glyph shapes, graphical objects, geometry and
  transformation information before attempting to identify characters.
- Use information supplied by the document itself before consulting reference
  fonts or calling OCR.
- Avoid running OCR repeatedly for identical glyphs. Persist validated
  identities so that future processing can reuse them.
- Do not invent characters, formula structures or document-specific corrections.
  Uncertainty must remain visible.
- Apply general rules to all documents, not rules specific to one benchmark
  paper.
- Use all available logical CPU processors where possible; use the GPU when
  appropriate in the future recognition stages.
- Keep physical extraction, glyph recognition, document layout and semantic
  parsing separate, without competing interpretations of the same page.


An important consequence is that a page can already be reproduced visually even
when the Unicode identity of some of its glyphs is unknown. This is expected: a
PDF viewer needs the shape of a character to paint it, while a language model
needs its textual meaning.

DEX is intended for a private local research system, particularly a collection
of books and scientific papers on neural networks. It sits between the NSF
connector (or an ordinary filesystem collection) and the future segmentation,
embedding, indexing and retrieval stages. It is not itself a language model, a
model-training system or a vector database. RAG supplies relevant passages to a
model at query time rather than changing its trained weights.

### 1.2 Lessons from the discarded implementation

The following are design requirements established during development. The
semantic rules are design requirements. The current implementation and its
verified limitations are described in Sections 2 and 3; not every requirement
is yet fully validated.

- Separate the authoritative physical scene from character identity and semantic
  structure. Never alter the original page appearance merely because recognition
  changes.
- Keep a single implementation of each rule, one shared renderer, one recursive
  parsing mechanism and one authoritative hierarchy. Avoid redundant fallback
  algorithms and unapproved architectural changes. Keep code compact and explain
  non-obvious decisions in comments and function documentation.
- Use document evidence first, then persistent identifications and
  reference-font matching, then targeted OCR where needed. Do not make manual
  approval of every glyph or document mandatory. Distinguish glyph identity from
  typography and mathematical position.
- Catalogue glyphs during document processing, not when opening an editor.
  Persist corrections and occurrence references; load contextual samples on
  demand. Relabel separately without re-extracting PDFs or repeating OCR.
- Preserve document ownership and isolate siblings absolutely: no grouping
  across pages, columns, layout regions, subfigures or other sibling scopes.
  Establish immediate child scopes before recursively processing them.
  Reconsider incorrect boundaries at the parent level rather than merging across
  siblings.
- For horizontal writing, establish horizontal groups before competing vertical
  groups, preserving structurally evidenced mathematical ownership. Protect
  nested scripts, fractions, limits and operands before finalising paragraph
  boundaries. Do not impose arbitrary limits on expression length, nesting depth
  or number of components.
- Treat paragraphs as the default text structure. Use geometry, alignment,
  indentation, baseline, font and spacing evidence; do not infer mathematics
  merely from Greek letters, unknown glyphs, centring or non-English text.
  Displayed mathematics belongs within paragraph content, not an independent
  formula block.
- The agreed three-times-gap rule compares an external gap with the immediately
  preceding internal gap, not an average. It is intended to preserve connected
  regions. For horizontal mathematical expressions, a large internal gap alone
  does not end the expression; positive evidence of resumed prose or a scope
  boundary is needed. Vertical formula expansion may stop at the threefold gap
  or confirmed prose. Figures and tables retain the threefold-gap or margin
  rule, subject to sibling isolation and separate caption ownership.
- Preserve nested left and right scripts using the agreed baseline displacement
  of 2% of the immediate parent font size, corroborated by geometry. A visible
  font-size distinction is at least 2% of the larger representative body font size. Hanging
  indentation is a paragraph boundary cue, not a bibliography-specific
  classifier.
- Keep figures as complete rendered images, with separate captions and editable
  image-relative labels; avoid duplicating labels as ordinary prose. Keep
  tables, merged cells and notes structurally intact. Distinguish extensible
  delimiter components from complete characters and assemble them generically.
  Use Presentation MathML for mathematical structure, not document-table markup
  for matrices.
- Test on independent documents as well as stress-test papers. Document-specific
  expectations belong in regression tests, never production recognition rules.
  Preserve previous successes, report failures, and distinguish measured
  association rates from semantic accuracy.

## 2. User interface and operating examples

### 2.1 Configuration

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

Relative configuration paths are resolved relative to the directory containing
`dex.conf` , not relative to an arbitrary working directory. Home-directory
expansion with `~` is supported. Explicit command-line paths retain their
conventional working-directory semantics.

For example, when DEX is installed in:

```text
~/airesearch/doc_extractor/
```

the standard glyph database resides at:

```text
~/airesearch/glyphs/glyphs.sqlite3
```

The four existing keys remain required. A fifth, optional key, `reviewer`,
contains `layout_classes`, a mapping from grammatical class name to
`{"enabled": true, "color": "#d7edc8"}`. The distributed configuration
contains all 22 class settings. Preserve your local paths when updating the
configuration. The reviewer writes only its own preference values, retaining
the existing settings. Do not add undocumented top-level settings. Set the
appropriate `WSL` , input and output values before running on a native Linux
computer.

### 2.2 Preparation

From the project directory, activate the existing correctly installed Python
environment:

```bash
cd ~/airesearch/doc_extractor
source .math_venv/bin/activate
which python
python -m pip --version
./dex check-tools
```

If setting up a new environment, install the required system programs using the
operating-system package manager and the Python packages into that environment.
The repository's `requirements.txt` records the established environment,
including pix2tex intended for later maths work. It is not a minimal
list of dependencies required for physical extraction alone. The report does not
assume the pinned environment can be recreated on every Python/platform
combination without checking compatibility.

For unresolved painted glyphs, run uses the local Ollama GLM-OCR model.
Install and start Ollama locally, then obtain the model (once):

```bash
ollama pull glm-ocr
ollama list
```

The running Ollama server must be reachable at 127.0.0.1:11434 in the
environment where DEX runs. DEX does not start Ollama, download models or
send glyphs to a remote service. If local OCR is unavailable, a warning
is printed once per run. Unresolved painted glyphs appear as red question
marks in Recognised view; Original PDF preserves their actual ink.
An identified glyph needs no approval. Successful OCR identities are reused;
explicit reviewer decisions, including an explicit unknown, take precedence.
Pix2tex is not called by Stage B3; mathematical delimiter verification is
reserved for the maths-recognition stage.

### 2.3 Options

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
| `-j WORKERS` | Positive worker limit | Used with run and glyph-reference; default is all available logical CPUs |
| `-f`, `--fast` | Skip OCR | Valid only with run; all other operations and saved glyph decisions are retained |

The source options are `linux` , `windows` , `all` or a directory path. When
`-s` is omitted, `all` is selected. With `WSL: "Y"` , this searches Linux and
Windows fonts; with `WSL: "N"` , it searches Linux fonts. Explicit `-s windows`
requires WSL to be enabled. The earlier name `win11` is no longer the command
option.

### 2.4 Commands

| Command | Implemented? | Purpose |
| --- | --- | --- |
| `check-tools` | Yes | Check libraries, tools, CPU availability and local Ollama models |
| `manifest` | Yes | Reuse or create the collection inventory |
| `glyph-reference` | Yes | Build or incrementally update installed-font reference database |
| `run` | Yes | Process manifest, extract physical data, associate glyphs, populate catalogue, index physical page byte ranges and recognise page layout |
| `review` | Yes | Unified document, glyph and page-layout review interface |
| `page-layout` | Yes (Stage C) | Recognise grammatical document structure, tables, figures, lists, footnotes and supported mathematical expressions from existing physical JSON |
| `rag` | Yes | Export the reviewed semantic tree as rag.json without PDF extraction or OCR |
| `glyph-audit` | No | Planned audit of identified/unidentified document glyphs |
| `glyph-refresh` | Yes | Apply stored corrections without repeating physical extraction |

### 2.5 Example invocations

#### Page layout (Stage C)

For a fresh extraction and review:

```bash
./dex run -f
./dex review
```

Fast mode (`-f` or `--fast`) prints
`DEX: Fast mode enabled. OCR will be skipped.` before processing.
It does not initialise or contact Ollama; physical extraction, catalogue
registration, saved OCR and human labels, measured glyph dimensions, and
page layout remain unchanged. Use `./dex run` for normal OCR recognition.
The worker count is independent of fast mode; for example
`./dex run -f -j 4` uses four extraction workers.

Run now writes both physical.json and page-layout.json per successfully
processed PDF. Fresh extraction records visible glyph geometry directly and
automatically applies saved labels and new recognition results before layout.
Re-extract older physical JSON to obtain the new geometry fields; page-layout
alone never reconstructs glyph ink. There is no diagnostic mode or option. Use
page-layout only to regenerate existing physical documents without extraction.

The layout command reads the registered physical documents in the selected
output corpus (default_output, or `-o OUTPUT`). It does not run extraction,
OCR, reference matching or the glyph catalogue builder. Without `-i` it
processes every registered document in that corpus. Optionally specify the
registered relative PDF path, a physical.json path, an output subdirectory, or
an absolute original PDF path ending with the registered source path.

```bash
./dex page-layout -o /path/to/output
./dex page-layout -o /path/to/output -i paper.pdf
```

The command writes one `page-layout.json` beside each `physical.json`, using
atomic replacement. It prints one completion line per processed document;
errors are reported and cause a nonzero return code. The file contains the
recognised page-level grammar hierarchy, displayed-coordinate bounding boxes,
original physical object IDs, and explicit unassigned IDs. Stage C
recognises headings, paragraphs, figures, tables and lists inside each column. A paragraph
can contain multiple lines, including a hanging first line; minor font-size
differences and inline emphasis do not alone start another paragraph.
Figures directly contain one or more images with original scene references
and optional image markers, followed by figure text and an optional caption.
All associated labels, titles, scales and legends are figure children,
whether inside or outside the graphical image boundaries.
Captions use the same paragraph recogniser as body text, with no line-count
limit. Use the figure, image, image marker, figure text and caption classes
in the reviewer to check the boundaries and original PDF together.
Regenerate page-layout.json and rag.json once with the revised grammar;
physical extraction and OCR need not be repeated.
The existing ten-colour, eight-pattern and opacity preferences are unchanged.
Header and footer recognition is unchanged. Marked footnotes now own their blocks. Tables include
logical rows and separately scoped cells, with optional titles and notes.
Ruled cells retain their actual bounds, including merged cells. Text-based
tables use repeating alignments, column corridors and local line pitch;
individual physical lines do not automatically create new rows. Residual
unrecognised graphics may remain on the column with contents_deferred: true.
Supported mathematical expressions are emitted as Presentation MathML; headings permit only text and line breaks.
Unmarked note material remains ordinary paragraphs rather than fabricated markers.
Physical geometry and text identity still come from physical.json.
No additional runtime extraction library is required.

To review a document from an earlier run, regenerate its sidecar using
`./dex page-layout`; there is no need to repeat physical extraction. A
page-level horizontal separator is a recognition clue, not an emitted semantic node. Its
original physical rule ID belongs to the page. A standalone block-level rule may emit a separator. A whitespace separator consumes
no object. Marginal decoration and fully off-page objects remain
explicitly listed in `outside_layout` (a subset of `unassigned`).
The parser is currently serial. `-j` controls parallel physical page
extraction and reference-font import, not catalogue registration, glyph refresh,
layout or the sequential OCR request loop. The latter can dominate runtime
on documents with many unidentified glyphs. During normal OCR, use
`ollama ps` to inspect loaded models and CPU/GPU placement, and
`nvidia-smi -l 1` to monitor a visible NVIDIA GPU. DEX does not select the
Ollama inference backend or force GPU acceleration. In fast mode the GPU
is not needed for OCR.

When a glyph correction is made, run `./dex glyph-refresh` then
`./dex page-layout` to regenerate the logical structure. The reviewer ignores
a sidecar whose physical size or modification stamp does not match the
registered physical JSON. The live dictionary preview is not itself the
parser input.



Check the version and options:

```bash
./dex -v
./dex -h
./dex check-tools
```

Generate or reuse a manifest, using the configured defaults or an explicit
directory:

```bash
./dex manifest
./dex manifest -i /mnt/c/QtProjects/NSFTest/samples
```

Populate the persistent font-reference database using all available font
sources:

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

For single-PDF input, the manifest of its parent directory is used and
processing is restricted to the specified PDF. If an existing manifest does not
contain that PDF, it is not selected; the manifest is not silently rewritten.

Review existing registered documents:
```bash
./dex review -o /mnt/c/QtProjects/NSFTest/output
```
Open http://127.0.0.1:8765/. The old json-browser command is removed.
Old registered physical JSON gets its page index on first access. Physical
JSON predating glyph association must be regenerated using run.

### 2.6 Output and overwrite policy

```text
output/
├── 6424/
│   ├── physical.json
│   ├── page-layout.json
│   └── rag.json (after dex rag)
├── abdi.primer/…
└── bullier04rivage/…
```
The JSON is written directly, using binary UTF-8 to obtain exact byte offsets.
Output must be outside the source directory. The page byte ranges are stored
in SQLite, not duplicated as page HTML. Older HTML files remain on disk, but
are no longer used or regenerated. An interrupted direct write can leave
incomplete JSON; rerun the document if that happens. Do not run extraction
and glyph-refresh concurrently.

### 2.7 Interactive glyph reviewer


Activate your existing virtual environment, then extract the documents if
they have not already been catalogued in the persistent glyph database:

```bash
./dex run
./dex review
```

The configured `default_input`, `default_output` and `glyph_directory` in
`dex.conf` are used. You can select an alternative extraction directory:

```bash
./dex review -o /mnt/c/QtProjects/NSFTest/output
```

Open **http://127.0.0.1:8765/** in Firefox while the command is running.
Stop the editor with Ctrl+C in the terminal. Do not delete the glyph database.
If necessary, update physical JSON by running DEX; older physical JSON
without the glyph-association records needs to be updated first.

#### Review controls

- **From document**: a Unicode value was obtained from the PDF's decoded text
  and recorded by physical extraction. It can be corrected.
- **Unidentified**: no reliable decoded Unicode identity was recorded, or the
  reviewer explicitly marked the identity unknown. Assign a character to save
  it.
- **From geometry**: an empty glyph procedure with positive advance was
  interpreted as spacing.
- **GLM-OCR**: a local OCR result was accepted automatically; it remains
  editable and has not been human verified.
- **Human verified**: the reviewer explicitly saved or approved the identity.

Use Exact character to search for a specific character, or the general search
to find Unicode names, font names, IDs and status. Click a row to view its
original glyph and source examples. Each source example uses the original
physical JSON scene, not a newly OCR-processed image. The Uses count is the
number of recorded occurrences in the selected output corpus.

The left panel supports individual replacement drafts, selected batch
corrections, shared-character assignment, approvals and independent bold/italic
changes. The right panel supports Latin, Greek, maths, logic, quotations,
apostrophes, primes, combining marks, delimiter components and ligatures.
Undo restores a previous saved decision. Revision checks prevent stale browser
tabs from overwriting newer edits. Approval of correctly mapped glyphs is not
required; review only those needing correction.


The catalogue columns are Select, Original, Current, Name, New character,
Status, Uses, Stored style and Font. The left panel is the catalogue; the right
panel provides character palettes and contextual evidence. Select a row to
inspect the original shape and examples from its source pages. Use the
exact-character filter to distinguish visually similar symbols, such as Latin v
and Greek ν, or ∥ and ‖. Select multiple rows to approve correct mappings
together or assign a shared character where justified. A ligature may map to a
sequence such as fi; a delimiter component is not necessarily a complete
bracket. Bold and italic are independent of Unicode identity.

Identified whitespace (including nonbreaking spaces and other Unicode space
characters) is omitted from the Glyph Review catalogue, searches, counts and
glyph selection. The original occurrence, mapping and correction history
remain in SQLite and the extracted documents. Unknown glyphs are not hidden.
The Current and Status headers always sort ascending; Uses always sorts
descending. Repeated clicks do not reverse the order. Click the yellow
question mark next to the status selector for explanations of All glyphs,
Unidentified, From document, From Geometry, GLM-OCR and Human verified.
Hover over any palette button to see its official Unicode name followed by
its code point; multi-character assignments show each constituent's name and
code point.

#### Example: correct a misidentified character

1. Start `./dex review` and open [localhost:8765](http://127.0.0.1:8765/).
2. Find the suspect glyph, inspect its original shape and contextual examples,
   and select the appropriate Unicode character from the palette.
3. Save the correction. SQLite is updated immediately; physical JSON is not
   rewritten.
4. Stop the server with Ctrl+C, then run `./dex glyph-refresh`.
5. Inspect the affected document pages. The original visual scene must remain
   unchanged. If the correction was mistaken, undo it in the reviewer and run
   glyph-refresh again.

Glyph refresh applies stored Unicode and typography corrections to registered
occurrences, updates physical JSON and refreshes its page byte offsets and
registry metadata. No HTML is generated. It does not reopen PDFs, scan the
manifest or perform OCR. Repeated glyph-refresh without new changes should not rewrite
files. Use the same output corpus for extraction, review and glyph-refresh.

The Source examples section displays up to three samples at a time. Previous
examples and Next examples traverse additional occurrences.

### 2.8 Document review

Choose Document Review in the same localhost interface. The document selector, zoom slider, Glyph boxes and Original PDF controls appear in the first toolbar row only in this mode. The default rendering
uses recognised Unicode from the extracted physical JSON plus a read-only
preview of current dictionary decisions. Document-derived Unicode is used
without requiring human approval. Unresolved painted glyphs appear as red question marks, including glyphs with
original graphical outlines. They remain unresolved in the dictionary,
navigation and counters; when glyph boxes are enabled, unresolved boxes are
red. Empty ink is not marked as a painted glyph. Select Original PDF
when you need to compare the actual source shapes. Neither display changes
the stored Unicode identity.
Images and non-text graphical elements are retained by the common scene
renderer. Browser fonts approximate original typefaces; the recorded
placement and rotation remain authoritative. For Type 3 fonts the visible
ink bounds are used because nominal trace sizes can be misleading. See Section
3.3.1 for the distinction between nominal size and visible height.

Document Review displays one logical page at a time. On a recognised facing-page
spread, the existing physical scene is clipped to the logical page's bounding
box. The dropdown and Page Index show the physical sheet number and half:
1-a, 1-b, 2-a, 2-b, and so on. If only one half is occupied, only its label
(a for left, b for right) appears. Whole-sheet pages retain their plain physical
number. Without a current layout, the reviewer falls back to physical sheets.
The original scene and glyph IDs are not split or rewritten. Previous Page and
Next Page move through these views in reading order, with zoom and clipping
applied identically in recognised and Original PDF modes. The next line,
Unresolved Glyphs, Previous Glyph and Next Glyph, follows logical-page order
and then native occurrence order within each view. Counters are scoped to the
current logical page; sheet-only records remain reachable from its first view.
Unavailable links remain visible in legible grey. Counters distinguish
registered
occurrences and unique unresolved identities. Click any glyph to open its exact
dictionary entry. If the graphical association is ambiguous, select one of the
candidate identities instead of silently guessing. The clicked occurrence is
the first contextual sample. Return to document restores page, zoom, scroll
position and selection. A dictionary correction is visible in the preview when
returning; only glyph-refresh writes the effective labels to physical.json.

#### 2.8.1 Immediate feedback versus batch glyph refresh

| Operation | SQLite dictionary | physical.json |
| --- | --- | --- |
| Save or approve a glyph correction | Updated immediately | Unchanged |
| Undo a correction | Updated immediately | Unchanged |
| Return to document review | Current labels read for display | Unchanged |
| Run `./dex glyph-refresh` after stopping the reviewer | Saved decisions read | Changed documents rewritten and page offsets refreshed |

The server's `registered_page()` returns the stored page plus
occurrence-to-identity mappings and current dictionary labels. The renderer's
`effectiveGlyph()` prefers those labels over the saved JSON Unicode. This is a
display overlay, not a physical JSON write. Unresolved navigation also uses the
current dictionary, so correcting one identity can remove many occurrences from
navigation immediately. No PDF extraction or OCR is repeated. To check this
independently, compare
`sha256sum /mnt/c/QtProjects/NSFTest/output/6424/physical.json` before and after
a correction and then after glyph-refresh. The first two hashes should match; the
third changes if effective labels in that document change.

Both modes share the same API page reader and scene.js renderer.
A page byte offset in glyph_pages allows the server to seek directly to
that page. Only the requested physical page is sent to the browser during normal navigation; Entire JSON explicitly requests the full matching semantic sidecar. Navigation uses
existing occurrences joined to dictionary decisions, grouped by the current
layout sidecar's PAGE ownership, without a new table. The physical page API
remains unchanged for glyph contexts.
No offline review HTML, PDF reopening, OCR or external services are involved.

### 2.9 Page-layout backgrounds in Document Review

Open the existing reviewer and select Document Review. In the right-hand
panel, use the **Page-layout classes** drop-down. Its **All** checkbox
selects or clears all classes; a mixed selection is indicated by the
indeterminate state. Each class has a separate visibility checkbox and one combined colour-and-pattern swatch, fixed on the left. Click the swatch to expand both palettes and the opacity slider.
The names form a grammar-derived tree with deeper nesting, vertical branches
and T-shaped connectors. The grammatical sequence takes priority; equivalent
alternatives are alphabetised. Shared productions are shown once at their
shallowest rank. Maths is under Paragraph because the revised grammar excludes mathematical expressions from Heading. There are ten choices: pastel red,
orange, yellow, green, turquoise, blue, violet and pink, plus light grey
and grey. Existing saved colours remain unchanged until explicitly selected.

Choose no pattern or one of eight black patterns: dots, circles, herringbone,
pinstripe, diagonal, broken pinstripe, broken diagonal and crosses. The
independent pattern opacity slider runs from 0–100%, default 35%; a low
opacity keeps the original content legible. Colour, pattern and opacity
preview immediately. Click outside the drop-down to close it; clicking
inside its controls leaves it open. Visibility, colour, pattern and opacity
are saved in dex.conf and restored on restart. Older preference records
without pattern or opacity are treated as none and 35% respectively.
When installing this source update over an existing copy, retain your local
dex.conf to keep your input/output paths and reviewer selections; the old
preference format is accepted without a manual migration.

The backgrounds are drawn over the authoritative scene in a multiply-blended
layer. Each pattern includes an opaque base colour, so specific descendants
replace ancestor backgrounds rather than accumulating their patterns. The
layer does not capture mouse events; normal glyph selection, original
outlines, glyph boxes and logical-page navigation remain available. With no
current layout sidecar the existing physical review is still available.
Preference-save errors are reported in the control area.

The browser does not perform recognition. It can request explicit line corrections to the saved semantic tree.
By default the right pane shows a readable grammatical tree of the saved
logical page. Only the page root opens automatically; its immediate children
are visible but collapsed. Use **Current page** to return to this view and
**Collapse all** to close every descendant of the current tree root. This
keeps the root expanded and does not discard unsaved editors. Closing any
individual parent also collapses all its descendants; reopening it reveals
only its immediate children, still collapsed. Each paragraph
and heading displays its text continuously in a larger proportional font;
expand the element to see its individual lines with Locate, Edit and Delete. Expand a line to inspect its constituent text and maths.
Other grammatical elements are individually collapsible. Nested elements
are indented with continuous CSS-drawn connectors. The vertical lines run
beside previews, maths and editors and terminate at the last sibling. After
a line correction, the matching ancestor path reopens for convenience.
Bounding boxes, occurrence IDs and the
JSON children-array wrapper are not displayed in this view.
Locate highlights the original physical bounds with a bright orange dashed
3-point rectangle at constant screen thickness, and navigates to the matching
logical page if necessary. Entire JSON selects the complete matching
page-layout.json, including metadata and physical sheets. Enable Raw JSON
to see all of the original stored properties and arrays, including bbox.
Physical properties and existing glyph editing remain in their separate
collapsible section.

**Line corrections:** Expand a paragraph or heading, then select Edit on the
desired line. One editor accepts prose and inline Presentation MathML
(e.g. `<math><msub><mi>x</mi><mn>2</mn></msub></math>`). The existing rendered
math preview remains above the editor; unchanged formula structures are
retained. The editor is textual, not a graphical formula authoring tool.
Headings do not accept MathML expressions. Save applies the change immediately;
Cancel discards the draft. Delete asks for confirmation and removes only the
semantic line. Undo line correction reverses the latest active correction in
the selected document, including deleted lines. Repeat Undo to step back.
If a sole line is deleted, its empty paragraph/heading is removed; empty
optional wrappers are pruned without deleting sibling content. Line controls
are available for paragraph and heading lines, not arbitrary graphical labels.

The original PDF and physical.json are not changed. The existing
glyphs.sqlite3 stores a line correction journal and the uncorrected tree of
each edited physical sheet so that deletion and undo do not require
re-extraction. The actual page-layout.json is rewritten atomically and
published in corrected form, including in Raw JSON. Keep the database to
retain corrections; it is migrated automatically. Both run and page-layout
reapply corrections to the same registered source when the exact original
line occurrence set still matches. A changed grouping is reported as an
unmatched correction and remains in the database; it is never applied to a
different line by approximation. A different source identity is not treated
as the same document. Undo remains separate from character corrections.
After glyph-refresh, regenerate page-layout.json as before. After any layout
regeneration or line edit, run the RAG exporter again when ready to publish
the corrected document. The RAG file is a snapshot, not an editable tree.

### 2.10 RAG export and hyperlinks

```bash
./dex rag
./dex rag -i 6424.pdf
./dex rag -o /path/to/output
```

Use the registered output corpus; there is no need to retain the PDF for
export, to initialise Ollama, or to repeat page-layout recognition. The
exporter writes one atomic `rag.json` next to each current page-layout.json.
A missing/stale layout is an error, not a reason to rerun recognition
automatically. The document tree preserves metadata, reading order,
paragraphs, headings, MathML and its structured children, lists, footnotes,
tables, figures and captions. Each logical page includes its source label
(e.g. 1-a). Glyph occurrence IDs, recognition diagnostics, font metrics and
ordinary bounding boxes are omitted. Table cells in newly generated layouts
include one-based row/column and rowspan/colspan values, including merged
and multiline cells. Older tables without these indices retain their
existing cell bounds as legacy_cell_bounds; regenerate page-layout once to
obtain explicit spans. Figure image references identify the physical JSON,
sheet and scene crop. Each image has figure-relative x, y, width and height;
all figure text uses the same figure-relative coordinates. Older figure
trees must be regenerated before RAG export. The referenced scene is the original image evidence,
not a separately rendered raster asset. Keep the physical JSON alongside
the RAG file if the consumer needs to resolve figures.
The RAG consumer performs chunking, embeddings and retrieval; DEX is
independent of its model or vector database.

New PDF extraction records supported link annotations in each physical
page's links array, including anchor text, glyph association IDs, displayed
sheet bounds, destination and PDF annotation reference. Internal page
destinations are one-based; the target point is retained when available.
A pre-existing physical file without links has no recoverable annotation
information: rerun extraction (fast mode is sufficient) to obtain it.
The exporter attaches link IDs to the existing semantic nodes and includes
the destination in the logical page's links list. Deleted text does not
reappear as an anchor. Unanchored links remain page annotations.

In Document Review, expand Hyperlinks in the right pane for anchor text,
destination, Locate and Open where supported. The Hyperlinks checkbox
highlights clickable regions on the left; hover to see the destination.
Open navigates an internal page link or explicitly opens HTTP, HTTPS or
mailto destinations. Named, external-file and unsupported actions remain
inspectable but are not automatically executed. No link is visited by
extraction or export. The editable Document content view is still the saved
page-layout tree; the Exported RAG JSON button reads the actual rag.json,
read-only, and reports if it is outdated. Regenerate the export after
corrections, including glyph refresh followed by page-layout.

The layout-classes selector uses ├─ for a continuing sibling and └─ for
the last sibling. The editable tree draws the equivalent continuous lines
over the full height of each branch instead of inserting text prefixes.
The completion line for processing a document uses rounded-up minutes and
seconds, e.g. 305.55 seconds becomes 5 min 6 sec.

## 3. Source code, data structures and development history

### 3.1 Source tree and module responsibilities

```text
document-extractor/
├── dex
├── dex.conf
├── dex_manual.md
├── grammar.md
├── requirements.txt
├── .gitignore
├── src/
│   ├── cli-check-tools.py
│   ├── cli-manifest.py
│   ├── cli-glyph-reference.py
│   ├── cli-review.py
│   ├── cli-rag.py
│   ├── cli-glyph-refresh.py
│   ├── glyph-catalogue.py
│   ├── pdf2json.py
│   ├── params.json
│   ├── parser.py
│   ├── parser_context.py
│   ├── line_review.py
│   ├── geometry.py
│   ├── emitter.py
│   ├── review.html
│   └── scene.js
└── tests/
    └── test_page_layout.py

glyphs/
└── glyphs.sqlite3
```
The database and virtual environment remain outside the distributed source.
Hyphenated modules are loaded through importlib.import_module().

#### 3.1.1 `dex` — main program

The entry point implements `main()` , which interprets the command line and
loads the shared configuration. Input and output paths can be overridden on the
command line. It invokes the appropriate implementation module instead of
containing the extraction and font methods itself.

Both the manifest command and run command call the same `manifest()`
implementation. When `run` is selected, the returned manifest is passed to
`pdf2json.extract()` . The entry point determines worker count and resolves the
import path once.

The review command opens the unified review server; glyph-refresh applies stored
decisions. Glyph-audit remains pending.

#### 3.1.2 `src/cli-check-tools.py` — environment inspection

The `check_tools()` function checks actual Python imports, not merely the
existence of modules. At present it checks PyMuPDF, pypdf, NumPy, Pillow,
FontTools, CuPy and pix2tex. CuPy and pix2tex are treated as optional by this
check. It also checks the executable paths of `pdftops` , `tesseract` and
`ollama` ; `pdftops` is treated as required by the current diagnostic.

CPU availability is taken from the process affinity where supported. CuPy is
queried for CUDA devices if it imports successfully. The command runs
`ollama list` to report locally installed models, with a timeout, rather than
downloading or running a model.

The tools reserved for future conversion or recognition are not necessarily used
by physical extraction. At this stage, PyMuPDF and FontTools perform the actual
PDF/character-shape work; the OCR programs and GPU are not needed to generate
physical JSON.

#### 3.1.3 `src/cli-manifest.py` — collection inventory

The module starts with a detailed description of its purpose and of the
compatible manifest format. Both JSON forms describe the same information.

The hierarchy is:

- A database or source-collection record, including source type, identifiers and
  export metadata.
- A set of document records identified by replica ID and universal document ID.
- Document metadata, such as Subject, Authors, Institutions, Publishers,
  DatePublished, Keywords, Abstract, Categories, Review Status and Rating.
- Child collections for body text, images, HTML, DXL and attachments.
- Issue records and summary counters.

For ordinary filesystem documents, each regular file becomes a document record
with one attachment. The generated replica and document identifiers are
deterministic local values, not genuine Lotus Notes IDs. Unknown bibliographic
fields are null. File paths are relative to the source root. The generation
process excludes the top-level manifest files themselves and skips
symbolic/non-regular files.

Important functions:

- `manifest()`: shared entry point; chooses reuse or generation.
- `generate()`: recursively inventories regular source files.
- `validate()` : checks complete/unlimited export markers, ownership, IDs,
  relative-path safety, duplicates, child indices and counters.
- `counts()`: calculates the checkable summary counters from the records.
- `from_jsonl()` and `to_jsonl()` : convert between record-oriented and
  hierarchical representations without losing the defined document
  relationships.
- `identity()` and `require()`: shared identity and validation helpers.

If both manifest files exist, their reconstructed trees must agree. If an
existing manifest is invalid, the application reports an error rather than
silently replacing it. Reusing a manifest does not rescan or hash the actual
source bytes, and it does not automatically discover later additions to the
source directory. To create a fresh inventory after deliberately changing a
filesystem collection, first back up or move both existing manifest files. An
authoritative NSF connector export should not be discarded merely to avoid a
validation error.

The manifest can describe non-PDF attachments. Physical extraction in the
current release only processes exported PDF attachments; legacy office, HTML or
text extraction will need separate modules.

#### 3.1.4 `src/cli-glyph-reference.py` — reference-font inventory

This module builds a permanent reference library of known character shapes from
available operating-system fonts.

Main functions:

- `discover()` : identifies font files and collection face indices. Linux
  discovery uses Fontconfig's `fc-list` . Windows discovery uses
  `/mnt/c/Windows/Fonts` when enabled. A selected directory is traversed
  recursively.
- `read_face()` : reads each font face. Standard sfnt fonts use FontTools'
  `TTFont` ; PostScript Type 1 fonts use `t1Lib` . It reads available family,
  style and character mappings and extracts native outlines with `SVGPathPen` .
- `process_face()` : worker function that returns the parsed font or its error
  to the parent.
- `configure_worker()` / `TimestampFilter` : suppress only the known irrelevant
  low-timestamp diagnostics.
- `parallel_faces()` : schedules bounded outstanding worker tasks so that
  completed results can be written without keeping every font in memory.
- `glyph_reference()` : creates or opens the database, computes fingerprints,
  skips known faces, dispatches new font work, commits the results and prints a
  read-only inventory.

No OCR is performed while importing fonts. Where a font supplies an unambiguous
Unicode mapping, we retain it. Unmapped glyphs, including some symbol-font
glyphs, are retained with a null codepoint. This preserves useful shape data
without inventing an identity. TrueType/OpenType outlines are retained in font
units; Type 1 FontMatrix is applied to normalize their units to 1,000 units per
em.

Font style information is retained per face, so bold, italic, bold italic and
other forms can later contribute to typography recognition independently of
character identity. If a font uses a glyph name that is not a known Unicode
name, the importer does not simply treat that name as a character.

The following persistent tables currently exist in the new database schema:

| Table | Key fields and contents |
| --- | --- |
| `reference_faces` | SHA-256 fingerprint, face index, source path, family, style, units per em, sample count |
| `reference_glyphs` | Fingerprint, face index, Unicode codepoint or null, glyph name, glyph ID, outline |

The identity of an imported face is the fingerprint together with its face
index. Different files with the same family name are not automatically assumed
identical. Duplicate imports of identical faces are skipped. A single glyph can
have more than one encoded Unicode mapping; therefore the sample count is a
count of stored records, not necessarily of distinct visible shapes.

The final inventory is read from SQLite using a read-only connection and
corresponds to:

```sql
SELECT family, samples, path
FROM reference_faces;
```

The reference tables are now accompanied by the document glyph catalogue
described below. Neither Tesseract nor GLM-OCR reads this database directly.
DEX does not yet perform general reference-outline matching; the local OCR path works with the document glyph catalogue.

#### 3.1.5 `src/pdf2json.py` — physical extraction and glyph association

This module opens a PDF using MuPDF and extracts the physical objects that were
used to reproduce the pages. It is intentionally independent of the RAG document
grammar, paragraph recognition and formula recognition.

Its principal functions are:

- `extract(source, output, manifest, …)` : selects exported PDF attachments,
  checks safe source paths, opens each readable PDF, extracts metadata/font
  resources, creates the destination directory, starts page work, writes
  physical JSON and records its page byte offsets. It reports one elapsed-time
  line for a successfully completed document and reports exceptions on failure.
- `page_data(task)` : opens an independent PDF handle in a worker, extracts one
  physical page, calls `associate_glyphs()` and records ink bounds through
  `geometry.measure_glyphs()` before serialisation.
- `associate_glyphs(doc, page, glyphs, scene, font_records)` : connects native
  glyph trace records to their rendered graphic counterparts and retains
  available Unicode evidence. Its detailed algorithm is described in Section
  3.4.
- `encode(value)` : serializes binary font data and MuPDF geometry into
  JSON-compatible forms.

The extraction uses multiple process workers for pages. The parent writes the
final page records in the original order. The worker count is determined
centrally by dex. Each worker independently opens the PDF instead of sharing a
PDF handle across workers. The -j option controls both the font importer and
extraction. The main process executes catalogue registration, optional OCR,
glyph refresh and page layout after the physical page workers finish. The fast
flag is passed directly from the CLI to extract; it skips only creation
of LocalOCR and the recognise_document call, not the glyph refresh step.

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

The SVG scene is the authoritative visual tree. Instead of replacing a character
with similar-looking HTML text, we preserve the graphical definition that the
PDF renderer used. This is why a Greek symbol or a custom mathematical glyph can
be displayed before we know what Unicode character it represents.

#### 3.1.6 Physical JSON access in pdf2json.py

- document_directory(): maps a source PDF path to the output folder.
- write_document(): shared JSON writer used by run and glyph-refresh. Writes
  binary UTF-8, records page number, starting byte offset and byte length.
- read_document(): reads full JSON for catalogue and glyph refresh operations.
- index_pages(): one-time legacy JSON indexing using the JSON decoder.
- check_document(): verifies registered size and nanosecond timestamp.
- read_page(): seeks directly to a single indexed page and verifies freshness.

#### 3.1.7 Catalogue and unified review

- glyph-catalogue.py: owns both table schemas, dictionary path selection,
  Unicode validity, identity hashing, preview collection, occurrence
  registration, page ranges, edit validation, batch writes and undo history.
  LocalOCR and recognise_document apply local OCR to unresolved identities
  with measured visible ink, once per unique identity per document, then
  retain successful results in the same catalogue. OCR reuses a lazily
  created MuPDF display list for each page and converts RGB pixels directly
  into a Pillow image, avoiding an intermediate PNG encode/decode. The
  final padded PNG and single-character recognition rule are unchanged.
  The stable content identity still scopes opaque font glyphs; registration
  identity also includes the absolute physical JSON path. Thus extracting
  the same PDF into a second directory does not delete the first entry.
- cli-review.py: HTTP server on loopback port 8765; routes document
  selection, page retrieval, glyph queries, examples, save and undo.
  The same registered_page function loads the selected page for both modes.
  It checks registered paths and does not scan the source collection.
- review.html: both review modes, all character palettes and correction
  controls. Up to three context samples, with additional example navigation.
- scene.js: common SVG construction, page rendering, coordinate conversion
  and highlighting. Uses unique SVG definition prefixes to avoid collisions.

#### 3.1.8 cli-glyph-refresh.py

Reads registered JSON and the dictionary, applies automatic and human decisions
by occurrence identity, retains original Unicode and geometry, and refreshes
the byte index and file metadata. It never calls PDF extraction or generates
HTML. An unchanged second invocation does not rewrite the document.
Undo becomes effective in JSON after glyph-refresh.

#### Recursive page-layout implementation (Stage A through Stage C)

| File | Responsibility |
| --- | --- |
| `grammar.md` | Human-readable grammar with document → physical_page+ and physical_page → page or page page; read by the reviewer to order the class selector; not interpreted by the parser. |
| `src/params.json` | Shared tolerances and all 22 protected maths operator definitions; loaded once per run or page-layout command. |
| `src/parser.py` | Direct page-level productions, column/block repetition, heading, paragraph and figure recognition, neutral geometry lookahead, lists, footnotes and active Presentation MathML productions. |
| `src/line_review.py` | Explicit line correction journal, reversible sheet projection, supplied MathML validation and replay after the unchanged physical recognizer. |
| `src/parser_context.py` | Physical ID ownership, sibling scopes, transaction journal, boundary state and shared transactional helpers. Detailed isolated productions retain the existing repetition combinators. |
| `src/geometry.py` | Coordinate transforms, candidate baseline bands, bounds, distances, gap expansion and extraction-time measurement of glyph outlines and bitmap rectangles. |
| `src/emitter.py` | Unchanged structural node creation, MathML serialization and atomic JSON output. |
| `tests/test_page_layout.py` | Nine general test groups covering the active grammar, physical extraction and reviewer behaviour. Stage C adds focused maths, metadata and actual JSON endpoint fixtures within the same groups. |

The grammar remains hard-coded, with every named nonterminal represented
by a function in parser.py. Before physical_page(), document() intersects
central whitespace corridors across all landscape sheets. Visible ink, not
spaces, clipping metadata or invisible text, is the evidence. A crossing
visible object vetoes the document-wide interpretation, as does a corridor
narrower than the local column-gutter tolerance. The halves must be portrait.
For a sheet containing a single axis-aligned full-width raster, raster_halves()
measures the ink envelopes of the two halves from the uniquely associated
embedded image; an ambiguous association or transform is conservatively
rejected. The existing raster is not OCRed and no glyphs are reconstructed.
The near-white threshold is in params.json. A scanned spread retains its
one physical image ID on physical_page, with the projected ink bounds of each
occupied half used as its deferred column bounds. The image is not duplicated
across sibling pages. A central crossing still vetoes the entire document.

A confirmed spread yields one or two occupied portrait pages in left-to-right
order. Completely blank sheets yield one empty logical page. Portrait sheets
always yield one logical page. Logical bounds are translated back to physical
coordinates for review. A persistent gutter remains a geometric heuristic;
a two-column landscape document can superficially resemble a spread.

Stage A follows PAGE in grammar order. page() uses margin and footnote
lookahead to bound the input without claiming it, calls header() and
separator() when appropriate, repeats layout_region(), then calls
separator(), footnote_section(), separator() and footer() at the relevant
boundaries. The parser no longer caches a preclassified page tree or a list
of classified regions. Each layout_region() discovers the first contiguous
region of its remaining scoped input; it calls column() for each sibling
and commits all columns together. An empty body still needs the mandatory
empty layout region and column. No diagnostic trace is stored.

The document first counts recurrent marginal signatures, without assigning
any grammatical roles. margin_observation() uses the outer visible line,
inward gap, sparse or widely separated text runs, local typography, isolated
rules and recurrence on different physical sheets. The positional margin
range is deliberately broad enough to include inset running heads and
footers, but position alone does not establish a role. Unknown characters
use their physical font/glyph identifiers for comparison rather than a
shared question-mark string. A recurrent short unknown footer can be
recognised as a footer without inventing a page number. Recurrence requires
positive isolation; ordinary body lines must remain in the column. Header
and footer productions consume the identified runs through the text
production or emit a known page_number terminal. An isolated bar may be a
thin raster image or a vector path. A lower-page local rule and smaller
subsequent text identify a footnote section independently of the other column.
separator() consumes rule IDs but emits no semantic node; PAGE owns those IDs.

Baseline bands and long adjacent runs supply geometry for region_columns().
Full-width runs and crossing graphics interrupt column-gutter evidence.
The caller owns repetition; region recognition consumes only its first
region, not later sibling regions. All recognition tolerances remain in
params.json, including the revised margin and thin-rule tolerances. The
agreed 2% typography, script displacement and table-alignment rules and the
three-times-gap factor remain unchanged.

Stage C preserves column → block* and the earlier PAGE, physical_page
and layout_region productions. column() obtains candidate baseline bands
only from its scope. block_rows() anchors longer bands first and attaches
nearby displaced ink to the nearest original anchor; a script fragment
cannot bridge independent text lines. No original baseline or glyph box
is changed. normal_spacing() uses the observed baseline gaps, including
the existing extended range for bitmap fonts. The column keeps its
original bounding box.

column() repeats block() with a progress check. block() transactionally
tries table(), figure(), heading(), list(), block_separator(), then paragraph() as the default.
There is no preliminary graphic or caption classification in column().
A failed table attempt consumes no objects. Table and figure proposals
operate only on remaining occurrences in the current column.
A table may occupy a full column only on positive evidence; there is
no whole-page fallback.

table_rules() uses visible orthogonal segments and simple rectangular
rules from physical JSON. geometry.ruled_cells() snaps and joins segments
using local font-relative tolerance, enumerates actual joints, and finds
the smallest supported closed rectangles. A complete grid takes precedence
over inferred text lines. An outer frame alone is not a cell grid.
table_text_plan() seeks repeated two-dimensional alignments, derives
column corridors from compatible runs, and distinguishes successive logical
row starts from continuation lines using measured local pitch and style.
Crossing runs are not silently split. Empty positions emit empty cells.
Titles and notes use paragraph recognition. table() opens distinct
table_row() and table_cell() scopes before recursive block recognition.
Unrecognised or ambiguous proposals roll back. Weak alignment-only networks
reject rotated labels, wholly unidentified glyph bands and equation-like
rows; a genuine frame or title is stronger evidence. No per-document rules are used.
Cell rectangles preserve merged geometry; borderless spanning inference is
conservative. A separate rowspan/colspan serialization is not introduced.

heading_rows() requires whole-line typography and isolation, not a mere
2% size difference or a bold inline phrase. Prominent size contrast,
uniform bold style, line lengths and the end of the candidate text band
are considered together. Contiguous same-style title lines are recognised
together. A clear numeric heading prefix is emitted as heading_number.
paragraph_extent() uses actual line spacing, continuation indentation,
item evidence, strong heading transitions and intervening graphics. A
font change alone is not a boundary. A parenthesised reference at the
start of a continuation line does not by itself start another paragraph.
paragraph() calls text_content() inside each bounded line, emitting compact
ordinary text with original occurrence IDs, decorated subtrees, MathML
expressions and line breaks. Heading calls text() only and rejects positive
formula evidence; the revised grammar is heading_number? (text | line_break)+.
Formula cues and ordinary word boundaries select local spans, not whole lines
or columns indiscriminately. Protected operator and recursively displaced
script bands join the local anchor; script, fraction, root, array and delimiter
productions consume their own IDs and serialize Presentation MathML.
Known complete delimiter component stacks can emit a stretchy operator; missing
components are not reconstructed. Not every mathematical form or isolated
ambiguous variable can be positively identified from PDF geometry.
Ordinary text is stored compactly with its glyph IDs and value rather than a
separate JSON object per ordinary character; explicit decorated children
retain their individual IDs.

figure() recognises a leading graphic band in the current sibling scope,
using graphic extent, existing three-times-gap grouping and caption
evidence. For uncaptioned graphics, geometry.region_proposal() filters
expansion at intervening broad prose obstacles, using only current
column candidates. Captioned bands preserve the caption-anchored grouping;
labels are limited horizontally to the graphic envelope plus local relative
spacing. Graphic strokes, raster components and text are not recreated.
A frame containing repeated aligned cell text is not a figure solely
because the frame is large. A caption identifier can have multiple
numeric components separated by dots, dashes or slashes.
An explicit panel marker or repeated prominent isolated letter supports
image partitioning; an unmarked compound illustration is kept as one image.
image() requires owned graphics and retains physical object IDs and scene_crop
in displayed physical-sheet coordinates. image_marker() emits optional text.
figure_text() emits text and coordinates relative to the completed figure,
not to any individual image. Rotated labels are grouped by PDF sequence and
direction. For an uncaptioned graphic band, region_proposal() can include
external runs with matching label typography and alignment, bounded by local
relative gaps and prose obstacles. Uncertain external labels are left in their
original recognition path. figure_caption() repeats the same paragraph()
production until the bounded caption is consumed, without a maximum line
count. Image segmentation remains geometry-based rather than semantic
image-understanding classification.

The ownership validator checks heading, paragraph, figure, table, list, footnote and author child-production order.
Residual graphics remain owned once by column; recognised text, tables
and figures own their original occurrence IDs. No child can consume from
another column or reserved margin; cells own disjoint occurrence IDs.
Lists consume marker plus bounded item blocks; a hanging continuation stays
within its item paragraph. Numbered and lettered lists require positive
continuation or aligned adjacent markers, not just any numbered sentence.
A footnote section owns only marked notes in each rule-bounded column; material
before its first real marker remains in layout. Unmarked notes are not assigned
invented markers. Metadata author fields can carry explicit institution and
email associations when supplied.
The parser context retains original ID ordering within each scope, so line
recognition need not scan the entire page on every terminal operation.
All protected maths operators and tolerances remain in params.json.
No new parser module, configuration file or alternative page parser
was introduced. THIRD_PARTY_LICENSES.txt records the adapted algorithms
and their source notices for PDFFigures 2.0, Camelot, pdfplumber and
Tabula; Nurminen's thesis is the academic reference. The source does not
depend on any of these extraction engines at runtime.

Both run and page-layout use the same write_layout() routine. run invokes
it after successful extraction, catalogue recognition and glyph refresh, before printing
the single document completion line. page-layout selects existing registered
documents without extracting them again. The routine verifies
the physical JSON revision, parses and validates the derived tree, checks
the revision again, then atomically writes the sidecar. The physical input is
never changed. Column and margin bounds are clipped to the displayed page;
physical records retain their original geometry. Validation checks the PAGE
production order, nonempty column sequences, uniqueness of original IDs,
equality of emitted and committed IDs, and separation of assigned and
unassigned IDs. `outside_layout` records marginal/off-page objects without
silently deleting them. This checks ownership integrity, not semantic accuracy.

The reviewer serves the physical scene and matching sidecar together.
The reviewable() predicate excludes only assigned whitespace from the
glyph catalogue and glyph editor; document geometry, physical occurrences
and unknown identities are unaffected. /api/unicode-names uses the same
Python Unicode database as glyph names and supplies all palette names in
one request. The browser uses a fixed direction for each sortable field.
The commands are review and glyph-refresh, with no aliases for the former
command names.

grammar_productions() reads only the ANTLR fenced code blocks in grammar.md;
layout_tree() projects those documented productions onto the configured visible classes
using shallowest rank for shared productions, alphabetising alternatives.
The single combined swatch preserves the same preference schema. /api/rag
serves the matching saved sidecar; the existing page endpoint serves the
current physical sheet subtree. jsonBranch() projects each typed node
directly onto the reviewer tree, with lazy expansion of its children
without an intervening array container. previewContent() displays saved text
and line breaks as flowing text and mathPreview() builds passive native
MathML elements from the existing mathematical subtree using an allowlist.
Raw JSON shows the unchanged selected subtree or entire saved sidecar.
The original bbox is still used by Locate and scene.js; only the selected
rectangle receives the orange dashed non-scaling stroke. lineGroups() splits
the already parsed paragraph/heading at its line_break children for display.
The authenticated line-review POST endpoint validates the selected line
against the current sidecar and calls line_review.save(). It writes no
physical data and has no second recognition algorithm. The correction layer
uses exact source occurrence sets, retaining a base tree only for edited
sheets. New explicit user MathML is checked against supported elements and
basic child arities, then serialized through the existing emitter.
Changed components retain their source-line provenance rather than fabricated
per-character positions. Deletion moves the removed physical IDs into existing
unassigned lists and removes empty mandatory-content wrappers; validate()
checks grammar and disjoint ownership before publication. Undo replays the
remaining active journal from the saved uncorrected sheet. write_layout()
replays corrections in the same database transaction as updating the baseline
for a new parser run. Unmatched edits are recorded as line_review_conflicts
in the sidecar and shown in the reviewer; no fuzzy reassignment is attempted.
Physical extraction, recognition functions, grammar and preferences are
unchanged.
The existing authenticated preference GET/POST endpoint preserves visibility,
All, pastel colours, patterns and opacity in dex.conf. Legacy preference
records are normalized on reading. scene.js defines the eight SVG patterns
once for both the swatches and the page layer. The outside pointer event collapses
the classes drop-down without intercepting the clicked page control.
The same SVG scene continues to render the glyphs and layout backgrounds. The existing reviewer test group
also exercises the readable projection with Node.js, when available:
direct children, paragraph text, native MathML, raw JSON, Locate across a
logical-page boundary and unchanged source data. Node.js is not needed to
run DEX. This test uses a minimal DOM fixture rather than a browser engine.

### 3.2 Persistent SQLite database

The nine application tables have the following responsibilities. The schema and
visual evidence storage have been checked against the recognised-character
review source.

| Table | Columns and purpose |
| --- | --- |
| `reference_faces` | `path`, `face_index`, `family`, `style`, `fingerprint`, `units_per_em`, `samples`: imported font faces |
| `reference_glyphs` | `fingerprint`, `face_index`, `codepoint`, `glyph_name`, `glyph_id`, `outline`: reference glyph mappings and SVG outlines |
| `document_glyphs` | `id`, `scope`, `font`, `gid`, `original`, `char`, `status`, `bold`, `italic`, `preview`, `evidence`, `revision`: persistent document glyph identity and editable labels |
| `glyph_documents` | `id`, `path`, `source`, `size`, `stamp`: registered physical documents and file metadata |
| `glyph_occurrences` | `doc`, `page`, `occurrence`, `glyph`, `visual`, `bbox`: locations and graphical references for each occurrence |
| `glyph_pages` | `doc`, `page`, `offset`, `length`: UTF-8 byte range of an individual physical page |
| `glyph_history` | `id`, `batch`, `glyph`, `at`, `before`, `after`, `undone`: saved decisions and Undo history |
| `line_edits` | `id`, `doc`, `sheet`, `anchor`, `value`, `undone`: document-local line correction journal; JSON null represents deletion |
| `line_bases` | `doc`, `sheet`, `size`, `stamp`, `tree`: uncorrected semantic tree of an edited sheet at the current physical revision; needed for replay and undo |

Reference faces are keyed by fingerprint and face index. Reference glyphs add
glyph ID and codepoint. Document identities are keyed by a hash of scope, glyph
ID and original mapping; occurrences by document, page and occurrence ID.
History uses a numeric ID. Occurrence and history indexes accelerate lookup by
glyph. A glyph can have many occurrences, and a document can contain many glyph
identities. Uses is calculated from occurrences, not stored as an independent
counter. Contextual samples refer to existing physical page data rather than
storing entire page images in SQLite. Old identities may remain without active
occurrences to preserve correction history.

Inspect the live schema without changing it:

```bash
sqlite3 -readonly ../glyphs/glyphs.sqlite3 ".schema"
```

#### 3.2.1 Database location and ownership

The persistent SQLite file is `~/airesearch/glyphs/glyphs.sqlite3` with the
default configuration. It is outside the application source directory.
`glyph-reference` maintains the two reference tables; `run` populates the
document catalogue; `review` maintains editable identities, line corrections and history;
`glyph-refresh` applies decisions to extracted documents. The reviewer does not scan
the collection on startup.

#### 3.2.2 Field-by-field reference

| Table | Field | Meaning |
| --- | --- | --- |
| reference_faces | path | Original reference font file path |
| | face_index | Face index within the font file |
| | family, style | Font family and style names |
| | fingerprint | SHA-256 fingerprint of font file |
| | units_per_em | Font coordinate scale |
| | samples | Number of imported glyph records |
| reference_glyphs | fingerprint, face_index | Reference face identity |
| | codepoint | Unicode integer, or NULL if not established |
| | glyph_name, glyph_id | Internal font name and numeric glyph ID |
| | outline | SVG path commands in font coordinates |
| document_glyphs | id | SHA-256 identity of scope, gid and original mapping |
| | scope | Embedded font fingerprint or conservative document-local scope |
| | font, gid | Original font name and glyph ID |
| | original | Original accepted document Unicode mapping, possibly NULL |
| | char | Current editable Unicode mapping or sequence |
| | status | From document, From geometry, GLM-OCR, Unidentified or Human verified |
| | bold, italic | Independent style flags; NULL means unknown |
| | preview | JSON containing original SVG glyph definition and dependencies, or NULL |
| | evidence | JSON containing candidate, evidence and association fields |
| | revision | Edit revision counter |
| glyph_documents | id | Registration hash of stable content identity and absolute path (legacy rows retain their old IDs until re-extraction) |
| | path | Unique absolute physical.json path |
| | source | Source-relative PDF filename |
| | size, stamp | JSON byte size and modification time in nanoseconds |
| glyph_occurrences | doc | Registered document identity |
| | page | Physical page number |
| | occurrence | Native glyph occurrence ID |
| | glyph | Persistent document glyph identity |
| | visual | Associated scene node ID, possibly NULL |
| | bbox | JSON bounding box in native page coordinates |
| glyph_pages | doc, page | Registered document and physical page number |
| | offset, length | Byte offset and byte length in physical.json |
| glyph_history | id | Integer history record ID |
| | batch | Shared identifier for a saved batch |
| | glyph | Affected glyph identity |
| | at | Modification timestamp |
| | before, after | JSON snapshots of editable character, status and style |
| | undone | Undo marker |

The schema declares no foreign-key constraints; the relationships are maintained
by application code. Explicit indexes are
`glyph_occurrences_identity(glyph,doc,page)` and
`glyph_history_identity(glyph,id)` .

#### 3.2.3 Where visual hints and evidence images are stored

There are three distinct kinds of evidence. **The isolated glyph preview is
stored in SQLite; contextual page samples are reconstructed on demand from
existing extraction files.**

| Evidence | Storage | Representation |
| --- | --- | --- |
| Reference glyph shape | reference_glyphs.outline | SVG path commands |
| Original document glyph shape | document_glyphs.preview | JSON SVG definition, referenced definitions, definition name, linear transform, fill and stroke |
| Identification evidence | document_glyphs.evidence | JSON candidate, evidence and association; not a screenshot |
| Context location | glyph_occurrences and glyph_documents | Document path, page, occurrence ID, visual ID and bounding box |
| Full original page | physical.json, pages[].scene | Hierarchical SVG scene, including embedded image data where applicable |
| Page byte index | glyph_pages | Offsets and lengths only; no copied JSON |
| Displayed context crop | Browser at review time | SVG reconstructed from the page scene, with selected occurrence indicated |

`glyph-catalogue preview()` collects the actual glyph definition and its local
SVG definition dependencies. It stores the first four transform coefficients
(without page translation), the definition name, fill and stroke. It returns no
preview if a suitable graphical definition or transform is unavailable. A later
matched occurrence can supply a previously missing preview. This is not a
separate PNG/JPEG screenshot library; SVG definitions can themselves contain
image data.

#### 3.2.4 Context retrieval and rendering

```text
document_glyphs.id
  -> glyph_occurrences.glyph
    -> glyph_documents.id and path
      -> glyph_pages byte offset and length
        -> physical.json (one page via seek)
          -> scene.js / review.html
```

The registered_page() server function obtains the requested indexed page
and maps its trace IDs to dictionary identities. The browser uses the same
loadPage() and renderPage() functions for document pages and glyph contexts.
Concurrent requests for the same page share one pending request. The
glyph context is composed from the original scene by adjusting its SVG
viewBox and highlighting the selected bounds; the full page is available.
Three samples are selected from distinct documents first, then additional
pages, then individual occurrences. No screenshots are stored.

#### 3.2.5 Persistence, backups and inspection

The database is not a self-contained archive of contextual visual evidence.
Retain both glyphs.sqlite3 and the extracted document directories if the
original context must remain available. Old HTML is never read. Deleting
physical.json prevents contextual review. Individual stored previews, identities
and correction history remain in SQLite. Restoring or regenerating extraction
data may require refreshing catalogue paths and metadata. Do not delete the
database merely to refresh extraction results.

Inspect counts and preview availability without modifying the database:

```bash
sqlite3 -readonly -header -column ../glyphs/glyphs.sqlite3 "
SELECT 'reference_faces' AS table_name, COUNT(*) AS records FROM reference_faces
UNION ALL SELECT 'reference_glyphs', COUNT(*) FROM reference_glyphs
UNION ALL SELECT 'document_glyphs', COUNT(*) FROM document_glyphs
UNION ALL SELECT 'glyph_documents', COUNT(*) FROM glyph_documents
UNION ALL SELECT 'glyph_occurrences', COUNT(*) FROM glyph_occurrences
UNION ALL SELECT 'glyph_history', COUNT(*) FROM glyph_history
UNION ALL SELECT 'glyph_pages', COUNT(*) FROM glyph_pages;"

sqlite3 -readonly -header -column ../glyphs/glyphs.sqlite3 "
SELECT COUNT(*) AS identities, COUNT(preview) AS with_preview,
       COALESCE(SUM(length(CAST(preview AS BLOB))),0) AS preview_bytes
FROM document_glyphs;"
```

Source verification: recognised-character review archive, including the schema
in `src/glyph-catalogue.py` . Earlier isolated database tests are historical.
The live user database was not inspected.

### 3.3 Physical JSON representation

The current `physical.json` is a UTF-8 JSON object with these principal members:

| Field | Meaning |
| --- | --- |
| `format` | Identifies the physical DEX format, `dex-physical` |
| `source` | Source-relative PDF path |
| `metadata` | Metadata read from the PDF |
| `source_metadata` | Metadata supplied through the owning manifest document record |
| `fonts` | Font-resource records keyed by PDF cross-reference ID, with extractable font data |
| `pages` | Ordered array of physical pages |

Each page records its number, width, height, rotation and rotation matrix,
together with the ordered `scene` , `glyphs` , `glyph_uses` (new package),
native paint operations, vector paths, images and font resources.

The SVG is stored as a hierarchical tree of nodes with IDs, tag names,
attributes, text and ordered children. Definitions, glyph outlines, placement
transforms, image data and graphical grouping are retained by this
representation. Binary data is encoded as Base64 where required for
serialization.

This SVG tree is not the scientific document grammar. At this point it describes
what the renderer painted, rather than identifying paragraphs, tables, captions,
equations or their intended semantic connections.

Native records use unrotated MuPDF page coordinates in points, with a top-left
origin. The SVG uses displayed page coordinates. The stored page rotation matrix
connects the two coordinate spaces. The underlying renderer still supplies
glyphs and positions even where a character identity is unknown.

#### 3.3.1 Nominal font size versus actual graphical height

The native `size` and `bbox` fields preserve MuPDF's nominal font size
and trace rectangle, not necessarily the visible ink. Type 3 bitmap fonts may
report 0.1 pt although their actual shapes occupy several points.
During extraction geometry.measure_glyphs measures supported SVG outline paths
and bitmap painted rectangles once, caches their definition bounds, and
applies the associated glyph-use transform. The following fields are saved:

| Field | Meaning |
| --- | --- |
| glyph.ink_bbox | Measured displayed bounds; width and height are differences of the corresponding endpoints |
| glyph.layout_bbox | For bitmap glyphs, union of displayed native trace and visible rectangle, preserving origin/advance evidence |
| glyph.layout_size | Median measured bitmap height for that SVG font on the sheet, used as a typography scale |
| glyph.empty_ink | Matched empty graphical procedure |
| glyph_use.ink_bbox_local | Bounds in glyph-definition coordinates for replacement text placement |

ParserContext reads persisted layout geometry; it never measures SVG.
The reviewer reads stored ink bounds for highlighting and local placement.
Unmeasured or older glyph records retain native trace geometry. For rendering
only, older or unsupported uses may fall back to the browser's local SVG
measurement. Bounds are geometric envelopes, not a pixel-by-pixel mask
analysis; arbitrary transforms can yield conservative envelopes. Unsupported
or ambiguous definitions are not assigned invented measurements.

### 3.4 Glyph association algorithm

#### 3.4.1 What problem does it solve?

A glyph is a graphical form used to represent a character or group of
characters. Its Unicode identity is a separate piece of information. For
example, a PDF may draw a lower-case Greek nu without storing a reliable Unicode
mapping to U+03BD.

A page's visual scene may contain a reusable glyph definition and numerous
references to that definition, each painted with its own affine transformation.
Independently, MuPDF produces a text trace containing glyph IDs, positions and
character-code candidates.

Neither representation alone provides everything required for our future
recognition pipeline:

- The visual definition tells us what a glyph looks like and how it is placed.
- The text trace provides the native font and character-code evidence, as well
  as the origin, bounding box, direction, paint sequence and available span
  properties.
- The font resource table describes the font objects used by the PDF.

Glyph association joins these records where the correspondence is uniquely
supported. It is **not OCR** and does not change the shape that is rendered. It
creates the necessary bridge between the page's visual representation and its
future Unicode representation.

#### 3.4.2 Algorithm implemented in `associate_glyphs()`

The documented function is invoked once by `page_data()` after both the SVG
scene and native text trace are available.

**Step 1 — Collect the font evidence.**  
For each native font resource, the function records the corresponding PDF
cross-reference ID (xref), font kind and whether a ToUnicode entry is present.
It strips the conventional six-capital-letter subset prefix from font names when
comparing them, rather than treating every subset prefix as part of the family
name. Candidate xrefs are retained. A single `font_xref` is assigned only when
the resource correspondence is unique.

A glyph ID has meaning within its font; glyph ID 37 in one font does not prove
that glyph ID 37 in another font represents the same character.

**Step 2 — Preserve the native trace and code candidate.**  
Each trace record retains its original renderer properties and receives a unique
occurrence ID for the document. The existing numeric `code` returned by MuPDF is
retained. A valid Unicode scalar is also represented as a character candidate,
separately from the accepted `unicode` field.

The code returned by `get_texttrace()` is a decoded candidate. It is not
necessarily the original character code from a PDF content stream. The current
code does not reconstruct that original code separately.

**Step 3 — Examine available Unicode evidence.**  
The association function assigns the source label **From document** when its
checks allow the decoded Unicode value to be retained. Replacement characters,
invalid scalars, private-use characters and unsuitable control or unassigned
characters are not accepted as identified characters.

Opaque Type 3 fonts deserve special treatment. Some such fonts return apparently
valid Latin characters even though the underlying font encoding uses arbitrary
names for its graphical shapes. Without a suitable ToUnicode entry, the current
function checks any meaningful Encoding/Differences names using FontTools' Adobe
Glyph List and accepts a decoded value only where the relevant name agrees. If
the evidence is insufficient, it retains the candidate but leaves the identity
**Unidentified**.

This is deliberately conservative. Even a value classified From document is not
independently certified correct: a PDF may contain a wrong Unicode mapping, and
the presence of a ToUnicode entry is not a proof that every individual mapping
was decoded correctly.

**Step 4 — Create a spatial lookup index.**  
For each eligible native glyph, transform its origin into displayed page
coordinates using the PDF's rotation matrix. Index the occurrence by glyph ID
and a small coordinate cell. The current rounding tolerance is 0.001 PDF point,
used to absorb numerical serialization roundoff. It is not a paragraph-gap rule
or a formula-distance heuristic.

Native invisible text and records without a painted glyph ID are retained, but
are not forced into visible graphical matches.

**Step 5 — Traverse the SVG scene recursively.**  
The function walks the scene tree, collecting reusable graphical definitions and
painted glyph-use references. Definitions inside non-painted definition scopes
(such as reusable definitions, clipping paths and masks) are not counted as
separate painted occurrences. Visible references to their contents are
considered where applicable.

A glyph definition can itself contain multiple paths or images. The whole
reference is preserved. The function does not mistake each stroke of an
integral, each part of a Type 3 glyph, or an unrelated arbitrary graphical line
for an independent character.

The applicable SVG matrix transforms from ancestor and local nodes are composed.
Any x/y placement of a glyph use is included in the transform. Unsupported or
unreliable transform information is not replaced with a guessed position.

**Step 6 — Match occurrence candidates.**  
Compare the displayed origin and glyph ID of a visible graphical use with the
native trace lookup. Candidate origins must agree within the rounding tolerance.
The search uses the neighbouring coordinate cells rather than comparing every
glyph with every graphical reference on the page.

Unambiguous matches can establish a page-local correspondence between the
renderer's SVG font reference and a trace font name. Where that correspondence
is consistent, it can narrow coincident matches involving different font names.
The original positional candidates are retained when narrowed.

**Step 7 — Require uniqueness in both directions.**  
A definitive match is stored only if:

1. There is exactly one eligible candidate trace record for that graphical use.
2. The trace occurrence is not also a candidate for another graphical use.
3. The referenced graphical definition is present.

If these conditions are not satisfied, the association is marked ambiguous or
unmatched. Overlapping draws of the same glyph at exactly the same location are
a typical reason why a forced one-to-one link would be unjustified.

**Step 8 — Record the result, without replacing the visual scene.**  
The JSON stage retains the original trace fields and graphical definitions and
adds fields describing the association, candidates and Unicode evidence. The
JSON browser uses those fields for inspection. A change to a Unicode candidate
does not alter the original physical scene; recognised-character review displays
the updated interpretation.

#### 3.4.3 Important fields

Additional fields on native glyph trace records include:

| Field | Meaning |
| --- | --- |
| `font_xref_candidates` | Possible matching PDF font-resource IDs |
| `font_xref` | Unique font-resource ID, or null |
| `unicode_candidate` | MuPDF's decoded candidate represented as a Unicode character, where valid |
| `unicode` | Retained Unicode identity, or null when not established |
| `unicode_source` | From document, From geometry, GLM-OCR, Unidentified or Human verified |
| `unicode_evidence` | Explanation of the evidence or the remaining uncertainty |
| `association` | matched, ambiguous or unmatched |
| `visual_id` | ID of the matched graphical-use scene node, or null |

The page's new `glyph_uses` records retain the scene node and
reference-definition identifiers, SVG font token, recorded glyph ID, displayed
origin, composed transform, original data-text hint, candidate trace IDs,
association status and matched native occurrence ID (`glyph_id_ref`, when
unique).

The two association directions are complementary. A trace record can lead to its
graphical-use record, and that graphical record can lead back to the trace. The
graphical definition itself is already present in the SVG scene; its outline is
not duplicated for every occurrence.

#### 3.4.4 Example: a Greek character without a reliable mapping

Suppose the PDF uses a particular graphical definition for Greek nu in 500
places. The renderer has the graphical shape, and every occurrence has a
placement transform. If the association is unambiguous, the function links the
corresponding native glyph traces to those graphical occurrences, even if their
Unicode identities remain unknown.

When the recognition stage establishes that the relevant glyph identity
is nu (U+03BD), that conclusion can be reused for the other matching occurrences
rather than sending 500 independent copies to OCR. The original-outline view and
contextual evidence still show the original shape; default document review
instead shows current identified Unicode and red question marks for unresolved
painted occurrences.

There is an important distinction here: the current association code establishes
occurrence-level links. The subsequent catalogue stage implements persistent
identities and occurrence grouping; the implemented glyph-refresh command applies
corrections. Local GLM-OCR now receives a raster crop of measured original glyph ink,
enlarged and padded, through Ollama's loopback chat endpoint. A response must
be exactly one valid non-whitespace Unicode character; ambiguous/multi-character
responses remain unresolved. Saved OCR labels and manual edits use the same
identity-based relabel writer. Recognition accuracy is model-dependent;
isolated visually similar glyphs may need review. General reference-shape
matching and foreign-font equivalence remain future developments.

Typing, font style, and script position also remain distinct. A raised nu is not
a different underlying Unicode letter simply because it appears as a
superscript. The future semantic parser must assign the relationship between
that letter and its base expression using geometry and mathematical structure,
not by changing the character's identity.

### 3.5 Historical GitHub development record

The following history deliberately retains earlier filenames and workflow; it is
not current usage.

Five commits were returned by the GitHub repository lookup. The history is shown
below in chronological order, using Türkiye time (UTC+03:00). The commit links
lead to the actual GitHub revisions and their changes.

| Date and time (Türkiye) | Commit | Commit message | Main changed files |
| --- | --- | --- | --- |
| 29 Dec 2026, 07:46:16 | [52acbaf](https://github.com/tekelioglu-a/document-extractor/commit/52acbafa5a2af43a1da7f0e959b637dbfd53ffea) | initial commit | `dex`, `src/cli-check-tools.py`, `requirements.txt`, `.gitignore` |
| 29 Dec 2026, 08:05:52 | [a0b70ce](https://github.com/tekelioglu-a/document-extractor/commit/a0b70ce1d702a53bab1e55b91b21038fc56ca927) | file manifest | `dex`, `src/cli-manifest.py` |
| 29 Dec 2026, 08:47:13 | [db7cea3](https://github.com/tekelioglu-a/document-extractor/commit/db7cea3a7b6f547b375b1393cb643ccc00ba8b94) | JSON extraction from PDF + browser to view the JSON | `dex`, `src/cli-manifest.py`, `src/pdf2json.py`, `src/json_browser.py` |
| 29 Dec 2026, 08:59:40 | [5d5cde1](https://github.com/tekelioglu-a/document-extractor/commit/5d5cde1c8df4b348a012da20c827606ce0614c5f) | page-by-page JSON reviews | `src/pdf2json.py`, `src/json_browser.py` |
| 29 Dec 2026, 09:44:11 | [fde05f6](https://github.com/tekelioglu-a/document-extractor/commit/fde05f6eea976188dab00524f848f64f992df0a4) | loading standard fonts into glyph recognition db | `dex`, `dex.conf`, `src/cli-glyph-reference.py` |

#### 3.5.1 Initial commit — command-line framework and dependency checking

We established a new Python application with a single executable entry point,
`dex` , keeping individual command implementations in the `src` directory.
Initially only `check-tools` was implemented; the other commands were
placeholders which printed the invoked function's name.

The main program uses Python's standard `argparse` module. It prints the
application version before dispatching each valid ordinary command. The `-v` and
`-h` switches display the version and help respectively.

The dependency checker was placed in its own file, `src/cli-check-tools.py` . It
checks the existing Python libraries, external tools, logical CPUs and the local
Ollama model inventory without installing packages or launching an OCR model.

We also retained the Python dependency list in `requirements.txt` and excluded
the local virtual environment and Python bytecode from version control. The
project can therefore be committed without copying thousands of files from the
virtual environment.

#### 3.5.2 File manifest

The next milestone implemented one authoritative manifest module shared by
`dex manifest` and `dex run` .

The purpose is to let DEX process collections produced either by our NSF
connector or from ordinary directories of scientific documents, while keeping
the same metadata and attachment relationships.

If a manifest already exists, the code reads and validates it. If no manifest
exists, the code recursively inventories the source directory and produces
`manifest.json` and `manifest.jsonl` . It does not overwrite existing manifests,
copy source documents, fabricate bibliographic data or run OCR.

An early version checked the schema number rigidly and rejected a manifest with
the error “Expected NSFConnector-compatible schema 11”. During the next commit,
that exact version-number check was removed in favour of validating the required
structure, relationships and counters. New manifests are still generated using
the schema-11 format. This improves compatibility with structurally compatible
manifests, but is not a universal conversion mechanism for every older or
different manifest schema.

#### 3.5.3 Physical PDF-to-JSON extraction and browser

We introduced `pdf2json.py` as the PDF-specific extraction module and
`json_browser.py` as the viewer generator.

Instead of running OCR on almost every page, the code opens each PDF using
PyMuPDF (MuPDF) and extracts the renderer's vector and image representation,
along with native text traces and other physical information. It serializes
these into JSON.

This is a raw physical extraction, not a layout classification or final document
transcription. The corresponding browser reconstructs the visual page from JSON
rather than embedding the original PDF.

Intermediate output-path problems were identified and corrected: the output
directory is now created before writing, and the final `physical.json` is opened
directly for creation or overwriting. The review generator no longer depends on
a temporary physical file being renamed or on finding the final JSON before it
exists. The output location mirrors source-relative paths and gives each paper
its own directory.

#### 3.5.4 Page-by-page JSON review

The initial browser embedded too much information in a single HTML page; a large
document such as IntroCyb was difficult to open. We changed the review design so
that each document gets an index and one HTML file per physical page.

The main JSON is still one document file, but the web browser loads only the
selected physical sheet's data. In the current Document Review, the
unresolved-navigation API builds a lightweight ordered list of logical views
from a matching page-layout sidecar, along with occurrence membership and
live dictionary counts. The client uses the selected view's physical-coordinate
bbox as the SVG viewBox; width and height follow that view and the zoom setting.
Next and Previous, the dropdown, Page Index and return-from-glyph-edit all
select a logical view. Moving between halves reuses the loaded physical sheet.
This preserves original scene coordinates, layout backgrounds and glyph hit
testing, including scans whose bitmap belongs to the physical sheet. No
physical extraction or layout regeneration is needed for the reviewer change.

The extraction writer and the review writer receive the same page record. This
avoids extracting the PDF a second time just to create the review, and ensures
that the review page contains the same physical data as the corresponding page
in `physical.json` .

#### 3.5.5 Configuration and reference fonts

The next commit introduced the JSON configuration file `dex.conf` , the fully
implemented `glyph-reference` command and the `-s` and `-j` options.

The font-reference database is deliberately outside the source-code directory so
that replacing the program does not require rebuilding the font inventory.

The importer supports installed Linux fonts, Windows fonts under WSL, both
collections or a user-selected directory. It handles TrueType, OpenType, font
collections and PostScript Type 1 fonts. Earlier errors from trying to treat
Type 1 fonts as TrueType files were resolved by using the appropriate FontTools
readers.

Font files are fingerprinted with SHA-256, and the face index distinguishes
members of a font collection. Existing fingerprints and face indices are reused;
font data need not be imported again merely because the same file is encountered
on another path.

Import processing is parallel. Font parsing and outline extraction are
distributed among worker processes, with only the parent writing to SQLite.
Harmless warning messages about unusually low font creation or modification
timestamps are filtered specifically; genuine font warnings and errors remain
visible.

#### 3.5.6 Latest development package — glyph association

After the most recent GitHub commit, development continued with the saved
package `dex_v0.1_Glyph_Association_Source.zip` .

**This package has not yet been committed to GitHub as of this report's
lookup.** I compared all nine files in the package against the latest committed
file blobs. Seven are byte-identical. Only these files have changed:

- `src/pdf2json.py` : adds `associate_glyphs()` and calls it during page
  extraction.
- `src/json_browser.py` : displays the associations and associated identity
  information in the physical inspection pane.

The application version remains 0.1. No changes were pushed to the repository
while preparing this report.

### 3.6 Validation and known limitations

The following association figures and earlier tests are historical, not the
unified-build tests.

The glyph-association package was tested on all pages of four available
scientific papers during its development. The table reports physical glyph
occurrence associations, not unique font glyphs or Unicode recognition accuracy.

| Document | Physical pages | Glyph occurrences | Matched | Ambiguous |
| --- | ---: | ---: | ---: | ---: |
| 6424.pdf | 7 | 36,151 | 36,135 | 16 |
| abdi.primer.pdf | 36 | 110,373 | 110,373 | 0 |
| bullier04rivage.pdf | 78 | 216,043 | 216,039 | 4 |
| wallis96model.pdf | 32 | 116,090 | 115,986 | 104 |
| **Total** | **153** | **478,657** | **478,533** | **124** |

The observed occurrence association rate was approximately **99.974%**. No
association was forced for the remaining 124 ambiguous occurrences in that
benchmark.

The previous development run also checked:

- Synthetic pages rotated at 0, 90, 180 and 270 degrees, including overlapping
  and invisible text.
- Preservation of the original SVG scene and original physical fields on
  representative pages from all four papers.
- Equality between the seven physical page records and their embedded HTML
  review data for 6424.pdf.
- Successful single-document extraction and repeat processing with direct
  overwrite.
- Python compilation, JavaScript syntax and source ZIP integrity.

On the four-paper benchmark, the conservative Unicode evidence policy retained a
document-derived identity for 43,969 occurrences and left 434,688 unidentified.
Many of the latter are repeated glyph occurrences in fonts lacking reliable
mappings, not distinct recognition problems. The large number does not mean that
the page shapes or geometry have disappeared, or that OCR must be called
hundreds of thousands of times.

These figures were recorded during the development of the glyph-association
package; this report did not rerun the benchmarks. IntroCyb.pdf was unavailable
in that development run and therefore cannot be included in the results. No
result in the table demonstrates that the scientific equations or reading order
have yet been semantically reconstructed correctly.

#### Glyph review and incremental catalogue tests


This revision was tested on all seven pages of 6424.pdf: 591 identities,
36,151 occurrences, successful reviewer startup and contextual sample API,
manual correction preserved after re-extraction, unchanged occurrence count
and successful undo. Tests used two CPU workers via taskset. Full visual
browser testing was not performed.

Previous revision tests:

Targeted extraction and API tests used the first three pages from each of
6424.pdf and abdi.primer.pdf: 946 unique trace glyph identities, 20,255
occurrences, and 943 linked glyph preview records. These counts describe the
test subset, not the full documents. Tests covered lookup and source context,
single and batch corrections, approval, marking unknown, independent style
edits, ligatures, apostrophes, undo, invalid/stale batch rejection and
persistence after server restart. Output file hashes were unchanged after
edits. JavaScript syntax and state/handler checks passed. Full live browser
visual testing was unavailable in the development environment.


#### Glyph-refresh tests (reported in the subsequent development conversation)

The earlier relabel package was reported tested on 6424.pdf and the first three
pages of abdi.primer.pdf: 430 corrected occurrences and eight updated review
pages. Original scenes and identities were preserved; contextual sample
retrieval, Undo propagation, unchanged repeat invocation and detection of
externally changed JSON were reported successful. Full visual Firefox testing
was not performed. These are previously reported results, not new tests
performed for this manual.

#### Recognised-character review tests (from the delivered TEST_RESULTS.md)

- Extracted 6424.pdf (7 pages) and abdi.primer.pdf (36 pages) in isolated
  output and dictionary directories with four workers. Extraction, reference
  font import, catalogue schema, CLI and relabel code are unchanged.
- HTTP API on both full documents: 6424 has 36,151 registered occurrences,
  96 unresolved occurrences, 31 distinct unresolved identities; Abdi has
  110,373 registered occurrences, 109,555 unresolved occurrences, 1,374
  distinct unresolved identities. These are clean-dictionary baseline
  counts, not results for the user's already corrected dictionary.
- Checked numeric occurrence ordering, identity linkage, live SQLite
  correction of one unresolved identity on each paper, exclusion of every
  occurrence of that identity from unresolved navigation, and Undo.
  Confirmed that the page JSON and its file modification time were unchanged.
- Node DOM-model tests on actual 6424 page 3 (4,003 glyph uses) and Abdi
  page 5 (2,511 glyph uses): replacement of each glyph use by text,
  matched Unicode content, red unknown question marks, preservation of
  non-glyph scene nodes, click callback occurrence identity, Type 3
  size and orientation logic with simulated ink bounds.
- Node navigation tests: first and last page links, previous and next
  unresolved links across pages, zero-unresolved state, toolbar label/order.
- Python compilation and JavaScript syntax checks; CLI version 0.1.

**Limitations**
Chromium/Firefox executable is unavailable here. The DOM-model checks
exercise code and recorded data but are not a visual browser test; actual
font metrics, SVG getBBox results, zoom, clickable areas and appearance
must be confirmed in Firefox. Browser text uses approximate installed
fonts rather than original outlines. Unknown graphical uses without a
unique association display a question mark or consensus character; they
are not invented dictionary identities. Navigation counts registered
occurrences (including non-painted traces); unkeyed visual graphics are
not counted. Trace-only glyphs cannot necessarily reproduce original paint
order. This stage does not perform new glyph recognition or layout parsing.
No user's database was modified. No Git push.

These are recorded build tests, not tests rerun during this manual revision.

### 3.7 Stage A source provenance, verification and outstanding work

This Stage A margin and spread correction starts from the Stage A Fast ZIP,
preserves version 0.1, the approved grammar including physical_page, existing configuration
and catalogue identities. It is a local review build, not a GitHub commit.

The debugger showed the old PAGE production calling footer() and
footnote_section() before layout_region(). It immediately entered block()
from column(), and its page-wide gutter evidence let table/figure or
paragraph recognition interfere with page structure. The previous attached
sidecar left 1,382, 4,555 and 4,056 glyphs unassigned on pages 3, 4 and 5.
The repaired parser reserves boundary candidates without consuming them,
recognizes layout regions in PAGE grammar order, and does not invoke block().

Run the automated regression suite:

```bash
python -m unittest discover -s tests -v
DEX_TEST_PHYSICAL=/path/to/6424/physical.json python -m unittest discover -s tests -v
python -m py_compile dex src/*.py
```

The optional external regression uses the supplied unmodified physical JSON;
the source ZIP does not include research-paper data. All 32 tests passed
with that input available. Without it, the external-data test is skipped.
The existing below-column tests exercise the dormant block recognizer
directly, not active end-to-end block parsing. Generated PDFs exercise
the real extractor, catalogue, CLI entry point and reviewer payload.
The synthetic two-up PDF verifies run and page-layout produce the same
grammar tree. Additional fixtures verify the persistent central gutter,
one-sided sheets, minimum corridor width, stored ink bounds, last-line
footer protection and mocked local OCR, caching, corrections and offline
behaviour.

Fresh extraction and parsing in memory validated 146 physical pages:
36 from the Abdi PostScript-derived PDF, 78 from bullier04rivage.pdf and
32 from wallis96model.pdf. No full-size derived JSON was retained; the
workspace ran out of space on the first full-corpus on-disk attempt.
Three representative one-page PDF extracts also passed the full run and
page-layout commands. On Abdi-derived page 4 the corrected layout bottom
is 611.0 pt, with no unassigned glyphs. Across all 36 Abdi-derived pages
there were 60,586 measured glyph occurrences and 49,767 empty glyph
procedures (before catalogue recognition). The original Abdi PDF and
IntroCyb.pdf were unavailable, so their exact results are not established.
Ollama was not installed/running in the test environment; success and cache
behaviour were tested with a simulated response, not a live GLM-OCR model.
A real offline request produced a warning and did not prevent layout.
No visual browser test was performed in this build.

Fast-mode follow-up: all 33 automated tests passed, including the supplied
6424 physical JSON, both fast aliases, saved labels and OCR crop equivalence.
A four-page Abdi-derived sample took 5.32 s with one extraction worker and
4.91 s with four workers in fast mode. Four distinct worker processes
overlapped. Normal mode on the same sample issued 397 sequential simulated
OCR requests (20 ms delay per request); the original crop path took 37.00 s
in OCR and the revised crop path 36.67 s. These single-run timings are not
a live model benchmark. Both CLI modes and page-layout also ran on one
Abdi-derived page; the unavailable Ollama server produced a warning only
in normal mode. GPU acceleration could not be evaluated in this environment.

Observed layout regions on 6424.pdf (displayed PDF points):

| Page | Column counts in region order | First region bottom | Second region top |
| --- | --- | ---: | ---: |
| 1 | 1 | 509.5 | — |
| 2 | 1, 2 | 153.2 | 161.4 |
| 3 | 1, 2 | 545.7 | 561.3 |
| 4 | 1, 2 | 276.7 | 296.3 |
| 5 | 1, 2 | 410.7 | 430.4 |
| 6 | 2 | — | — |
| 7 | 2 | — | — |

Page 2's right-column separator is at y=578.5; the note section spans
y=586.4–728.4. Page 5 also has a lower-left footnote section. The table
on page 1 and figures including their labels/caption text on pages 3–5
remain within the appropriate deferred outer column. No body glyphs or
graphics are unassigned on the seven pages. Marginal/off-page IDs remain
explicitly outside layout.

The same independent regression was repeated in this follow-up: all 78
portrait pages of bullier04rivage.pdf and all 32 portrait pages of
wallis96model.pdf were processed using the unchanged physical page extractor.
All 110 pages passed the ownership and grammar checks; each returned one
single-column layout region. This is a completion/integrity test, not a
human annotation of every page. Bullier had 54 explicit outside-layout
IDs; Wallis had 9,112 (predominantly off-page drawing objects on page 16).
No unassigned IDs outside the explicitly recorded outside-layout set were
found. Because clipping and rotated labels can be ambiguous, these
excluded objects remain available in the original scene for review.

The outside-click event handler, normal toggle, inside click and reopen
were exercised in a Node.js DOM event harness in the preceding release.
The margin and spread correction used all five newly supplied physical JSON
archives, without extracting PDFs again or invoking OCR. IntroCyb has a
persistent text-page central corridor, but seven scan-only sheets contain
one full-width image each. Pixel measurement established that the central
gap persists on those sheets too. All 156 sheets yield 297 logical pages:
141 two-page spreads and 15 single occupied logical pages. Wallis page 2's
first text line is retained and all 32 page-number footers are recognised
as margin regions, even when the character identities are unresolved.
Bullier's thin raster separator is recognised without requiring a vector
path. The supplied 78-sheet corpus emits 73 running headers and 72 footers;
cover and other atypical sheets are not forced to have both. Abdi's supplied
physical records contain 59,002 unidentified occurrences, 776 GLM-OCR
labels, 818 document-derived labels, and 49,777 geometry-identified empty
glyphs. The 35 running headers after the opening page are identified.
The last visible horizontal baseline was checked individually on all 36
Abdi pages and belongs to a column on every page. All its body objects
remain assigned apart from explicit outside-layout objects. The five physical documents' occurrence IDs are
checked for exact ownership including explicit outside-layout objects.
These are geometry and integrity checks, not a human annotation of every
header, footer or line.

All 37 automated tests passed with the supplied 6424 physical JSON enabled.
The tests include a scan-only spread and a painted-centre veto, thin raster
rule, repeated unknown page number, preservation of first body lines,
displaced margin fragments, transaction rollback and separator nonemission. Normal and fast CLI modes
and the saved glyph correction path remain covered. The corrected recognised
renderer was exercised in a Node.js DOM harness for known Unicode, red
question marks and occurrence selection; JavaScript syntax was checked.
No real browser interaction or live GPU/OCR benchmark was performed.

The logical-page reviewer update changes only the reviewer client and server.
All 38 automated tests passed with the supplied 6424 physical JSON. Local HTTP
API and JavaScript DOM tests used the first two actual IntroCyb text sheets
and its scanned sheet 146, plus independent two-sided, one-sided and portrait
fixtures. Checks included logical labels, per-half SVG viewport, previous/next,
page index, Original PDF mode, zoom, unresolved glyph navigation, and return
from glyph editing. The installed Chromium launcher had no executable browser,
so these are API and DOM checks rather than visual browser acceptance testing.
The parser, physical extractor, grammar, version and preferences are unchanged.


### 3.8 Stage B1/B2 source provenance and validation (historical)

The base is dex_v0.1_Stage_A_Logical_Page_Review_Source.zip
(SHA-256 81ecd5f8bea24ef956e0958b3a44022d728fcd0b4607387d956a9928d1ffb978).
Version 0.1, grammar.md, physical extraction, parser_context.py, emitter.py,
and the established page-level productions are unchanged. No GitHub changes
or commits are made.

The 45-test regression suite with the supplied 6424 physical JSON passed,
including active paragraph grouping, unmarked and marked hanging items,
numbered headings, 2% font threshold, bitmap baseline fragments, deferred
graphic/table evidence, page ownership and the full prior isolated maths,
figure, table and list tests. New reviewer HTTP tests check the old config
format, all nine pattern states, persistence and invalid opacity rejection.
A Node.js DOM harness also verified the ten colours, eight pattern
definitions, swatches, opacity, parent/child paint order, persistence queue,
All and outside-click collapse. Python compilation and JavaScript syntax
checks passed. Chromium has no installed executable in the test environment,
so real-browser visual acceptance remains for the local review.

All five supplied physical JSON archives were also parsed with both the
original Logical Page Review parser and the final Stage B1/B2 parser.
Page geometry and original occurrence IDs were retained; nonessential scene
payloads were omitted from memory for text pages, and the original scene
was retained for scan-only sheets. No physical JSON was rewritten or OCR
performed. The comparison checked physical and logical page sequences,
header/footer/note and column bounds, recursive column and margin ID sets,
outside-layout IDs and the full ownership validator.

| Document | Physical sheets | Logical pages | Headings | Paragraphs | Stage A structure/ownership |
| --- | ---: | ---: | ---: | ---: | --- |
| 6424.pdf | 7 | 7 | 23 | 138 | Identical |
| abdi.primer.pdf | 36 | 36 | 105 | 501 | Identical |
| bullier04rivage.pdf | 78 | 78 | 264 | 729 | Identical |
| wallis96model.pdf | 32 | 32 | 85 | 296 | Identical |
| IntroCyb.pdf | 156 | 297 | 96 | 3266 | Identical |
| Total | 309 | 450 | 573 | 4930 | Pass |

Abdi retains 35 running headers; Bullier retains 73 headers and 72
footers; Wallis retains 32 footers; IntroCyb retains 297 logical pages.
These are structural/integrity regressions, not a verified annotation of
every heading or paragraph. On 6424 pages 4 and 5, the upper graphic
regions remain deferred and paragraphs are emitted in both lower columns;
on page 3, parts of the long figure caption still appear as three provisional
paragraphs in the upper region. Full caption recognition belongs to the
figure stage. Page 1's table remains deferred. No live GPU or OCR model
benchmark was performed.

This is an incremental parser, not a fully classified document. Where
positive evidence is incomplete (particularly bitmap/unknown glyphs,
borderless tables, complex figures, captions and displayed maths), headings,
paragraph boundaries and deferred candidates may need review. The preserved
physical IDs allow subsequent stages to refine them. Table cells, figures
and subfigures, list structure, individual footnotes and maths productions
were not activated in Stage B1/B2. Stage B3 activates figures (see below).
No final standalone HTML, RAG export or complete maths interpretation was delivered.


### 3.9 Stage B3 source provenance and validation

The source base is dex_v0.1_Stage_B1_B2_Source.zip
(SHA-256 bd4fb53ec66c2634de749338ae221cc31b5474728335df68f85f87e3c115e1ea).
Version 0.1, grammar.md, page-level productions, physical extraction,
glyph catalogue and correction rules, reviewer code/preferences,
params.json, parser_context.py and emitter.py remain unchanged.
No GitHub changes or commits are made.

The nine executable test groups cover grammar ownership/transactions,
physical/logical pages, margins/footnotes, region/column geometry,
headings, paragraphs, figures, physical extraction/glyph identity/fast mode,
and reviewer navigation/preferences. The 45 former test methods were
consolidated into these groups: 31 useful scenario checks retained or
updated, 14 redundant, obsolete or inactive-stage checks removed, and
four general scenario sets added. Inactive maths, table-cell and list
recognition is not asserted as working in the active parser.
Figure tests use the real page-layout entry point and include one, five,
twenty and forty caption lines, multiple caption paragraphs, vector and
raster components, label coordinates including right-hand portrait viewports, panel ownership and a following prose
paragraph. All nine groups pass without a skip.

In the supplied 6424 physical JSON, physical page 2's two title lines form
one heading, its bold abstract is a paragraph, and the quoted continuation,
inline emphasis and numbered prose fragments are not headings. On page 3,
the figure's complete caption has 15 extracted text lines in one paragraph;
pages 4 and 5 each have one seven-line caption paragraph and two and five
subfigures respectively. Page 1's framed table is not a figure; its
logo may be recognised as a figure. No per-document production rules are
used.

All five supplied physical JSON archives were parsed with the Stage B1/B2
baseline and Stage B3. The comparison checks physical/logical page order,
region and column bounds, margin and column occurrence-ID sets, outside
layout IDs and full ownership validation. The source physical JSON was
not rewritten; nonessential page-scene payloads were omitted in memory
for text pages, but scan-only page scenes were retained for spread detection.

| Document | Physical sheets | Logical pages | Headings | Paragraphs | Figures | Subfigures | Captions | Page structure and ownership |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 6424.pdf | 7 | 7 | 8 | 121 | 4 | 9 | 3 | Identical |
| abdi.primer.pdf | 36 | 36 | 8 | 480 | 16 | 19 | 0 | Identical |
| bullier04rivage.pdf | 78 | 78 | 26 | 920 | 27 | 29 | 0 | Identical |
| wallis96model.pdf | 32 | 32 | 10 | 278 | 27 | 31 | 0 | Identical |
| IntroCyb.pdf | 156 | 297 | 57 | 2679 | 135 | 135 | 9 | Identical |
| Total | 309 | 450 | 109 | 4478 | 209 | 223 | 12 | Pass |

The recognised caption counts are parser outputs, not a count of all
actual captions in each publication. Abdi retains 35 headers; Bullier
retains 73 headers and 72 footers; Wallis retains 32 footers, and IntroCyb
retains 297 logical pages. The Stage B3 source archive also passes Python
compilation and all nine test groups.

The corpus check establishes structural and physical ownership integrity,
not a human annotation of every heading, caption or panel. Some visually
ambiguous headings (including author lines), unmarked composite diagrams,
caption layouts outside the supported geometric evidence (including captions preceding graphics), drawings made only of small disconnected strokes and unresolved
glyphs still require review. OCR and GPU inference were not benchmarked;
no real-browser visual acceptance test was performed. Table cells, lists,
individual footnotes and detailed maths remain for subsequent stages.


### 3.10 Stage B4/B5 source provenance and validation

Cumulative source: Stage B3, version 0.1 (SHA-256
25a53ec7d2b1328936f66ff0b66ba272f710c94754f2b2d135037045fac0f785).
The physical extraction, parameter registry, grammar, preference defaults,
CLI and parser context are unchanged. The new table and region algorithms
use original physical IDs in the current production. Superseded deferred
table recognition was removed. No external library is required at runtime;
THIRD_PARTY_LICENSES.txt contains the upstream references and notices.

The nine consolidated test groups pass, including independent ruled
merged-header and multiline-cell fixtures, borderless continuation rows,
figure/caption ownership, rejected weak graph/equation candidates, and
unaffected neighbouring scopes. Ruled tables, borderless tables and figures
were tested at 0.5, 1 and 2 times their original scale. Captions of 1, 5,
20 and 40 lines remain supported. Python compilation, reviewer JavaScript
syntax, configuration migration and preference endpoint tests pass.

The five supplied physical.json archives were parsed and validated for
page order, grammar and physical object ownership. The benchmark reader
omitted unused physical payload fields in memory, keeping the input archives
unchanged; it did not re-extract the original PDFs.

| Document | Sheets | Pages | Regions | Columns | Headers | Footers | Tables | Figures | Captions | Paragraphs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 6424 | 7 | 7 | 11 | 17 | 0 | 6 | 1 | 4 | 3 | 133 |
| abdi.primer | 36 | 36 | 36 | 36 | 35 | 0 | 1 | 13 | 0 | 482 |
| bullier04rivage | 78 | 78 | 78 | 78 | 73 | 72 | 0 | 27 | 0 | 920 |
| wallis96model | 32 | 32 | 32 | 32 | 0 | 32 | 0 | 27 | 0 | 279 |
| IntroCyb | 156 | 297 | 297 | 297 | 117 | 217 | 31 | 143 | 9 | 2840 |
| Total | 309 | 450 | 454 | 460 | 225 | 327 | 33 | 214 | 12 | 4654 |

The six two-cell rows on 6424 page 1 are recognised inside the original
frame. Its page 3, 4 and 5 captions have 15, 7 and 7 text lines.
Visual checks rejected a graph-label candidate in Wallis and an
equation-fragment candidate in Bullier. These are general weak-network
rejections, not filename or page-specific production rules.

The corpus counts are recognition outputs, not ground truth. The reduced
figure count in Abdi and increased figure count in IntroCyb require visual
review; no claim is made that every candidate is correct. Borderless
horizontal spans and uncertain row boundaries are conservative; aligned
index/definition entries can resemble tables. The original PDFs for all five
were not available; checks used the supplied physical archives and available
original pages. Live browser visual acceptance and real OCR/GPU inference
were not performed. No GitHub changes or commits were made.

### 3.11 Stage C source provenance and verification

The source baseline is the verified repository main commit
fc108c0e09cc894ce53bdcf7dba6c79e68880e90 (more page layout recognition).
Each of the 21 known tracked source paths was verified against its Git blob;
dex.conf and the then-current grammar.txt were fetched at that exact commit and differ from
the previous ZIP. The nine-group local regression test file was not available
at the GitHub path and was retained from Stage B4/B5. The authoritative
grammar(4).txt matches the committed grammar.txt byte for byte. Its productions
are preserved unchanged in the current grammar.md. No commit or
push was made. Version 0.1, physical extraction and local preference values
are preserved; no runtime dependency was added.

Stage C activates marker-scoped lists and footnotes, full paragraph
text-content dispatch, protected operators, nested and left/right scripts,
fractions, roots, fenced arrays and complete delimiter stacks. The grammar
refers to mathml_element, not the entire W3C MathML standard's grammar.
Ambiguous/unknown glyphs remain available in the text and physical source;
not all mathematical constructions can be reliably inferred. Real OCR,
pix2tex verification and GPU inference were not tested or changed.

Nine test groups pass. Independent fixtures parse nested subscripts, left/right
scripts, summation limits, fractions, roots, arrays and complete delimiter
stacks; check disjoint sibling ownership, author metadata, heading constraints,
and the actual JSON endpoint. Python compilation and rendered JavaScript syntax
checks pass. A Node DOM-behaviour fixture checks toolbar visibility, the single
combined swatch and lazy JSON expansion; a full browser test could not run
because the Chromium executable is absent.

| Document | Sheets | Pages | Regions | Columns | Headers | Footers | Tables | Figures | Headings | Paragraphs | List items | Footnotes | Maths |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 6424 | 7 | 7 | 11 | 17 | 0 | 6 | 1 | 4 | 8 | 145 | 63 | 5 | 54 |
| abdi.primer | 36 | 36 | 36 | 36 | 35 | 0 | 1 | 13 | 8 | 491 | 0 | 0 | 2 |
| bullier04rivage | 78 | 78 | 78 | 78 | 73 | 72 | 0 | 27 | 18 | 876 | 0 | 0 | 176 |
| wallis96model | 32 | 32 | 32 | 32 | 0 | 32 | 0 | 27 | 9 | 263 | 0 | 0 | 2 |
| IntroCyb | 156 | 297 | 297 | 297 | 117 | 217 | 36 | 143 | 50 | 3525 | 533 | 0 | 1138 |
| Total | 309 | 450 | 454 | 460 | 225 | 327 | 38 | 214 | 93 | 5300 | 596 | 5 | 1372 |

IntroCyb has 36 table candidates versus 31 in B4/B5; the five additional candidates require visual review.

The corpus benchmark uses the supplied physical archives, omitting unused
payload fields in memory without altering input files. Counts are parser
outputs, not manually annotated ground truth; visual review is still needed.
The six two-cell rows in 6424 page 1 and the 15-, 7- and 7-line figure
captions on pages 3–5 are checked. Its page 2 has real §, ¶ and ‖ footnote
markers; preceding unmarked material retains paragraph status. Existing
figure and table heuristics can still misclassify or miss candidates. No
document-specific production rules were added.

### 3.12 Stage D: RAG export, links and review refinements

The baseline is the Stage C Parameter Relocation source archive. Version
0.1 and grammar.md are unchanged; there are no new dependencies or GitHub
writes. All 44 numerical parameters and both mathematical registries remain
in src/params.json; no unused numerical key was found, and no overlapping
tolerance was proven redundant. Two unused functions, children_in and
layout_page, and their obsolete parser import were removed.

- pdf2json.py: page_links extracts the supported PDF annotations in displayed
  coordinates. Links are not ParserContext objects and do not change
  physical occurrence ownership. The original destination and anchor
  occurrence membership survive glyph-refresh.
- parser.py: table_positions translates the already recognised cell
  boundaries into integer grid coordinates; recognition and ownership
  are unchanged. The exporter does not infer tables or maths again.
- cli-rag.py: validates the registered physical revision and matching saved
  tree, projects it recursively, reads indexed physical pages for annotations,
  and writes an atomic sidecar. Semantic values/attributes and MathML are
  copied, not reconstructed. layout_sha256 is a canonical digest of the
  reviewed layout snapshot, used by the reviewer to detect stale exports.
- emitter.py: shared elapsed-time formatting, matching-layout reader,
  canonical layout digest, existing atomic JSON writer.
- glyph-catalogue.py: shared source selection for page-layout and rag.
- cli-review.py and review.html: physical annotation view and safe explicit
  navigation, read-only export endpoint, and shared branch punctuation for
  both hierarchies. Line review and preference persistence are unchanged.

The exporter does not automatically run on extraction or edit: use dex rag
after the final corrections. No extraneous image assets are generated; the
image reference retains the original physical scene crop. This is a
model-agnostic interchange format, not a vector database or RAG engine.

Verification: the nine general test groups include real synthetic PDF URI,
mailto, internal and rotated annotations, CLI RAG export without PDF access,
merged horizontal and vertical grid positions, corrected/deleted linked
lines and stale-export rejection, plus JavaScript tree and link-overlay
behaviour. All nine groups pass. The five supplied physical archives were
parsed afresh and projected to RAG; every emitted grammar-node type,
semantic value, MathML, attribute and grid index was checked for preservation.
All 309 physical sheets and 450 logical pages passed ownership validation.
The recognition counts in the Stage C table are unchanged; 86,971 grammar
nodes were exported without ordinary bounding boxes or occurrence IDs.
The supplied older physical archives have no extracted hyperlink annotations;
link extraction is tested with independent PDFs, not those archives. The
local Chromium launcher lacks its actual executable; a real browser test
could not be completed. Live GLM-OCR and downstream LLM retrieval accuracy
were not measured in this build.

### 3.13 Stage D review and mathematical-rule refinement

The Stage D RAG source archive is the baseline. Grammar, version 0.1,
physical extraction, RAG schema, parameters and stored reviewer preferences
remain unchanged. Separator recognition now retains the original scoped
glyph evidence after those glyphs have been consumed. Residual strokes
near that evidence, or inside the bounds of an already emitted formula,
are not standalone dividers. The shared fraction
operand proposal is also used to reject positive fraction rules in outer
margin and footnote candidates; tight drawn overbars and underbars on
mathematical operands can emit mover or munder with their physical path
owned exactly once. Ambiguous nearby strokes that cannot be interpreted
remain physical residual evidence, not invented mathematical characters.
Validation rejects a separator outside a legal block parent or anywhere
inside a mathematical expression. MathML punctuation remains legitimate.

In review.html, per-sibling CSS borders and pseudo-elements draw continuous
vertical and horizontal connectors over the rendered branch height, including
paragraph previews and line editors. Lazy expansion starts with only
the current root open, and Collapse all closes descendants without
rebuilding the tree or losing editor drafts. The layout-class palette
retains its existing hierarchy. The line-edit replay reopens only
matching ancestor branches. The raw and exported JSON views have no
collapsible content.

Verification: all nine general test groups passed, including synthetic
fractions adjacent to page margins, overbars, underbars, genuine dividers
and tree expansion/collapse. All five supplied physical archives passed
ownership validation and RAG projection: 309 physical sheets, 450 logical
pages, 38 tables, 214 figures and 1,372 mathematical expressions. Principal
recognition counts in the Stage C table remain unchanged; 86,939 grammar
nodes were preserved in the RAG projection. This is structural validation,
not visual ground truth. A real browser was unavailable; JavaScript DOM
behaviour and CSS connector rules were tested. Live OCR was not rerun.

### 3.14 Figure grammar simplification and recursive collapse

The Stage D Maths Review Refinement source is the baseline. The amended
grammar(5) has figure : image+ figure_text* figure_caption? and image :
image_marker?. The old wrapper production is removed; each image retains
mandatory owned graphical evidence. Figure text is a sibling of images, not
assigned to the nearest image. The figure bounding box encloses its recognised
text and caption; the actual graphical scene crops remain distinct. The
new image coordinate fields are projected directly by cli-rag.py, with
figure-relative text coordinates and no ordinary bounding-box clutter.
Old figure grammar is rejected at RAG export with a regeneration instruction.

The reviewer derives class hierarchy from grammar.md. The three old palette
keys migrate once in dex.conf, retaining saved choices. The same
closeDescendants helper handles both parent-toggle and Collapse all events;
loaded child elements and unsaved drafts are retained.

Verification: all nine general test groups passed, including external and
shared labels, half/normal/double scaling, sibling scope, relative positions,
obsolete-grammar rejection, recursive collapse and unsaved line drafts.
All five scientific archives passed physical ownership validation and RAG
projection (309 physical sheets, 450 logical pages, 86,726 grammar nodes).
The 214 figures, 1,372 mathematical expressions and page-level recognition
counts are unchanged. There are 227 images and 1,773 figure text elements.
The table count is 37 rather than 38: the former table on Abdi logical
page 18 consisted of two repeated “Modifiable synapses” diagram labels;
both pairs of words are now figure text. Two fewer headings and nine fewer
paragraphs reflect changed figure classification; the absent Abdi and
Wallis headings are “Modifiable” and “Location”. Corpus checks are structural,
not complete visual ground truth. The real browser executable was unavailable;
JavaScript DOM and syntax checks passed. Live OCR was not rerun.

[link-1]: #1-purpose-operating-principles-and-intended-use
[link-2]: #2-user-interface-and-operating-examples
[link-3]: #3-source-code-data-structures-and-development-history
