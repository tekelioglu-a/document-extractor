# DEX — Document Extractor

**Purpose, operating manual and source-code reference**  
Project: Local LLM — scientific document extraction  
Repository: [tekelioglu-a/document-extractor](https://github.com/tekelioglu-a/document-extractor)  
Date: 1 January 2027

This manual describes DEX. Sections 2 and 3.1–3.2 specify current operation.
Earlier milestone descriptions in Section 3 are historical.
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

Version 0.3.9 preserves the existing reviewer interface and its configurable
three-state Bold/Italic selectors. In Glyph Review, the source example itself
and its navigation appear above the selectable examples and all-occurrences
list. The Special Symbols palette includes en dash (–), em dash (—), bullet
(•), and Latin Et (🙲). The structure palette still displays the familiar
`separator` class even though the corresponding page grammar production is
now named `horizontal_separator`.

### 2.1 Preparation and configuration

From the application directory (whatever its name), run:

```bash
./dex check-tools
```

No virtual environment activation is needed. On Ubuntu, the launcher uses
system Python for dependency checks and the checkout's `.math_venv/bin/python`
for all six other commands. Layout inference uses its own interpreter.
The checkout can be renamed without reinstalling packages: DEX invokes Python
and pip directly, not activation scripts or installed console scripts, whose
absolute paths may become stale. Relative configuration paths remain relative
to the checkout; absolute user data paths are not rewritten. Normal recognition
uses the local Ollama service for fallback GLM-OCR; fast mode skips OCR.
The pinned requirements are not a minimal dependency specification.

The `./dex check-tools` installer creates a separate `.layout_venv`
and installs the pinned PaddleOCR 3.8.0 and PaddlePaddle 3.3.1 packages with
`python -m pip install`. It downloads the published PP-DocLayoutV4 model
at a pinned revision and verifies all three file SHA-256 digests. It needs
Internet access and sufficient disk space (the benchmark environment occupied
approximately 2.2 GiB before model weights). No model training is performed.
Weights are stored in `.models/V4`. On rerun, checksum-verified files in
the old `models/V4` directory are moved into the hidden directory without
downloading them. An existing `.layout-venv` is reused via its interpreter. Packages already
at the pinned versions need not be reinstalled. The detector can read an
existing complete legacy model directory before migration. The default
paths and the original maths environment begin with a dot so ordinary
`rm -rf *` with default shell globbing leaves them intact; explicit deletion
of hidden files or the parent directory still removes them.
Do not copy upstream code or weights into DEX. Keep the existing environment
for glyph extraction and optional OCR. CPU inference is the default.
For an existing installation set `DEX_LAYOUT_PYTHON` to its Python
executable and `DEX_LAYOUT_MODEL_DIR` to the model directory. GPU operation
requires a compatible Paddle installation and an explicit
`DEX_LAYOUT_DEVICE=gpu:0`; GPU execution is not validated in this release.

Keep your installed dex.conf, with these three required keys:

```json
{
    "glyph_directory": "../glyphs",
    "default_input": "/mnt/c/QtProjects/NSFTest/samples",
    "default_output": "/mnt/c/QtProjects/NSFTest/output"
}
```

The checker prints one table with five categories: required operating-system
tools, optional OS tools (ccache only), .math_venv, .layout_venv and
Ollama with its model ID. A star marks unavailable or incompatible rows.
Each pinned V4 component is verified by SHA-256. If there are repairable
missing items, one confirmation offers the required and optional repairs.
On Ubuntu this uses apt for OS components, the relevant virtual environment
for pip packages, the shared toolchain specification for V4 and Ollama
pull for glm-ocr. The old optional CuPy and pix2tex probes are reported as
legacy; current DEX does not invoke or automatically install them. It does
not install packages automatically on a negative answer or on a read-only
inventory. A running Ollama service is required for a successful model pull.

The former WSL key is obsolete and ignored for compatibility. The font
importer detects native Linux, WSL (including WSL2) and native Windows.
Configuration paths are relative to dex.conf;
command-line paths are relative to the working directory. The optional
reviewer object retains colours, patterns, fixed 35-percent opacity and enabled state in
`document_structure`, and the left pane width in `document_pane_width`
(25–75 percent). Older layout_classes preferences and the layout_region key
are migrated automatically; retain your original configuration.

### 2.2 Commands and options

| Command | Purpose |
| --- | --- |
| check-tools | Inventory all supported toolchain environments, versions and model files; optionally repair missing dependencies after one confirmation. |
| glyph-reference | Import reference fonts. |
| run | Reuse or generate a manifest, extract physical data, recognise glyphs, parse documents. |
| page-layout | Reparse existing physical JSON and apply saved corrections, without OCR. |
| review | Open the localhost glyph/document reviewer. |
| refresh | Apply corrections and regenerate affected layout and previously exported RAG packages. |
| rag | Export current semantic content and PNG images without reparsing. |

| Option | Purpose |
| --- | --- |
| -h, -v | Help and version. |
| -i SOURCE | File or directory for run; optional source filter for page-layout/rag. |
| -o OUTPUT | Override the configured output. |
| -d DOCUMENT | Select exactly one document; review only. |
| -s FONT_SOURCE | Reference-font source: linux, windows, all, or a directory. Default: detected OS. |
| -j WORKERS | Positive worker count for run/glyph-reference, default available logical CPUs. |
| -f, --fast | Run only: equivalent to `-x to`. |
| -x METHODS | Run only: disable dictionary (`d`), Tesseract (`t`), GLM-OCR (`o`), or any combination. |

By default all three methods are enabled. Native PDF recognition and manual corrections remain enabled. `-x d` prevents persistent dictionary access and updates; excluded automatic labels are not reused. Options can be combined, e.g. `-x dto`, or repeated.

Each successful `run` writes `recognition_stats.json` beside `physical.json`.
It records distinct document-local glyph identities and glyph occurrences
before recognition, after automatic recognition, and with saved corrections
applied. The initial counts include reusable automatic labels from previous
runs; the difference from the automatic counts measures newly assigned
labels. Per-method enabled status, attempted identities, newly accepted
identities and elapsed seconds are recorded. OCR call counts distinguish
Tesseract's combined contextual and isolated calls from GLM-OCR requests. Dictionary
attempts count distinct glyph identities actually examined. The timings
separate physical extraction, recognition/publication, and parsing. These
counts describe assignments, not independently verified accuracy. Since v0.3.6,
reason counters distinguish missing visual association, unusable ink, unavailable
services, and rejected or uncorroborated candidates; OCR
cache hits are recorded separately. Use `DEX_GLYPH_DIAGNOSTICS=1 ./dex run` to
include per-occurrence raw candidate text, confidence, contextual evidence,
accepted source in the statistics file. The file is
a snapshot of the last successful run; later manual corrections or refresh
do not update it. Geometric whitespace remains internal bookkeeping rather
than an available reviewer filter.

The standalone manifest and unimplemented glyph-audit commands have been
removed; internal manifest handling remains. The unused language option
has been removed. The optional dex.conf key `ocr_languages` selects Tesseract languages (default `eng`, for example `eng+tur`).

### 2.3 Typical operations

```bash
./dex run -i /path/to/source -o /path/to/output
./dex run -f -i /path/to/source -o /path/to/output
./dex page-layout -o /path/to/output
./dex review -o /path/to/output
./dex review -o /mnt/c/QtProjects/NSFTest/output -d bullier04rivage.pdf
./dex review -o /path/to/output -d 'A paper with spaces.pdf'
./dex refresh -o /path/to/output
./dex rag -o /path/to/output
```

Use a relative source path to disambiguate duplicate names. A missing or
ambiguous selection is an error. Single or double shell quotes work for
filenames containing spaces. With -d, only the selected document is indexed
and available in both review modes. Without -d, all available document paths
are listed without indexing; select a document to index it.

To choose OCR languages, add `"ocr_languages": "eng+tur"` to dex.conf,
preserving the existing fields and valid JSON commas. check-tools verifies
the requested Tesseract trained data. The default is English.

Run ./dex glyph-reference without -s to import installed Linux fonts on
native Linux, Linux plus accessible Windows fonts under WSL, or Windows
fonts on native Windows. Use -s to override the source; all follows the
same OS-aware rule. An unavailable Windows mount in automatic mode produces
a warning rather than preventing Linux font import.

The output directory must be outside the input directory. An existing
manifest.json or manifest.jsonl is validated and reused, never overwritten.
If both exist, they must agree. Otherwise both are generated using exclusive
creation. Nonempty NSF connector metadata takes precedence over PDF metadata;
only empty or missing fields are filled. Equivalent field names are compared
together. Separate Notes fields (Institutions, Rating, etc.) remain available
without inventing associations with individual authors. Zero is not empty.

Normal run uses page-level worker processes and the local Ollama server at
127.0.0.1:11434. Known glyphs require no approval; unknown visible identities
may be recognised with GLM-OCR. Automatic recognition is local to the document,
and explicit corrections take precedence. If Ollama cannot be reached,
uncertainty is retained. Fast mode prints “DEX: Fast mode enabled. OCR will
be skipped.” and calls no OCR service. Completion times are rounded up and
shown as minutes and seconds.

For the transition from v0.3.2, re-run extraction with the original PDFs:
`./dex run -f -j 2 -i /path/to/input -o /path/to/output`.
The model runs in fast mode too; fast mode skips only optional glyph OCR.
V4 proposals are stored in each physical page as `layout_proposals`, with
label, confidence and displayed PDF-point bbox. Subsequent `page-layout`
and `refresh` reuse those regions; neither invokes neural inference.
Old physical files without these proposals must be re-extracted to obtain
the new behaviour; page-layout or a refresh requiring reparse rejects them. A failed model
installation or inference is a document error, not a silent downgrade.
Run `rag` to regenerate a previously exported package. Corrections are
applied before parsing as before.

### 2.4 Output and retention

```text
output/
├── 6424_20270102_0015/
│   ├── physical.json
│   ├── page-layout.json
│   ├── corrections.json
│   └── 6424.rag/
│       ├── 6424.json
│       └── 6424.images/
│           ├── figure_001.png
│           └── figure_002.png
└── bullier04rivage_20270102_0015/
    ├── physical.json
    ├── page-layout.json
    ├── corrections.json
    └── bullier04rivage.rag/
        ├── bullier04rivage.json
        └── bullier04rivage.images/
            └── figure_001.png
```

Corrections.json is created when needed. Preserve it alongside its matching
physical.json: glyph and line changes, revision/undo history, and edited
sheet bases are recorded there. Automatic recognition belongs to physical.json.
Page-layout.json is derived. The RAG directory is independently portable;
copy it with all its contents. Image references are relative to its JSON.
Each figure has exactly one colour PNG rendered from the preserved physical
SVG scene. All graphical components, panel markers, axes and associated text
are included in that image; the caption remains separate, searchable text and
MathML in JSON. The image node refers to figure_NNN.png. No separate panel
PNGs are generated. Figure labels are no longer separately searchable in text
RAG. Links are retained when present in physical data. Older physical JSON
without hyperlinks must be re-extracted to recover them.

RAG export is a separate command. It stages the package before replacing the
old one, and removes legacy rag.json only after successful export. Refresh
uses digests to update previously exported packages when layout changes and
retry failed dependent exports. It does not create packages that were never
exported. Human edits and refresh do not alter physical data or the source
PDF. Do not run multiple writers/reviewers concurrently on the same output.

After upgrading to v0.3, use `./dex page-layout -i 6424.pdf` (and
`-o OUTPUT` if required) to regenerate an existing document's structure.
No PDF extraction or OCR is needed. Existing glyph corrections remain
document-local and are applied before parsing. Regenerate an already
exported RAG package with `./dex rag -i 6424.pdf` after reviewing the new
structure. Previous multi-image figure layouts must be regenerated before
RAG export. The RAG envelope remains format version 0.2; figure children
now follow the simplified grammar.

### 2.5 Reviewer

Open ./dex review and visit http://127.0.0.1:8765/. Stop with Ctrl+C.
Both modes share the selected document. When several documents are available,
select one from the drop-down. The server lists paths immediately and displays
“Please wait. Indexing the selected document…” during the initial indexing.
Completed indexes are reused in both modes for the duration of the session;
unselected documents are not indexed. Glyph Review hides blanks,
provides status filtering, representative ink and contextual samples.
Uses sorts descending and other supported columns ascending, including
Name and Font. The yellow question-mark help describes recognition status.
The glyph catalogue search, search mode, status filter and help, glyph count,
Undo batch and actionable messages are in the full-width sticky toolbar. The right pane shows source usage examples above
the Unicode palettes. It remains sticky below the header while the catalogue
scrolls; examples occupy two-thirds of the available pane height and the
palettes one-third, with independent scrolling. Palette headings are bold
red and delimiter component groups are separated by extra space. Hover over palette
symbols for Unicode name and code point; click to copy and paste into a
catalogue field. The yellow clipboard confirmation reads Copied. Manually Verified is the
display name for the existing stored Human verified status.

Corrections and undo affect the selected document only even when another
document has the identical embedded font and glyph ID. Glyph changes are
immediate in review; reclassification requires refresh or page-layout.

Document Review displays one logical page at a time, numbering two-up
sheets 1-a, 1-b, etc. Page Index, Previous/Next Page, Previous/Next Glyph
and the unresolved glyph count remain in the sticky top toolbar (Document
Review only). The DEX title precedes the document selector. Original PDF
follows Document Review. Each of the two navigation groups retains its bold
vertical separator when the toolbar wraps. The page-index list opens below
the toolbar. Zoom runs vertically beside the full-height document viewport,
from 31.25% to 301.25% (slider positions 25–241); Glyph boxes and Hyperlinks overlay toggles are retired.
The separate hyperlink list and Locate controls remain. The orange dashed Locate rectangle shows
the selected object. Drag the pane divider horizontally (or use its left
and right arrow keys); its width is saved on release.

The right pane provides editable content and **Document Structure**. The
selector follows the grammar hierarchy, with All and a combined colour
and pattern preview for each class. The expanded picker has two aligned rows of eight colour cells, above
eight pattern cells separated by a horizontal line.
Upper row: White #FFFFFF, Amber #FFE29A, Sand #E8D5B5, Rose #EAB8C5,
Turquoise #A6DFD9, Green #BCE0B0, Cobalt #A8BFF0, Lilac #D4BCE8.
Lower row: Grey #E8E8E8, Dark amber #E8B54D, Dark sand #CBB38D,
Dark rose #D397A7, Dark turquoise #7FC4BD, Dark green #96C68A,
Dark cobalt #4E76CC, Dark lilac #B69BCF.
Patterns: No pattern, Dots, Circles, Herringbone, Pinstripe, Diagonal,
Broken diagonal, Crosses. Hover over any cell for its translated name.
Colour opacity is fixed at 35%; there is no opacity slider. The overlay
does not accumulate colour between parents and children. Pattern ink
remains fully opaque. Click outside to close. Existing valid custom
colours, patterns and enabled states are preserved; legacy #E0E0E0 is
mapped to #E8E8E8, legacy opacity values are normalized to 35%, and
obsolete Broken pinstripe preferences are migrated to No pattern. No re-extraction, OCR or re-parsing is necessary
for the reviewer-only changes.
Only the page expands initially; collapsed parents reopen with collapsed
children. Collapse all reduces clutter. Figure captions are displayed
first, followed by a single locatable Image. Panel markers and labels remain
visible in the original scene, not separate tree entries. Obsolete figure-text
and image-marker preference keys are removed; other settings are retained.
Line Edit supports
prose and explicit Presentation MathML; Delete and Undo operate on exact
physical source IDs. An incompatible anchor becomes a retained conflict
rather than editing a different line. Raw JSON and exported RAG are available.

## 3. Source code, data structures and development history

### 3.1 Current source tree

| File | Responsibility |
| --- | --- |
| dex, dex.conf | CLI, version, configuration and preferences. |
| grammar.md | Human documentation of hard-coded grammar. |
| src/params.json | Central relative geometry, operator and bracket definitions. |
| src/cli_check_tools.py | Categorised environment checks, one-confirmation repair. |
| src/toolchain.py | Shared package/model versions, checksums and setup instructions. |
| src/layout_entities.py | Pre-profile same-entity proposal reconciliation and native graphic membership. |
| src/glyph_recognition.py | Indexed exact reference-outline and targeted Tesseract recognition. |
| src/cli_manifest.py | Internal manifest reuse, validation and inventory. |
| src/cli_glyph_reference.py | OS-aware reference-font inventory. |
| src/layout_detector.py | Install pinned V4 and isolated layout inference; persist displayed-page boxes. |
| src/pdf2json.py | Physical extraction, glyph association, page offsets and scene. |
| src/glyph_catalogue.py | Reference schema, transient index, local OCR and corrections. |
| src/physical_profiles.py | Non-owning line and provisional paragraph measurements; validates saved evidence before reuse. |
| src/physical_urls.py | Lexical URI recognition over physical lines and existing PDF link annotations. |
| src/table_profiles.py | Non-owning table geometry, rule centrelines, aligned column networks, cell plans and unresolved detector hints. |
| src/physical_context.py | Non-owning, scoped physical object lookup. |
| src/physical_brackets.py | Physical delimiter assembly and paired-fence geometry; no grammar or MathML emission. |
| src/parser_context.py | Scoped ownership and reversible transactions, extending the physical context. |
| src/parser_helpers.py, src/parser_layout.py | Shared document recognition evidence and layout support. |
| src/parser_maths.py, src/parser_mathml.py | Mathematical evidence and Presentation MathML productions respectively. |
| src/page_layout.py | Layout validation and publication. |
| src/parser.py | Recursive descent, page/region/column and semantic grammar. |
| src/parser_bracket.py | Grammar-side delimiter ownership, paired recognition and MathML emission. |
| src/geometry.py | Shared relative geometry and measured visible glyph bounds. |
| src/emitter.py | Nodes, MathML, atomic JSON, layout reader and digest. |
| src/line_review.py | Line anchors, edit/delete, Undo and replay. |
| src/cli_refresh.py | Publish automatic recognition during run; refresh semantic outputs. |
| src/cli_rag.py | Semantic projection, portable PNG packages and links. |
| src/cli_review.py, src/review.html, src/scene.js | Lazy document indexing, sticky reviewer navigation and original scene renderer. |
| tests/test_page_layout.py | Nine general test groups and independent PDFs. |
| tests/test_layout_detector.py | Seven deterministic detector-to-grammar and dense vector integration tests. |
| tests/replay_corpus.py | Replay archived compact physical.json and validate semantic ownership without running OCR or the detector. |
| tests/test_table_profiles.py | Physical cell plans, geometry stability, ownership and unverified RAG evidence. |
| THIRD_PARTY_LICENSES.txt | Existing applicable licences. |

Line and provisional paragraph profiling now has its own module,
`src/physical_profiles.py`, invoked by extraction and automatic-recognition
publication. It records the same evidence in physical.json. The parser reads
that evidence where the profile signature and glyph membership agree; when
they do not, it recomputes the necessary local measurements. The profile modules use non-owning physical object scopes and shared recognition
evidence helpers; they do not import the document grammar, transactional parser
context or MathML emitter. Final ownership and paragraph classification remain
with the parser.

Table profiling now precedes line and paragraph profiling. It reconciles
V4 table proposals with native rules and text alignment, preserves the
Camelot-derived geometry fallback, and searches for independent native
notation/definition alignment. Thin filled rules contribute their centreline,
not both rectangle edges. Candidate rows and columns are measured before
grammar; the parser still decides whether the entire candidate can be owned.
A candidate may lose to the grammar and then remains a diagnostic, not a
semantic table. No new third-party package is required.

Parser parameters are read once per command. The former layout_region
production is region, with identical meaning and parent relationships.
Old layout trees are translated for review. The parser follows grammar.md
through direct recursive descent. Header, footer and footnote candidates
are reserved before entering the region scope. A region has columns,
columns have blocks, and paragraph is the default textual block. Failed
candidates must consume nothing; table cells and all other siblings have
disjoint scopes. Figure/table proposals and captions continue to use
relative geometry, font and gap evidence. Figure recognition emits one terminal
image owning the graphical band and associated glyphs inside its scope; a
caption is recognised separately by the shared paragraph production. The
graphical vertical band and caption boundary determine ownership; horizontal
separation alone does not detach a label in that band. The image crop spans
the immutable enclosing column (or narrower nested parent scope), not the
remaining unconsumed objects or an adjoining column. There is
no panel partitioning, image-marker, figure-text or coordinates production.
RAG export renders the image crop, not the figure bounding box including its
caption. A shared column structure may
split into consecutive regions when a sustained change of font size
coincides with whitespace in every column; short script bands do not
count as body text in this test. List items use their body-region spacing,
hanging indentation and positive formula evidence to retain continuations.

There is no new document grammar for brackets: physical_brackets.py recognises
physical delimiter assemblies and fence bounds; parser_bracket.py owns the
grammatical trial and MathML emission. The matching endpieces, a required
middle piece for curly brackets and any shared extenders use aligned
vertical stems and relative gap/overlap tolerances. Broken or ambiguous
assemblies do not consume anything. Brackets cannot cross mathematical
parent boundaries.

Each protected operator has one printable canonical symbol, a Unicode
array including the canonical and alternative code points/sequences,
a semantic ID, status and the existing MathML/ownership information.
The derived Unicode index is the only recognition lookup, with longest
matches first and word boundaries for textual operators. Canonical
Presentation MathML preserves physical source IDs. As explicitly agreed,
Σ and listed styled variants become ∑ in recognised maths, and Π becomes
∏; genuine variables with the same glyph cannot be distinguished under
this policy. The registry is maintained in params.json alone. Headings
do not contain maths; separators are not mathematical elements.

Protected operator recognition is performed on baseline bands, not on a
flattened x-sorted glyph stream. `operator_plans()` recognises the canonical
base and reserves whole upper/lower or adjacent limit expressions.
Candidates are compared with nearby ordinary baselines so that another
line's scripts are not stolen. Adjoining scripts within the relative size
allowance remain in the limit's own recursive scope. `formula_atoms()` orders a protected
operator by its base and shares its proposal with row formation and
mathematical dispatch; it also groups fractions by their bar. The
decorated-expression productions recursively parse each complete operand
with `maths_subtree()`, which calls `mrow()` in a restricted scope.
For example, the lower limit j=1 is one mrow operand of munderover, not
three independently assigned glyphs. The upper n with nested s and k is
a recursive msub expression. All geometry is relative to local sizes;
the operator registry remains the sole source of protected identities.

A centred limit cannot be vetoed by a horizontally disjoint ordinary
glyph. Initial script-anchor selection, as well as recursive extension,
stops at an intervening baseline sibling. Accent proposals use displayed
ink geometry (not just the PDF nominal baseline); accents combine with the
base before side scripts are emitted. `physical_brackets.py` shares the
extensible delimiter proposal with balanced pair recognition. A complete
fenced `mrow` is an eligible base of a decorated expression. Both sides'
scripts are scoped outside the pair, its contents are parsed recursively,
and shared decoration emission accepts a complete MathML base node. A pair
requires a relative vertical overlap of at least 75% of the larger delimiter
span, controlled by delimiter_pair_min_vertical_overlap_ratio in params.json.
No absolute distance threshold or document-specific rule is introduced.

In v0.3.2, the single `block_rows()` proposal replaces the separate
`anchor_rows()` grouping implementation. `formula_atoms()` considers complete
fraction scopes before proposing protected sibling operators. Numerator and
denominator are independently parsed by the existing recursive `mfrac()`
and `maths_subtree()` productions. Nested fraction rules are considered in
strictly smaller child scopes; cropped fragments of continuous prose are not
accepted as fraction operands. A side-effect-free proposal does not consume
any physical IDs. Actual consumption remains transactional.

`maths_rules()` admits visible vector paths and one-pixel monochrome image
masks, without changing their physical IDs or kinds. Local geometry determines
their mathematical roles. Footnote selection retains confirmed internal
mathematical rules, while the footnote separator remains a page-boundary
clue. `maths_baseline()` uses the visible mathematical axis for a top-origin
protected symbol or visibly extended bracket (relative fallback offset of one
quarter of a nominal font size); the original glyph origin is unchanged.
Measured bitmap-font layout geometry and ordinary textual operator prefixes
are not re-anchored. Bracket pairing uses the visible vertical span.

The script-size allowance in `params.json` is 5% above the parent's nominal
size, with the existing minimum baseline displacement of 2% of that size.
A lower baseline is a subscript candidate; an upper baseline is a
superscript candidate. Relative horizontal proximity, competing sibling
boundaries and recursive ownership still apply. No paper-specific values
or absolute PDF-point tolerances are used.



### 3.2 Persistence and migration

The active glyphs.sqlite3 contains only reference_faces and
reference_glyphs. No document-specific labels, OCR predictions, samples,
occurrences, histories or page offsets remain in the active database.
The index uses SQLite in memory, rebuilt from physical JSON for a command
and released on exit. Review starts with an empty transient index and adds
only documents selected in the browser. A path selector is resolved against
the allowed output paths; the existing stable document and glyph identities
remain unchanged. Contextual samples use the original physical scene.
The existing physical-header scan now computes scene hashes alongside byte
offsets, avoiding a redundant page-decoding pass during initial indexing.
The writer's byte offsets allow individual-page reads during indexing and
parser passes; automatic recognition is also published using page-sized
data instead of an entire document in memory.

Old mixed databases are migrated once. DEX keeps a separate
glyphs.v0.1-backup.sqlite3 recovery archive, moves attributable line journals
and base trees to the matching corrections sidecar, and removes obsolete
document tables from the active database. Unattributable global corrections
and missing/moved documents may need manual recovery from the archive.
Keep that archive privately until satisfied with migration. It is not
used for recognition and is never overwritten. An existing backup or
conflicting journal requires manual resolution.

The correction sidecar is the sole owner of user glyph and line edits;
effective corrections are applied to temporary parser inputs. Layout
stores separate effective glyph and line correction digests, while RAG stores the layout digest.
Refresh uses these to determine which downstream outputs need updating.
Line replay preserves exact anchors and reports conflicts. Human edits
never change the physical scene or affect other documents. Automatic OCR
results are staged and published into physical JSON; existing recognised
identities are reused on subsequent processing of an unchanged source.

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
native paint operations, vector paths, images and font resources. Each new
page also includes `line_profiles` (provisional horizontal line candidates,
with ordered native glyph IDs) and `paragraph_profiles` (provisional
column descriptions containing column_bbox, glyph_count, other_ids,
line_ids and paragraphs). A profile_signature binds the saved evidence
to the measurement parameters. These measurements
use the existing paragraph extent look-ahead without claiming occurrences.
They are not grammatical paragraphs. Each page also records
`table_profiles`, a list of provisional table candidates:

- `id`, `bbox`, `method`, `evidence` and `diagnostics`: stable occurrence
  reference, physical body bounds, recognition mechanism, detector evidence
  and any unresolved condition.
- `glyph_ids`, `rule_ids`, `horizontal_rule_ids`, `vertical_rule_ids` and
  `column_anchors`: proposed native membership and measured geometry.
- `rows`: candidate cell bounds, native glyph IDs and one-based row/column
  positions with rowspan and colspan. Empty cells are explicit. Cells must
  form disjoint logical positions and must not reuse native glyphs.
- `caption_candidates`: adjacent detector proposals. A caption is not part
  of the physical table body; the parser may recognise an associated
  table_title above the body or a shared caption below it.
- Unresolved V4 table proposals contain no certified cell grid. The parser
  may still recognise these through its existing grammar. In RAG, rejected
  proposals appear only as `unverified_table_candidates` metadata on the
  physical page, never as fabricated semantic cells. Accepted tables carry
  `table_profile_id` for traceability. Old physical files can still be
  parsed; run `dex run -f` to persist new table evidence.

Each paragraph record contains:

- dominant_font_name (subset prefix removed), dominant_font_size (most frequent
  size cluster, using the existing 2% tolerance), line_spacing (median
  within-paragraph baseline distance), paragraph_spacing (median measured
  nonnegative gap between adjacent candidates with similar font and size),
  gap (signed bounding-box gap to the next candidate, null for the last),
  first_line_indent (relative to median continuation start, negative for a
  hanging indent), line_count, glyph_count, bbox, line_ids, bold_fraction,
  italic_fraction, underline_fraction, uppercase_fraction, font_count and
  drop_capital_id. The line IDs reference the page's line_profiles array.
- Line records hold ID, ordered glyph IDs, bbox, baseline, direction,
  gap, baseline_gap, dominant font and size, glyph/word/run counts and
  bold/italic/underline/uppercase fractions. They also hold initial marker,
  initial uppercase, final punctuation/hyphen and caption evidence;
  mathematical symbol/operator counts and symbol fraction, displaced-script
  and possible fraction-bar hints; zero-based indices into layout_proposals;
  neighbouring rule/image IDs; underline path IDs; and optional drop capital
  ID/span. Mathematical flags are evidence, not formula recognition.
- Underlining is inferred from simple vector strokes below native text,
  not from an assumed font flag. Graphic/table/formula proposals veto
  the inference when they substantially cover the line. Text drawn without
  identifiable stroke geometry may not be detected.
- A candidate drop capital attaches to the first adjacent prose line only.
  Its native glyph is not duplicated on other lines. The enlarged glyph
  does not vote for the baseline/dominant font and size. Following lines
  can return to the normal margin after the drop-cap span.
- Measurements use displayed physical PDF points. Unknown/unmeasurable
  properties are null. Whitespace and invisible glyphs do not vote for the
  dominant typography. There is no redundant gap_before or gap_after.
- The parser reads matching saved profiles; if a logical page or narrowed
  column differs from saved geometry or exact glyph/other-object membership,
  it measures the same evidence in the current scope. Manual glyph overrides
  invalidate the page cache; an automatic recognition change rebuilds
  physical profiles. Old physical files with V4 proposals can still be reparsed;
  run dex run -f to persist the new physical profiles. Confirmed paragraph
  nodes in page-layout.json carry source typography measurements. Exact saved
  line IDs are attached when every grammatical line matches a physical line;
  otherwise line_ids is null rather than referring to invented or mismatched
  line IDs. They are
  recognition evidence, not a replacement for glyph data or the grammar.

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
| `unicode_source` | From document, From geometry, Reference outline, Tesseract, GLM-OCR, Unidentified or Human verified |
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
identities and occurrence grouping; the implemented refresh command applies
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

Sections 3.5–3.17 describe earlier releases. Their commands and database
schemas are historical; current instructions are in Sections 2 and 3.1–3.2.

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

The dependency checker was placed in its own file, `src/cli_check_tools.py` . It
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


#### Refresh tests (reported in the subsequent development conversation)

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
  occurrence membership survive refresh.
- parser.py: table_positions translates the already recognised cell
  boundaries into integer grid coordinates; recognition and ownership
  are unchanged. The exporter does not infer tables or maths again.
- cli_rag.py: validates the registered physical revision and matching saved
  tree, projects it recursively, reads indexed physical pages for annotations,
  and writes an atomic sidecar. Semantic values/attributes and MathML are
  copied, not reconstructed. layout_sha256 is a canonical digest of the
  reviewed layout snapshot, used by the reviewer to detect stale exports.
- emitter.py: shared elapsed-time formatting, matching-layout reader,
  canonical layout digest, existing atomic JSON writer.
- glyph-catalogue.py: shared source selection for page-layout and rag.
- cli_review.py and review.html: physical annotation view and safe explicit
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
new image coordinate fields are projected directly by cli_rag.py, with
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

### 3.15 Document refresh and image envelope expansion

The Stage D Figure Grammar source is the baseline. The public command
and file are now refresh and cli_refresh.py; the old command is not an alias.
apply_document() is still shared with extraction. refresh() queues dependent
work when physical JSON is updated, re-reads the registered physical signature,
replays existing line edits via write_layout() and invokes write_rag() only
for existing exports. A persisted refresh_pending entry survives a dependent
writer failure; the next refresh retries without changing the already current
physical file. The schema migration creates this small table automatically.
A no-op refresh does not reparse or rewrite unaffected documents.

figure() calls geometry.expand_rectangles() after all its children have
been recognised. Global whitespace corridors split the caption-free figure
envelope at their midpoints, recursively tiling separable arrangements.
For layouts with no separating corridor, pairwise midpoint bounds use a
separating axis. Overlapping original seeds are not clipped or enlarged:
expansion cannot separate their pre-existing geometric overlap. Different
rectangular arrangements can therefore retain gaps. Image scene references
and coordinates grow with their review bounds; graphical ownership and
figure text coordinates do not change. No new parameters were introduced.

Verification: all nine general test groups pass, including the renamed command,
typography-only correction, preserved line edits, existing/missing RAG exports,
unaffected files, no-op refresh, and simulated layout and RAG failures followed
by retry. An independent 1,000 seeded random rectangle check passed containment,
overlap preservation and input-order independence. All five supplied scientific
archives passed ownership validation and RAG projection: 309 physical sheets,
450 logical pages and 86,726 grammar nodes. Recognition counts are unchanged
(214 figures, 227 images, 1,773 figure texts, 37 tables, 1,372 maths). 104 image
rectangles grew; 12 previously overlapping image pairs were unchanged and
no new overlaps or caption incursions occurred. This is structural verification,
not complete visual ground truth. JavaScript DOM and syntax checks passed;
live browser visual checks and live OCR were not performed.

### 3.16 Stage D reviewer navigation and clipboard

The Stage D Refresh Image Expansion package is the baseline. Only review.html,
the existing reviewer test group and this manual change. expandBranch()
shares lazy construction and recursive collapse for grammatical nodes, lines
and the display-only Figure texts group. jsonBranch() projects figure captions
before images and groups figure text siblings without changing the input tree.
updateSticky() pins the innermost open grammatical parent crossing the
scroll edge, reusing its Locate action and collapse behavior, without adding
another scroll container or persisting view state.

The first toolbar is sticky in both modes. From Document is the displayed
label, while the stored status remains From document. The modal help closes
on a backdrop click; its Close button remains. copyPalette() copies the
original Unicode value, not a decorative combining-mark placeholder, and
falls back to the browser's legacy copy operation when needed. It displays
confirmation only after successful copying, with no layout shift.

All nine test groups pass, including the figure projection's saved-order
invariance, grouped labels, sticky parent selection and collapse, help
dismissal and clipboard success/failure with mocked browser APIs. The
grammar, extraction, parser, RAG projection and preferences are byte-identical
to the preceding package. The five-document corpus was not reprocessed for
this reviewer-only change. Live browser visual and clipboard-permission
testing remain for local acceptance; the browser executable was unavailable.

### 3.17 Stage D document-local glyph corrections

The Stage D Reviewer Navigation package is the baseline. Shared glyph IDs,
occurrence grouping, preview geometry and existing tables are retained.
glyph_document_labels indexes automatic labels by document ID and glyph ID;
for legacy registrations it is lazily initialised from physical JSON, not
from globally edited values. OCR writes only document-local values, and
physical extraction publishes them to physical.json. The automatic label
index may reuse successful OCR from the same registration on re-extraction.

corrections.json contains the document ID, explicit glyph overrides, per-glyph
revisions and batch history, including undone records. The file is loaded
into an in-memory dictionary cached by file identity and signature. Mutations
and Undo use a SQLite write lock to serialise validation and atomic sidecar
publication across reviewer requests; no shared glyph row is edited. Old
global records and history remain readable in SQLite but cannot be safely
attributed to particular documents. Already materialised edits remain the
physical baseline; unmaterialised historical edits must be reviewed again.

The same effective_rows() serves both review modes. All glyph API operations
require a valid document ID in the selected output. The document selector is
shared by both modes; per-document Uses counts, context examples and history
are scoped to that document. Font and Name join the ascending sort controls.
Original remains unsortable. No additional grouping is performed.

The write_layout() wrapper reads the sidecar and uses corrected_physical()
to overlay a temporary input before invoking the unchanged grammar. It
records the effective override digest; refresh detects changes, retries
pending dependent writers, and avoids rewriting physical JSON. A successful
undo of all overrides restores the baseline in the next refresh.

Verification: all nine general test groups pass. Shared-identity tests
cover distinct corrections, automatic OCR isolation, legacy global record
isolation, scoped reviewer API calls, undo, retry, and unchanged physical
and unaffected files. The five scientific documents and live GLM-OCR were
not rerun; regression tests use generated independent documents and mocked
OCR. Browser DOM logic was tested with Node; live browser acceptance remains.

### 3.18 v0.2 verification

All nine general test groups pass, including new Unicode operator variants,
bracket assembly at four scales and malformed chains, metadata precedence,
isolated corrections, reference-database migration, retry after failed
export, single-document review, preference migration and PNG export.
Independent generated PDFs and Node-based reviewer DOM checks pass.
Live Chromium could not run because its executable was unavailable.
Live GLM-OCR and GPU throughput were not measured; OCR service tests
use controlled mocks.

Scientific-paper regression tests use the supplied physical JSON, not
original PDFs. The ownership validator checks no duplication or loss
of physical IDs; this is not a hand-labelled semantic accuracy benchmark.
The five full archived documents passed validation:

| Document | Physical sheets | Logical pages | Figures |
| --- | ---: | ---: | ---: |
| 6424 | 7 | 7 | 4 |
| IntroCyb | 156 | 297 | 143 |
| abdi.primer | 36 | 36 | 13 |
| bullier04rivage | 78 | 78 | 27 |
| wallis96model | 32 | 32 | 27 |
| **Total** | **309** | **450** | **214** |

An actual 6424 RAG export produced four figure and eight constituent
PNGs, all decodable and non-blank, without the original PDF. Old archives
do not contain complete current hyperlink metadata.

### 3.19 v0.2.1 — protected operator parsing and region transitions

The parser now recognises operators on actual baseline bands, reserves
complete limit operands before ordinary scripts and row construction, and
recursively parses each limit in its own scope. The first physical glyph
of a limit no longer dictates the identity or reading order of its operator.
Neighbouring protected bases on a common baseline partition competing
limit candidates. A left-side script can coexist with an over/under limit.
Existing operator Unicode definitions and document grammar are retained.
Fractions share the compound-atom proposal; the new named-function list
is kept in src/params.json. No absolute PDF-point tolerances were added.

The corrected 6424 page 3 summation emits a canonical ∑ with a lower mrow
of j, =, 1 and upper nested n, s, k; max has its complete lower expression
including nested n, C, k and a separate x subscript j. The fraction is
owned by the expression rather than left as a residual line. Page 7 has
two two-column regions, and numbered item 3 retains its continuation
and displayed formula. The physical JSON and corrections are unchanged.
Presentation MathML does not imply full algebraic interpretation: equation
references are still represented in the expression and general inline
script/fence grouping may need further refinement.

All nine test groups passed after the final changes, including protected
variants, centred and adjacent limits, neighbouring operator ownership,
nested scripts, shared typography boundaries and geometric scaling at
0.5, 1, 2 and 4. The corrected seven-page document was reprocessed and
validated. The four other archives completed grammar and physical-object
ownership validation during the repair, before the final small mixed-script
and adjacent-operator refinements tested with synthetic fixtures. Their
page and figure counts remained identical to v0.2:

| Document | Physical sheets | Logical pages | Figures |
| --- | ---: | ---: | ---: |
| 6424 | 7 | 7 | 4 |
| IntroCyb | 156 | 297 | 143 |
| abdi.primer | 36 | 36 | 13 |
| bullier04rivage | 78 | 78 | 27 |
| wallis96model | 32 | 32 | 27 |
| **Total** | **309** | **450** | **214** |

The 6424 RAG projection retained all 54 MathML strings unchanged.
These checks are not a fully labelled semantic benchmark; live OCR,
GPU throughput and the browser were not retested. The RAG schema stays
at format version 0.2, while the CLI reports v0.2.1. No dependencies,
reviewer preferences, reference database or GitHub files were changed.

### 3.20 v0.2.2 — review palette and labels

review.html defines the eight approved colour choices in order, renders
the two eight-column rows, displays Manually Verified (including the
filter, help, table and detail badge), and shortens the clipboard notice.
The stored recognition status is unchanged. General search recognises
both the old and displayed status names; status sorting uses display names.
scene.js retains seven black pattern definitions and No pattern, reusing
the same painter for swatches and the document overlay. Full-strength
colour and neutral white pattern samples remain clear at any opacity.
The painter blends the chosen colour with white and uses the selected
opacity for pattern ink, preserving the opaque hierarchy and multiply
composition with the original PDF. cli_review.py migrates the removed
pattern to No pattern in existing preferences and rejects new uses of it.
The bundled dex.conf maps class colours to the approved palette, retaining
enabled states, pattern choices and 35-percent opacity.

All nine general test groups pass, including HTTP preference persistence,
migration and rejection of removed patterns, status filter and search,
clipboard behaviour, palette order, selection, combined preview and
opacity endpoints in Node DOM fixtures. The parser, grammar, extraction,
RAG schema and correction storage are unchanged. The five archived
documents were not reprocessed for these presentation-only changes.
A live browser visual check was unavailable because the Chromium
executable is missing in this environment.

### 3.21 v0.2.3 — recursive compound maths bases

The four defects diagnosed in equation [4] on page 7 of 6424 were repaired:
the opening norm cannot steal the variable's superscript; the hat is
attached to its visible base; the entire norm owns its exponent; and both
summation limits belong to the protected operator. The unchanged physical
JSON and document corrections suffice. The equation reference remains
inside the MathML expression, as before.

Independent cases cover compound script bases, accents with identical PDF
baselines, paired and assembled brackets, nested delimiters, malformed
pairs, protected limits, ordinary operands beside tall fences and disjoint
glyph ownership at scales 0.5, 1, 2 and 4. All nine general test groups pass. Document-level grammar and
physical-object ownership are checked independently from visual semantics.

The five archived documents completed parser grammar and object-ownership
validation (309 physical sheets, 450 logical pages, 214 figures). 6424,
abdi.primer, wallis96model and bullier04rivage were rechecked with the final
script/fence guards. IntroCyb passed on the immediately preceding repair
revision, before the final guards against ordinary operands beside tall
fences. The last parameter naming change preserves the same 0.75 ratio.
All nine automated test groups passed on the packaged source. The 6424
RAG projection preserved all 54 MathML strings exactly. Existing
unassigned glyphs remain reported; the checks do not establish semantic
correctness of every formula in the corpus. No live OCR or extraction
rerun was required.

[link-1]: #1-purpose-operating-principles-and-intended-use
[link-2]: #2-user-interface-and-operating-examples
[link-3]: #3-source-code-data-structures-and-development-history

### 3.22 v0.2.4 — reviewer visibility

The existing palette uses 60-percent default colour opacity. Pattern ink is
always fully opaque, independent of the colour slider. Saved explicit colour
opacity values remain valid. The source archive retains tests for local use,
while /tests/ is ignored by Git (previously tracked files must be untracked).


### 3.23 v0.2.5 — single-image figures

The figure production is now `image figure_caption?`, with image a terminal
and figure_caption retaining `paragraph+`. This supersedes the historical
panel-separation and image-expansion design in Sections 3.14–3.16. The
existing relative geometric proposals still determine the whole figure and
select external labels. If the boundary intersects a label, a connected
text run is retained in full within the same column and caption band.
The image consumes that complete owned group once,
rather than distributing source IDs across marker and label nodes. The
bounding rectangle of the selected objects is also the physical scene crop;
the optional caption is not part of it. For landscape spreads the scene
crop includes the logical viewport offset.

The renderer writes one PNG per figure, using the image node as the sole
reference. It rejects older figure grammar requiring a new page-layout pass.
Physical extraction, maths, table recognition and the retained reviewer
preferences are unchanged. The existing nine test groups now check complete
image ownership, unlimited caption length, external labels, scaling, sibling
scope, logical-spread crops and the single-image RAG projection. Obsolete
panel partition tests have been removed.

Validation for this release: all nine general test groups passed. Full
parser checks covered 7 physical sheets of 6424, 36 of abdi.primer and
32 of wallis96model; sampled checks covered six physical sheets each
of IntroCyb and bullier04rivage (not full-document regression results).
6424's saved 20 glyph corrections matched 43 occurrences, and its RAG
package rendered exactly four PNGs, including the previously recognised
PNAS banner. The banner remains an inherited figure-recognition issue;
this release does not attempt to classify it differently.


### 3.24 v0.3 — responsive reviewer and figure ownership

The review server starts after enumerating physical-document paths, without
decoding the corpus. Selection calls the same catalogue registration routine
on demand; its in-memory index, verified against the physical revision, is
shared by both modes. Existing corrections continue to use the unchanged
content and glyph hashes. Only a document's first selection incurs indexing.
The glyph dictionary remains a reference-font database only.

The figure production retains its existing grammar and positive graphic
proposal. The initial horizontal distance from the graphic is no longer a
mandatory condition for glyphs in the recognised vertical band; this keeps
isolated panel markers with the image. Caption recognition still delimits the
band. The terminal image receives the horizontal bounds of its enclosing
scope before entering the narrower image scope, and records those limits
both in the logical bounding rectangle and in the original physical scene
crop. The optional caption remains a separate paragraph sequence. Relative
geometry parameters, source extraction and the grammar are unchanged.

Font-reference discovery uses the runtime operating system and WSL kernel
identification instead of a user-maintained WSL flag. WSL uses fontconfig
and the accessible Windows fonts directory (resolved through wslpath where
available). Native Windows uses WINDIR/Fonts. The explicit directory and
source overrides still work.

Validation: all nine general test groups pass, including lazy registration,
repeated selection, document-local corrections, the wait-message lifecycle,
sticky control placement, simulated Linux/WSL1/WSL2/Windows font discovery,
and detached labels at three scales. All five supplied physical documents
were reparsed and passed grammar and physical-ID ownership verification:
6424 (7 sheets), abdi.primer (36), wallis96model (32), bullier04rivage (78)
and IntroCyb (156 physical sheets, 297 logical pages). The 6424 page 4 marker
p4-g4656 now belongs to the image; the separate paragraph disappears and
caption ownership is unchanged. All 20 glyph corrections from the previous
6424 attachment still match 43 occurrences after relocating the test fixture.
The resulting corrected layout passes validation. Sample comparisons of
the four other papers against v0.2.5 found one additional change: a small
graphic in abdi.primer is now owned by its enclosing image.

A local API benchmark listed all five documents in 0.022 seconds; the first
6424 selection took 4.797 seconds and repeated selection 0.002 seconds.
The v0.2.5 startup with just 6424 took 6.355 seconds; these are observations
on the test environment, not guaranteed timings. Actual Windows/WSL fonts
and live GLM-OCR were not available here. The reviewer HTTP and JavaScript
tests passed; an interactive Chromium test could not launch because the
browser executable was absent. The corpus checks used the supplied physical
JSON, not fresh OCR or extraction.

### 3.25 v0.3.2 — recursive mathematical scopes

The source baseline is v0.3.1. Four expressions on the first page of
6424.SI Text were checked against the original PDF and the corrected
physical glyphs: the summation with nested indices, maximum with nested
indices, the two fractions inside extended brackets, and the footnote
fraction with independently scoped summations. All four bitmap fraction
bars are owned once by mfrac; the fifth horizontal mask remains the
footnote separator. The printed footnote's y= on the preceding physical
line remains a separate maths expression. Cross-line equation continuation
is not changed in this repair.

All nine general test groups pass, with independent scaled tests for
nested fractions, vector and image-mask rules, tall brackets, reversed
occurrence order, equal-sized scripts, the 5% size allowance and 2%
baseline displacement. The original five documents and the supplementary
paper pass grammar and physical-ID ownership validation (313 physical
sheets, 454 logical pages). The final axis guard was rechecked on the
bitmap-font document and the supplementary and corrected 6424 inputs;
an exhaustive anchor comparison found that it changes no glyph references
in the other supplied physical archives. All 20 earlier 6424 corrections
matched 43 occurrences; the page 4 figure label and page 7 equation 4
regressions passed.

Direct full-document comparisons with v0.3.1 preserve counts of physical
and logical pages, regions, columns, headers, footers, figures, tables and
footnotes for the five original documents (205 figures and 25 tables in
both versions). The bitmap-font primer's 482 paragraphs are also preserved.
Bullier's paragraphs change from 873 to 888; these boundaries have not all
been manually reviewed. The number of recognised fractions in IntroCyb
changes from nine to two; the old proposals included cropped prose and
angle marks on either side of graphic rules. An ambiguous rule on physical
sheet 86 remains a possible false fraction. These checks establish structural
and targeted mathematical correctness, not semantic correctness of every
formula. No new OCR, physical extraction, grammar, RAG schema, or reviewer
preferences are required or changed.


### 3.26 v0.4.0-rc1 — PP-DocLayoutV4 integration candidate

Layout inference is delegated to the installed pretrained model once per
physical page, loading the model once per document. The model is confined to
an isolated subprocess and receives a 144-dpi displayed-page raster. Its
returned rectangles are converted to displayed PDF points and persisted
with the original physical page. The logical viewport translates boxes
when a landscape sheet splits into two pages. Model output never invents a
glyph, duplicates an occurrence or directly emits a grammar node.

V4 inline and displayed formula proposals select native glyphs only inside
the active grammar scope. Ordinary Roman-word false detections are guarded;
the existing recursive maths productions reconstruct scripts, operators,
fractions, brackets and arrays from the original glyph and rule geometry.
Adjacent wholly enclosed display bands can be merged. The original
standalone heuristic remains only for the original isolated unit fixtures;
it is unavailable in the CLI's run/page-layout/refresh parsing path. It
was removed in rc5 after migrating those fixtures to explicit detector proposals.

Figure recognition accepts V4 image/chart boxes, joins overlapping or
caption-linked panels and supplements these with DEX's native geometry.
Table proposals can constrain and reinforce native cell recognition, and
suppress overlapping image proposals. Existing Camelot-derived cell
extraction and table alignment, original object ownership and native figure
fallback stay in place. Dense vector region expansion batches contained zero-gap objects without
changing the geometric envelope; native IDs avoid expensive dictionary comparisons.
The PDFFigures-inspired obstacle-bounded region
helper is still used by native fallback; its notice remains. No separate
PDFFigures executable is used. Full retirement of that helper requires the
integrated figure regression to pass, not merely the stand-alone detector
benchmark. The integration is a scoped adaptation, not an exact replay of
the stand-alone post-processing fusion algorithm.

The model and PaddleOCR declare Apache-2.0; upstream weights are not
redistributed. See THIRD_PARTY_LICENSES.txt.


### 3.27 v0.4.0-rc2 — reviewer toolbar and glyph usage pane

Reviewer-only changes on the v0.4.0-rc1 candidate. The document selector
precedes the DEX title; Original PDF follows Document Review; the rightmost
display controls are Zoom, Glyph boxes and Hyperlinks, separated from
unresolved glyph navigation by a matching bold vertical bar. Original PDF
is hidden during Glyph Review, as before.

Glyph Review no longer has a duplicate right-hand correction editor.
Source examples occupy the top of a sticky right pane, with independent
scrolling for the examples and the palette area below. A ResizeObserver
measures the wrapped sticky header so that the pane does not overlap it.
Palettes retain their Unicode tooltips and clipboard copying. Existing
catalogue editing and Undo batch are unchanged; Mark selected unknown
preserves the removed editor's unknown action using the existing batch
save and undo API. Recognition, extraction, grammar, model dependencies,
physical JSON and correction schemas are unchanged. Existing extracted
documents can be opened directly using ./dex review. The earlier
recognition acceptance limitations remain; this is not a stable release.


### 3.28 v0.4.0-rc3 — paragraph profiles and regional typography

The shared paragraph extent and profile functions in parser.py measure
provisional paragraphs without a second grammatical parser. Physical
extraction records the profiles before grammatical recognition. Region
recognition now tests the actual gap against the local normal line/paragraph
spacing, then examines sustained predominant font size or name below it.
A short differently styled acknowledgement above the new section does not
veto a common boundary. Multiple columns must corroborate a shared gap;
single-column regions need stronger separation, and no visible ink may
cross the cut. V4 figure, caption, table and display-formula proposals veto
a typography cut when either adjoining candidate substantially overlaps them. There is no bibliography-specific rule. The existing
recursive-descent grammar and object ownership requirements remain intact.

The supplied dex.conf is packaged unchanged. The previous reviewer changes
are included, including the full-height vertical zoom slider, removal of
the two overlay toggles, the 2:1 Glyph Review pane split and grouped palettes.
The V4 runtime/model dependency is unchanged; no extra pip package is needed.


### 3.29 v0.4.0-rc4 — line profiles, shared measurements and hidden installation

The physical extraction worker generates provisional line and paragraph
profiles in the existing horizontal column scope. Each line holds ordered
glyph IDs. The parser uses exact matching saved columns and line evidence
for geometry, marker/caption hints and run counts, and can still rebuild a
narrowed or translated scope. The recursive-descent grammar, glyph ownership,
V4 formula and figure hypotheses, and copied Camelot code are unchanged.
Dominant typography and style fractions use shared measurement code.
Short predominantly underlined candidate headings require additional local
separation evidence. Drop capitals are assigned to the first adjacent prose
line, not repeated in the vertically spanned rows. The new features are
heuristic evidence, not guarantees of heading or mathematical recognition.
A fresh physical extraction is required to persist line profiles in older
documents; grammar-only reparsing remains compatible with prior V4-backed
physical JSON. The supplied configuration and reviewer HTML are unchanged.
No additional runtime packages beyond rc3 are required.


### 3.30 v0.4.0-rc5 — scope-safe figure consolidation, V4-guided masks and detection cleanup

The legacy formula-region heuristic and its token grouping are removed.
V4 proposes formula occurrence boundaries; DEX still performs recursive
MathML recognition, including scripts, protected operator operands, fractions,
radicals, delimiters and arrays. A visual formula may include a native rule
extending beyond its glyph rectangle if it remains inside the same proposal.
The glyphs and rules remain owned by one grammatical expression. Synthetic
maths integration fixtures explicitly identify their intended formula
regions; isolated grammar tests still call mathematical productions directly.

Figure candidates with distinct, horizontally separated V4 regions and a
shared vertical band are recognised independently. Each guided image takes
only native objects whose centres fall in its region, attaching its own
compatible external caption when available. Native fallback survives.
Within a column, a figure wholly enclosed by another figure's image is
consolidated into the containing image; all inner physical IDs (including
any inner caption) are retained as artwork, and the outer caption remains
the figure caption. Merely overlapping or adjacent figures are not removed.
The original native obstacle-bounded geometry procedure and attribution
remain necessary; the full stand-alone hybrid is not equivalent to the
integrated grammar.

The existing Camelot-derived table-cell alignment and ruled-grid methods
remain. V4 table proposals also allow thin one-pixel monochrome masks to
supply native horizontal and vertical grid rules. Closed cells are required,
with unique glyph-centre ownership and a bounded leading band. The model's
table label alone is not sufficient (e.g. theorem boxes and maths arrays).
See the measured table body reference and scoring script in tests.

Optimisation caches font-name normalisation and page proposal lookups,
reuses exact local line evidence during physical profile generation, and
groups typical paragraph-gap computations by font and size. The schema
and supplied dex.conf are preserved; existing physical profile signatures
may be regenerated because params.json gained a table parameter. No new
runtime dependencies or installation commands are required.

The reviewer displays raw JSON, physical properties and recognition
evidence in Arial/Helvetica/sans-serif. During selected-document indexing,
the full sticky toolbar becomes a yellow status bar with large bold text;
the existing controls return when the indexing request completes.


### 3.31 Entity reconciliation, reference OCR and toolchain inventory

The new physical extraction sequence is native PDF extraction → V4 raw proposals
→ same-entity reconciliation → line and paragraph profiling → catalogue and
automatic glyph labelling → recursive grammatical parsing. The original
scene, glyphs, graphics, IDs and raw detector rectangles are preserved.

- `raw_layout_proposals` retains the original V4 outputs.
- `layout_proposals` contains reconciled rectangles with
  `source_proposal_indices`; formula and figure proposals also carry
  `native_ids`. Containment and partial overlap supported by shared native
  ink are used only within a compatible class. A table is not merged with a
  figure merely because their rectangles intersect.
- An uneven composite figure can have one short panel that ends too far
  above the shared caption to pass the ordinary caption-gap test. Before
  physical profiles are generated, a short unanchored image/chart panel
  may inherit the caption of a close, vertically overlapping, native-ink
  supported neighbour if the external caption spans both panels. Distinct
  captions, ambiguity and intervening text or table evidence prevent joining.
  The envelope includes supported native graphics missed by V4, including
  an enclosed legend, edge strokes and nearby detected visual labels.
  `panel_max_horizontal_gap` and `panel_caption_span` in `params.json`
  control the maximum horizontal gap relative to page width and the minimum
  fraction of the combined width spanned by the caption.
- `native_figure_entities` records physical graphic constituents, including
  contained rasters, a uniquely supported enclosing vector panel and the
  reconciled composite figure. No overlapping physical objects are deleted.
  Raw coordinates remain available for diagnosis. Both the single
  reconciled figure proposal and its native membership are written into
  physical.json before grammatical recognition. The parser's existing
  containment safeguard is retained for legacy physical files.
  To apply physical reconciliation to a previously extracted PDF, rerun
  `dex run` (or `dex run -f` to skip OCR); `page-layout` alone reads the
  old physical.json and does not rescan its geometry.
- A single display-formula proposal can own disjoint numerator, denominator,
  operator and script line bands. The associated native glyphs enter a common
  row scope before paragraph assembly. Text outside the detected envelope
  remains separate. Formula recognition is V4-guided, without the old
  independent heuristic fallback. Existing recursive MathML structure
  recognition is retained.
- Caption-class V4 boxes can anchor a caption even if the font mapping
  prevents the text prefix from being read. Caption ownership is confined to
  its visual envelope and to the current sibling scope. Native figure
  geometry and Camelot-derived table logic remain.

The reference font inventory is augmented by two derived SQLite tables,
`reference_outline_index` and `reference_outline_faces`. Only missing faces
are indexed; original font and outline records remain intact. A matching
digest is not sufficient: full canonical command streams must agree. When
an embedded font program has the exact imported fingerprint, the native
glyph ID and actual outline provide stronger evidence; a conflicting mapping
is left unknown. Unhinted embedded TrueType/OpenType outlines are preferred
over raster or renderer-rounded outlines. Unsupported or ambiguous artwork
is not labelled by the dictionary. Explicit manual corrections take
precedence, and the original physical Unicode candidate is retained.

For the original v0.3.1–0.3.5 behaviour, Tesseract used a V4 prose gate
and an 85% isolated-character threshold. These restrictions were superseded
by the evidence-based policy in section 3.33. Run glyph-reference to populate
the local dictionary before extraction.

Clicking a reviewable glyph in Document Review selects the exact catalogue
identity, resets a filter that would hide it, changes the catalogue page,
and scrolls the selected row into view. Clicking a palette button copies
the actual Unicode and can populate the focused correction field or
selected glyph draft. A combining mark is displayed with a dotted circle
in the correction field and current-character cell; only the mark is saved.
The mathematical palette includes left tack (U+22A3). The reviewer still
uses one correction journal and the existing batch and undo mechanisms.

The release is a measured integration improvement, not proof of complete
recognition. Use the separate six-paper benchmark evidence and test report
for the actual results, reference-level misses, exercise limits and
reproduction commands. The document-specific benchmark labels exist only
in tests, never in production.

### 3.32 Shared caption production (v0.3.5)

Figures and tables use `caption : paragraph+`. Table titles remain separate above the body. Adjacent table notes may form part of the same caption. Physical detector labels are unchanged; both parents use the same grammatical caption function and exclusive ownership. Regenerate older semantic trees with `dex page-layout` before RAG export.


### 3.33 Glyph occurrence ranking and evidence-based recognition (v0.3.6)

Recognition remains upstream of the grammatical parser. DEX first uses
the existing exact outline dictionary. For unresolved identities it ranks
visible occurrences by overlap, usable ink size and line/prose evidence,
retaining up to three distinct line contexts. V4 is a ranking hint, not
a veto. A failed attempt cannot suppress a cleaner later occurrence.
The original physical scene, Unicode evidence, and manual correction
journal remain unchanged.

In v0.3.8 dictionary recognition is restricted to exact vector outlines.
Reference raster index construction and matching have been removed. Existing
raster tables are tolerated but unused; prior automatic raster labels are not
reused on a new run. Manual corrections and imported font data are preserved.
Raster crops and bitmap stencil checks for OCR remain unchanged.

Tesseract returns isolated candidates and confidence separately from
acceptance. Punctuation and combining marks are no longer structurally
excluded; plausibly short letter sequences can be recognised as ligatures
with corroboration. Contextual bounding boxes can merge aligned pieces.
Context and isolated results must corroborate one another, with a lower
confidence floor (45) or repeated consistent lower-confidence observations. Conflicting observations remain unresolved. In formula regions,
text-OCR-derived Latin/Greek letters and prose dashes require fallback recognition: DEX must not mistake
a mathematical minus sign for an em dash. Arbitrary threshold reduction
without corroboration is not used. A bounded page/line/PNG cache reduces
duplicate OCR work.

For potentially overlapping ink DEX attempts a glyph-only SVG render;
a supported simple bitmap stencil is extracted directly and checked
against original page ink. Invalid or unsupported renderings fall back
to the measured page crop. Original ink and contextual line rendering
are retained. No glyph is invented from an absent bounding box.

GLM-OCR checks the local Ollama model inventory at each document boundary
where unresolved identities remain. A transport failure stops requests
for that document, with a warning, but later documents can reconnect.
Valid short glyph sequences are considered instead of rejecting every
multi-character response; corroboration is required for multi-character
results or conflicting/overlapping examples. Unresolved identities stay
available for manual review. The external model itself remains unchanged.
Live GLM-OCR performance depends on the local installed model/server.

The existing recognition switches retain their meaning: -x d disables both
dictionary forms and all dictionary writes; -x t disables Tesseract;
-x o disables GLM-OCR; -f equals -x to and leaves the dictionary enabled.
Run `DEX_GLYPH_DIAGNOSTICS=1 ./dex run` for opt-in details in the per-document
recognition_stats.json. No parser grammar or layout-detector changes were
made for this release. See the separate benchmark results for measured
recoveries, limits and the additional recognition time.

### 3.34 Glyph style corrections, bitmap mathematical baselines and Paddle checks (v0.3.7)

In Glyph Review, the last column (Stored style) contains independent Bold and
Italic checkboxes. An indeterminate checkbox means style has not been
identified. Character and style changes share the existing unsaved draft;
Save drafts or Change selected commits both in one document-local correction.
A style-only correction is allowed, including for an unidentified glyph.
Undo, revision checks and refresh retain their existing meaning. Explicit
style choices override extracted font flags in the reviewer and parser
input. After refresh, corrected text nodes carry style_runs (text, bold,
italic); a consistently styled maths token carries MathML mathvariant.
Original scene and native font flags are unchanged.

`./dex glyph-reference -l` (or `--list`) prints the indexed font inventory
from the same read-only query as the import command. It does not discover
fonts, import, migrate or create the database. A missing database is reported
as an error. The import summary counts successful face imports, previously
known/duplicate fingerprints and face-processing warnings; a warning can
also accompany a successfully imported face without Unicode mappings.

For Type 3 bitmap mathematical glyphs, a native drawing origin may not
represent the writing baseline. DEX uses measured ink bottoms for Latin
letters and digits, with a configurable estimated descender correction
for common Latin descenders and commas (scripts.bitmap_descender_em).
The existing 2% script tolerance rejects candidates on either side of the
corrected baseline. The operator anchor uses the measured mathematical
axis for large bitmap operators; sibling ownership is maintained.
Verified duplicate-origin blank bitmap advances in maths are owned by the enclosing row
without emitting meaningless spacing glyphs; legitimate empty multiscript
slots are preserved. This heuristic is intentionally limited to measured
bitmap glyphs; normal vector font origins are unchanged.

`./dex check-tools` performs a small isolated CPU PaddlePaddle matrix
multiplication with the configured OpenMP/MKL/OpenBLAS environment. It
reports the outcome and available build details and writes the
paddle_thread_check entry in dex.conf, preserving all other preferences.
The descriptive keys are paddle_check_detail, paddle_version and paddle_mkl.
Older saved results remain usable until check-tools replaces them.
Only check-tools updates the entry. It stores the thread environment and
relative installed package/native binary file identity (size and mtime);
no Paddle import or computational test occurs in ordinary DEX startup.
When the current CPU configuration matches a previously successful test,
DEX filters only the complete known OMP_NUM_THREADS advisory.
Unverified, failed, changed or non-CPU configurations retain that warning;
all other messages, and all diagnostics from failed subprocesses, remain
visible. The check is evidence of compatibility for this operation,
not a guarantee that every inference will succeed. Defaults remain four
threads; no performance measurements justify changing the default.
Set OMP_NUM_THREADS before check-tools and use the same settings for run
if choosing another thread count. Repeat check-tools after upgrading Paddle
or changing the environment.

### 3.35 Physical and grammatical recognition separation (v0.3.8)

The physical extractor no longer imports parser recognition routines to build
its line, paragraph or table profiles. The shared non-owning candidate
measurements are in geometry.py, physical_profiles.py, table_profiles.py and
layout_entities.py. The existing parser productions alone commit ownership,
choose grammatical alternatives and produce MathML/document nodes.

The physical page now stores geometry_profile=1 and the existing parameter
signature. Each glyph has layout_baseline (displayed page coordinates in PDF
points) and layout_baseline_method (native, bitmap_ink or bitmap_ink_descender).
The original origin, bbox, size, font, scene and occurrence IDs are retained.
For rotated pages alternative displayed coordinates are stored as layout_origin,
layout_direction and layout_bbox; measured bitmap layout_size and layout_bbox
retain their former meanings. A large operator or delimiter may have an
optional layout_math_axis (the prior mathematical line-anchor estimate, not
the raw writing origin). Script comparisons read layout_baseline and retain
the same symmetric 2% displacement tolerance. The estimate is deliberately
limited to the formerly supported bitmap Latin characters, digits and comma;
ordinary vector-font alignment and the existing mathematical ownership logic
are not changed.

A redundant zero-ink bitmap advance records redundant_advance_of, the IDs of
visible glyphs sharing its origin. The physical occurrence is not deleted.
Within a mathematical row it is non-emitting only if a corresponding visible
glyph belongs to that scope. Distinct-origin spaces are kept.

Page-level outside_ids, figure_candidates and physical_regions (ordered
candidate columns of occurrence IDs) are stored alongside the existing
line_profiles, paragraph_profiles and table_profiles. The parser reuses them
when the parameter signature and exact relevant scope match. When grammar has
removed a header, footer, caption, or otherwise narrowed a scope, it may ask
the same physical helpers to propose new local candidates. It never repairs
bitmap baselines while recognising a script. Document-wide margin recurrence,
semantic ownership, ambiguous fractions, limits, scripts, table versus
matrix decisions and final paragraph classification remain grammatical.
No all-pairs spatial relation matrix is stored.

The extraction pass prepares physical data, and publication of automatic
glyph labels regenerates affected physical pages. Manual corrections remain
in corrections.json; effective glyph labels and physical profiles are rebuilt
in the input adapter before the grammar reads that page. This avoids changing
the authoritative native extraction or correction journal. Older physical
files are prepared transiently when a new layout is requested. Run
`./dex run` on the original PDFs to persist the new fields in physical.json;
no reinstall or new dependency is necessary. Existing page-layout.json and
RAG outputs should be regenerated to use the new code.


### 3.35 v0.3.9 — Approved grammar and parser separation

The official `grammar.md` documents the approved ordered block trials:
`table | figure | heading | list | block_separator | paragraph`.
Paragraph is the last-resort production. The `horizontal_separator` production
checks physical boundary clues supplied by rules or substantial vertical gaps;
those gaps are not text spaces, and they consume no glyph. `block_separator`
remains the emitting horizontal-rule production. A missing candidate annotation
never prevents the parser from using native physical evidence.

`parser.py` contains the 34 implemented document production functions, including
`image` as a terminal. `parser_helpers.py` contains general helpers,
`parser_layout.py` contains document-layout support, `parser_maths.py`
contains mathematical geometry/evidence helpers, and `parser_mathml.py`
implements Presentation MathML recognition. `page_layout.py` owns validation,
layout publication and the CLI operation; old `parser` entry points are
re-exported for existing callers. `parser_context.py` retains transaction,
rollback and ownership mechanisms. Every top-level and nested `def` in
`parser.py` has a corresponding document grammatical function. The external
MathML syntax and child structure follow the W3C Presentation MathML
specification, rather than being duplicated in the document grammar.

Physical preprocessing now persists advisory `recognition_candidates` in
`physical.json` for table, figure, item-marker, footnote-marker, separator and
available mathematical-array evidence. The line profiles store marker
spelling and consumed-character extent; paragraph profiles record first-line
marker and hanging-continuation clues. The parser reuses matching line evidence
and falls back to contextual recognition when no stored candidate exists.
This makes candidates non-consuming predicates, not definitive classifications.
Only successful grammatical productions claim physical occurrences.

Shared table alignment supports mathematical arrays with matching or one-sided
spanning parentheses, square brackets or curly brackets, including the
already supported assembled delimiter parts. Truth-table evidence can select
the ordinary TABLE production even when a spanning bracket is present. The
matrix-plus-following-operand shortcut was removed so mathematical recognition
continues across the full expression scope. The MathML validator checks the
expected child counts and the order of multiscript operands, in addition to
physical ID ownership.

The v0.3.9 source tests include grammar/function correspondence, missing
preprocessor->parser import edges, separator reviewer compatibility,
mathematical arrays with trailing operands, one-sided brackets, bracketed
truth tables, and advisory physical candidates. The cached seven-page
`6424.pdf` verification retained the same numbers of semantic node types and
all 37,180 unique owned object IDs. The complete JSON bytes differ;
structural-count agreement is not byte-for-byte identity. The 80-test
focused suite excluding the heavyweight CLI integration case passed; the
full CLI integration run could not be certified in this test environment.
The build introduces no new external runtime dependencies. Existing files
must be regenerated with `./dex run` for persistent physical candidate
annotations. Source extraction and review remain compatible with older
physical files through on-demand profile preparation.


### 3.36 v0.3.9 — Cumulative maintenance revision

All eight previously hyphenated Python module filenames now use underscores:
`cli_check_tools.py`, `cli_glyph_reference.py`, `cli_manifest.py`,
`cli_rag.py`, `cli_refresh.py`, `cli_review.py`, `glyph_catalogue.py`,
and `parser_bracket.py`. Public CLI commands retain their existing spellings,
including `check-tools`, `glyph-reference` and `page-layout`. Ordinary
Python imports replace dynamic application-module imports; imports remain
local to functions or command branches where deferred loading is needed.
The configurable third-party probes in toolchain.py still load dynamically
by package name. No new package is required.

`physical_context.py` supplies non-owning scoped geometry queries;
`parser_context.py` extends this class with consumption and rollback.
`physical_brackets.py` returns delimiter/fence proposals (or no match);
`parser_bracket.py` handles grammar failures and MathML emission.
Physical table and paragraph profiling no longer depend on the transactional
parser infrastructure or emitter. Physical evidence remains advisory.

Operator limit planning now refuses to borrow fragments of long ordinary
alphabetic baseline bands from adjacent lines. This protects line membership
before mathematical expression construction; genuine short/nested limits
remain eligible. This is a relative-geometry heuristic, not a semantic proof
that every long limit is prose. The profile signature revision prevents reuse
of stale row-grouping evidence. Older cached physical files can be prepared
in memory at layout time; rerun extraction to persist the updated profiles.

Whitespace alone is not positive formula evidence. Whitespace-only detector
proposals are ignored and isolated all-whitespace expression fragments become
ordinary text while preserving their physical IDs. MathML spaces within real
expressions and explicitly reviewed valid mspace/mtext remain permitted.

Run `python -m unittest discover -s tests -v` in the installed environment.
For a cached document ZIP containing compact physical.json at its root:
`python tests/replay_corpus.py . archive.zip result.json`.
This replay regenerates profile evidence as needed, parses and validates
ownership, and reports node/root counts, ID digests and elapsed time. It is
not a fresh detector/OCR run or a manual accuracy assessment.

### 3.37 v0.3.9 — Lexical URL recognition before physical.json

URL recognition is performed by `src/physical_urls.py`, invoked from
`physical_paragraph_profiles()` after physical line and provisional paragraph
profiles have been assembled. It is not a second document parser. The
physical candidate records appear in `recognition_candidates.url` in
`physical.json`; each contains `value` (printed text or annotation label),
`href` (destination), `glyph_ids` in physical reading order, `link_ids`
(external PDF URI annotation IDs, when present) and `source` (printed or
annotation). Native glyphs, their geometry and the original `links` array
remain unchanged. The profile signature is revised to invalidate older
physical evidence. Re-run `./dex run` to persist URL candidates for existing
documents; older physical files can be prepared transiently when laying out
a document. Glyph corrections that regenerate profiles also regenerate URLs.

RFC 3986 sections 2–3 and Appendix C govern the permitted URI syntax and the
distinction between URI characters and surrounding prose. DEX recognises
printed HTTP, HTTPS, FTP, mailto, www and DOI forms. Bare DOI references
and the optional DOI label resolve through https://doi.org/; printed www
addresses default to HTTPS unless an actual PDF URI annotation supplies its
destination. The original destination is not fetched. Percent encoding,
query strings, fragments, valid IPv6 literals and parentheses are supported.
Ordinary URI scheme validation is restricted to supported schemes; internal
PDF destinations and other pre-existing annotations retain their existing
mechanism, not new semantic URL nodes. Unsafe browser schemes are not
opened. RFC 3986 is a generic syntax, not a guarantee that a destination
exists. Relative links, arbitrary schemes and Unicode IRIs are not inferred.
As an approved DEX-specific correction, only within a printed URL candidate,
U+2013 (en dash) is mapped to U+002D (ASCII hyphen) before validation and
publication of physical.json. The original glyphs and IDs remain unchanged.
This is a typographical recovery heuristic, not an RFC 3986 equivalence or
proof of reachability. Actual valid PDF annotation destinations remain
authoritative; ordinary annotated labels and prose keep their en dashes.
Other adjacent invalid Unicode letters, marks or dashes still suppress
misleading partial URLs. The profile revision is 4 so earlier cached URL
candidates are regenerated when prepared. Re-extract to persist the
corrected physical.json; page-layout, reviewer and RAG inherit the same
normalised value and destination without further substitution.

Printed candidates can span successive lines of a provisional paragraph.
Physical wrap boundaries are omitted from the URL string; genuine hyphens
and slashes are never removed or inserted. For an unannotated wrap, a slash,
URI punctuation or other positive continuation evidence is required. An
arbitrary alphabetic continuation with no positive clue may remain separate,
because the first word of ordinary prose can also be a valid path component.
Trailing punctuation is interpreted contextually, not declared illegal in
RFC 3986. PDF annotations are authoritative for the destination, and
punctuation-only annotation anchors remain original PDF links rather than
semantic URL items. No attempt is made to connect URLs across pages.

The `url()` production in parser.py takes a complete lexical candidate. It
does not repeat URI parsing. All its physical IDs must be available inside
the inherited grammatical scope; the row-content helper additionally
requires contiguous reading-order membership within the selected paragraph,
heading or margin run. A rejected or partial candidate leaves original
glyphs available for ordinary recognition. URL recognition precedes maths
grouping, so a V4 formula proposal cannot own an accepted URL's glyphs.
A successful URL is a single child of a text node, carrying the complete
value and href; the child owns the physical IDs. Internal line boundaries
are suppressed only for that item. Adjacent punctuation retains its
original spacing through the join_previous flag. Document Review uses the
existing safe link-opening function for the clickable semantic text; the
original PDF hyperlink controls remain unchanged. RAG copies the complete
URL and original annotation references without re-recognising it. Explicit
manual line replacements are still literal semantic edits; they do not run
the physical URL recogniser on newly typed text.

No new dependencies or CLI options are required. The release version remains
0.3.9. Native regression reproduction (no detector/OCR):
`python tests/replay_native_urls.py input.pdf output.jsonl`.
The script writes and reloads physical.json page by page and validates the
semantic page and physical ownership; it optionally skips specified dense
vector pages for a bounded verification run. It is not a visual accuracy
benchmark of the pretrained detector.

## DEX 0.3.10 — mathematical arrays and publication integrity

Physical preprocessing records scoped mathematical array candidates in
`recognition_candidates.mathematical_array`, including delimiter symbols,
physical delimiter IDs, cell glyph IDs, and bounding boxes. The shared
row/cell partition in `table_profiles.py` supports aligned grids, vertical
vectors, paired round/square/curly fences, absolute-value and norm bars,
one-sided curly braces, grouped equations, piecewise functions and nested
arrays. Unfenced grids need an explicit local detector proposal. Ordinary
horizontal vectors are not converted into arrays. A physical proposal is
not a grammatical commitment: the parser checks inherited scope and
consumes IDs only on success. Delimiters become stretchy MathML operators;
cells recursively use the existing MathML productions. Genuine grid rules
can supply MathML rowlines/columnlines; fenced Boolean tables with headings
are semantic table nodes with a truth_table kind, delimiter and grid-rule
metadata retained in RAG. Not all transition diagrams are truth tables.

Each extraction writes directly into a new document directory named
<PDF stem>_YYYYmmdd_hhmm, preserving relative source directories. If that
name already exists, the next unused minute suffix is reserved. Previous
outputs and their manual corrections remain untouched. No staging directory,
directory exchange or publication recovery is used. New runs start with
fresh document-local corrections; the shared glyph reference database is
unchanged. Use the full timestamped directory name for explicit selection.
An interrupted run may leave incomplete output in its own directory.

The page layout records the SHA-256 revision of the exact physical file.
Revision comparisons use this digest, not a copied file's timestamp.
Legacy layouts use their previous size/timestamp check until refreshed.
Document Review explicitly warns if the layout is missing or stale;
`./dex refresh` repairs missing/stale semantic layouts from available
physical data, without requiring a new PDF scan. RAG generation remains a
separate operation and should be repeated after a changed layout.

All Python module filenames use underscores; public CLI commands are
unchanged. URL normalisation remains confined to the physical URI
recogniser: en dashes inside valid URL candidates become ASCII hyphens,
with original glyphs and physical IDs preserved.


## DEX 0.3.11 — aligned mathematical rows and spanning annotations

A local formula containing two or more compact, aligned relations is now
recognized as distinct equation rows, even when the row's glyphs are tightly
spaced. A physical-column window can supply this evidence when V4 does not
detect a formula. Detector rectangles remain useful scope limits; ordinary
prose and independent horizontal vectors are not converted into equation
arrays merely because two baselines are present.

The shared array grid in `table_profiles.py` stores original cell glyph IDs
and explicit zero-based `spans` descriptors (row, column, rowspan, colspan)
in the physical mathematical-array candidate. A small isolated vertical
arrow, optionally accompanied by a short label, between two identically
aligned data-row patterns is a spanning side annotation, not a third
logical row. Independent side-by-side diagrams with short labels are
partitioned before the main parser sees their cells. Full-height side
annotations are emitted beside an inner data mtable in the same mrow: a
stretchy vertical arrow can therefore stretch against the complete table
rather than depending on MathML rowspan rendering. Other spans retain their
standard rowspan/columnspan attributes and covered slots are omitted.
A real blank cell remains an empty mtd. The reviewer and RAG preserve these
MathML attributes, including explicit positive widths for mspace and
minimum sizes for stretchy arrows. Physical advances are measured in em;
a geometric gap between consecutive array groups is emitted as non-owning
spacing, with no fabricated physical glyph ID.

The preprocessor rejects clipped upright prose words at formula boundaries.
A fully enclosed Roman connective in a mathematical cell (e.g. “or”) is
represented by mtext, not a sequence of mathematical identifiers. Compound
PDF paths containing only straight rules belonging to multiple independently
profiled tables are reserved from figure recognition. Their original path
ID remains owned by the enclosing column; no artificial figure or duplicate
path is emitted.
The profile signature revision is bumped so older provisional evidence
is regenerated when the parser prepares a page.

Unbracketed and bracketed Boolean truth tables share the semantic TABLE
production; assignment cells must supply positive Boolean evidence and a
header row. Transition diagrams containing + and 0 are not automatically
truth tables. The normal MathML productions continue to recognize fenced
arrays, grouped equations, piecewise functions, vertical vectors, nested
arrays and compound delimiters. The existing bounded native parser fallback
remains for legacy scopes; very large grids should be supplied by the
physical preprocessor rather than guessed across unrelated siblings.

No change is made to timestamped output directory creation, CLI switches,
reference font recognition or URI normalization. Reviewer and edited
MathML allow positive row and column spans as well as width and minsize.
The display of general spans and stretchy operators remains dependent on
the external MathML renderer.

Maintained Python functions and named JavaScript functions are documented
with Doxygen-style brief, detailed purpose, parameter and return comments.
The source retains comments explaining the physical/grammatical boundary,
scope restrictions, rollback, and output provenance.

### Independent equation baselines (0.3.11 cumulative correction)

A detector bounding box can enclose two complete equations on separate
baselines. In IntroCyb.pdf, Ex. 4, the gap near the relation operator produced
two apparent grid columns, and the long right-hand cells failed the compact
array check. The ordinary display-formula fallback subsequently combined
the glyphs of both rows horizontally.

In `src/table_profiles.py`, `equation_row_anchors()` shares the original
compact relation evidence with `aligned_equation_rows()`. Native discovery
still needs the earlier aligned anchors; a scoped formula proposal can
instead provide complete independent equation evidence (visible operands
on both sides). `array_cells()` preserves the separate baseline partition.
If a grid fails the compact-cell check, `mathematical_array_grid()` tests
the original rows, combining cells only inside each baseline, and emits a
one-column physical array candidate if the evidence is sufficient. Explicit
spans are not flattened by this fallback. The existing lexical precision
limits continue to apply: it is not an unrestricted multiline equation
recogniser.

The parser consumes those physical cell IDs using the existing transactional
MathML array production, with scripts reconstructed recursively within each
cell. The result is an mtable containing one mtd per mtr, not a merged
horizontal expression. The RAG export preserves the complete MathML.
The physical profile signature revision is 8, so outdated candidates are
recomputed during page preparation.

The new focused replay tests verify distinct numbered rows, correct local
superscript binding, unique glyph ownership and identical RAG MathML.
No new grammatical production, URL rule, output management, or CLI command
is introduced.

### Detached leading labels inside figures (0.3.11 cumulative correction)

On IntroCyb printed pages 22 and 23 (physical sheet 16), V4 already
identified the complete vector-diagram rectangles. The first native paths
started below the leading labels. The old native-band recognition rejected
or skipped those labels, leaving them as independent overlapping paragraphs.
This did not duplicate their physical IDs; it assigned them to the wrong
semantic owner. Page 23 also accepted the figure before the preceding
introductory text.

`layout_entities.figure_membership()` now publishes positive, non-owning
membership for isolated uncaptioned vector figures with detached leading
labels. It uses reconciled detector rectangles, native vector support,
original glyph IDs, and competing text/table/formula/caption evidence.
Table rules and shared table-rule IDs are excluded. Detected external
captions and nearby native caption markers veto the specialised candidate,
leaving the existing general caption recognition path intact. Raster-only,
unbounded, ambiguous and overlapping detector cases retain the established
fallback; the new rule does not attempt arbitrary figure segmentation.

`physical_paragraph_profiles()` produces this evidence before line and
paragraph profiling. In `physical.json`, the existing
`recognition_candidates.figure` records retain their bounding boxes and
may include `evidence: detached_figure_labels`, `glyph_ids` and
`graphic_ids`. These are occurrence IDs, not new or consumed objects.
The physical profile signature revision is 9. Logical-page contexts retain
only whole candidates contained in their physical scope, translating the
rectangle into local displayed coordinates without changing IDs.

`paragraph_extent()` stops at the leading row of a complete, available
figure plan, rather than merging that row into preceding prose. The
existing recursive-descent `figure()` production accepts the plan only
when its first row is reached and all candidate IDs are still within the
unconsumed inherited scope. Pending graphic IDs are reserved from the
legacy native-band fallback. The existing `image()` terminal owns the
complete graphical content and labels transactionally. Table precedence,
the figure grammar, original scene, caption handling, RAG projection and
output publication are unchanged.

The focused replay `tests/replay_figure_membership.py` reproduces the
original defect using the previous source and confirms both figures in
the revised source. It verifies physical ownership, surrounding paragraphs,
crop rectangles and RAG structure, as well as the actual printed-page
location. The independent mathematical-baseline regression remains intact.

## Reviewer toolbar and interface languages (0.4.0)

The reviewer opens at its existing local address and does not require an
additional package. The folder icon opens the **server-side** output
selector: it never invokes a browser upload dialog. The absolute output
directory is shown above the table. Each row identifies an original PDF
filename and, beneath it, its unique output revision directory. This is how
different timestamped runs of the same document remain distinguishable.
The date is the physical.json modification time recorded by the server;
the size is the byte length of that file, displayed in B/KiB/MiB/GiB.
Filename ordering is ascending, with identical filenames newest first;
Date always orders newest first, and Size always orders smallest first.
Repeated clicks do not reverse these specified directions. Double-click a
row, or select it and click OK; Cancel or Escape leaves the current document
unchanged. The selector refreshes its listing when opened. A single available
document opens automatically at startup; multiple documents open the selector.
Switching to a different document with unsaved glyph edits asks for confirmation.

The document and glyph review icons show the active review mode. In
Document Review, the editable **Pages:** field accepts the exact logical page
label, including labels such as 10-b; Enter or Go navigates to that page.
The arrow buttons navigate one logical page at a time. The **Glyphs:**
controls navigate first, previous, next and last unresolved occurrence,
and the counter indicates its position in the document-wide unresolved list
(0 if no occurrence is focused). The vertical zoom slider starts at its midpoint, position 133 in the 25–241
range. The previous scale is multiplied by 1.25, so the initial document
scale is 166.25% and the full range is 31.25–301.25%. Original PDF and
reconstructed content use the same scale. The icon tooltips use a yellow background and follow
the chosen interface language.

The sticky line spans the entire application window. Open, Save and approve
(Glyph Review), the current filename, Original PDF, page/glyph navigation
and language selection remain in their original toolbar positions. Only
Document Review and Glyph Review move to the existing vertical zoom bar
at the left, immediately below the sticky line. The zoom slider shares
that same bar in Document Review; in Glyph Review the bar remains and the
slider is hidden. No additional vertical toolbar is used. During indexing,
the yellow notice covers the entire sticky line and the mode controls are hidden.

In Glyph Review, the first table heading is a master selection checkbox.
Check it to select all glyphs on the current visible page (subject to the
500-glyph batch limit); uncheck it to clear all checked glyphs, including
those on other catalogue pages. Individual row checkboxes still operate
independently; a partially selected page shows a mixed state. Pending
character/style edits are retained when selection is cleared. The separate
selection buttons, selected/unsaved counter and explanatory paragraph have
been removed; actionable warnings remain. The save icon in the sticky line
combines all pending
character/style corrections and checked glyph approvals. A glyph which is
both corrected and checked is included only once. An unknown glyph must
have its character assigned before approval. The existing server validates
every revision and writes a single atomic correction batch; a failed request
leaves the pending entries and checks available for retry. The existing
server limit of 500 distinct glyphs per batch is enforced in the reviewer,
and Undo batch uses the Option A (Lucide undo) icon in the sticky line.
The search field, search mode, status filter, status help, catalogue count
and actionable notices also move from beneath Catalogue into that same
full-width sticky line. The Catalogue title and glyph table remain in the
main pane. Document Review uses the identical icon within its document-content
toolbar for Undo line correction. The two operations remain
separate and retain their existing server actions. Saving corrections does not itself run
the extraction or refresh pipeline.

The language icon selects English (`en`), Turkish (`tr`), French (`fr`),
Italian (`it`) or Spanish (`es`). The reviewer persists the choice as
`reviewer.language` in `dex.conf` (default `en`).
Changing language translates visible interface strings, accessibility labels
and tooltips in place; it does not change the current document, page,
catalogue filter, pending entries, or expanded document structure. Turkish
navigation labels are **Sayfa:** and **Glyph:**; Footer is **Sayfa Altlığı**.
Interface strings are stored independently in UTF-8 JSON catalogues under
`src/i18n/`, one file per language (e.g. `en.json`, `tr.json`). Each file
uses the English UI strings as stable keys. The menu is generated from the
available catalogues at reviewer startup; English is required and is the
fallback for missing keys or an unknown stored language. To add a language,
copy the English catalogue to an appropriately named language-code JSON file,
translate the values (preserving template placeholders), and restart the
reviewer. Source document text,
Unicode character names, MathML, raw JSON and technical details from the
backend are deliberately left unchanged. Interface language is unrelated
to recognition/OCR language options.

The server exposes `GET /api/file-selector` (resolved directory and file
metadata), `GET /api/i18n` (translation dictionary), and
`GET/POST /api/language` (interface preference). POST uses the existing
review session token. The pre-existing `/api/documents` array is retained,
with additional size, date and revision metadata. Opening the selector
does not catalogue the documents or run OCR; selection uses the existing
lazy index. No grammar, extraction, output-publication, or dependency
behaviour is changed by this release.

## Physical-page imposition: single, paired, and quad logical pages (v0.4.1)

`physical_page` recognises a single page, an opposite-orientation pair, or a
four-page grid in that priority order. The authoritative grammar is:

```antlr
physical_page
    : {quad_evidence} page page? page? page?
    | {pair_evidence} page page?
    | page
    ;
```

These predicates are non-consuming evidence tests. `page` and all subordinate
productions retain their existing grammar and source-occurrence ownership. The
physical-to-logical transformation is performed before PAGE parsing, using the
same implementation for all arrangements:

| Arrangement | Physical page | Logical page | Grid | Central gutter(s) |
|---|---|---|---|---|
| Single | Portrait or landscape | Same orientation | 1 x 1 | None |
| Pair | Landscape | Portrait | 1 x 2 | Vertical |
| Pair | Portrait | Landscape | 2 x 1 | Horizontal |
| Quad | Portrait | Portrait | 2 x 2 | Vertical and horizontal |
| Quad | Landscape | Landscape | 2 x 2 | Vertical and horizontal |

Evidence is collected across *all occupied physical sheets of the same
orientation* in the document. A centre-aligned, uninterrupted whitespace
corridor must be supported on every such sheet; for quads both corridors are
required. The minimum corridor width is the greater of the original
`column_gutter_em` threshold and
`geometry.imposition_min_gutter_fraction` (default 0.012 of sheet dimension).
Any ink crossing a required centre line vetoes that arrangement. The
recogniser tries the four-page arrangement first, then the orientation-
appropriate pair, then preserves a single page. It does not interpret
arbitrary off-centre gaps as logical-page boundaries. If the document mixes
portrait and landscape physical sheets, persistent evidence is assessed
separately for those two orientation cohorts, preserving existing
landscape-spread/portrait-single document behaviour. A different layout
within one cohort invalidates that cohort's proposed split; mixed layouts
within the same orientation are not yet supported automatically.

Portrait stacked-pair recognition additionally requires independent
substantial content in both halves on at least one sheet of the cohort;
this protects ordinary documents from false splits at persistent body/footer
gaps. For text this means at least two substantial text lines in each half,
with at least six visible glyph occurrences in each line. Alternatively,
each half can contain a substantial native image or raster ink envelope
wider than 6% of the physical width and taller than 3% of its height.
These thresholds are maintained only in `src/params.json` under `geometry`:
`imposition_min_substantive_lines`, `imposition_min_line_glyphs`,
`imposition_raster_min_width_fraction`, and
`imposition_raster_min_height_fraction`.

A sheet may contain only some of its permitted logical cells. Two occupied
diagonal quadrants (or three occupied quadrants) can establish a quad when
both central gutters persist. A single occupied quadrant alone cannot prove
the grid, but may be recognised once other same-orientation sheets establish
it. Empty cells are omitted but do not change the indices of occupied cells. A physical sheet
contains `arrangement: [rows, columns]`, and every emitted logical page in
a split contains `logical_slot`, numbered in row-major order from zero.
The Reviewer renders these as **1-a**, **1-b**, **1-c**, **1-d** on a
fully occupied quad, then **2-a**, **2-b**, etc. for the next physical sheet.
A partially occupied quad containing only top-left and bottom-right pages
is labelled 1-a and 1-d, not 1-a and 1-b. The sequential internal logical
`number` field remains independent of the physical-page suffix.

For every candidate cell, the physical viewport is translated into local
coordinates on both X and Y axes. Its original physical IDs never change.
All descendant bounding boxes, typography boxes, page-local table/figure
proposals and native scene crops are translated consistently. A common
scanned-sheet image belongs to the parent physical sheet only, while the
OCR/recognition regions use disjoint raster ink envelopes. The original
image is not duplicated among logical pages. RAG image crops are always
recorded in the physical scene coordinate system. Existing 1 x 2 spread
coordinates, single-page outputs, and the full physical scene are preserved.

Run the focused tests with:

```bash
python -m unittest tests.test_imposition -v
python -m unittest tests.test_page_layout.LayoutTests.test_physical_and_logical_pages -v
```

The coverage includes both pair orientations, both quad orientations,
partial occupancy, centred-gutter vetoes, a normal unsplit two-column page,
scanned four-up sheets, original-object ownership, coordinates, and reviewer
navigation. Run the complete regression suite before deploying new code.
The interactive Chromium test and end-to-end CLI subprocesses additionally
require a supported browser/network environment and complete local Python
runtime dependencies. This change does not add a neural model, a dependency,
a new Reviewer control, or modify grammar productions below `page`.

## Reviewer performance: incremental zoom and revision-aware caching (v0.4.2)

Stage B updates the existing SVG viewport and dimensions on zoom without rebuilding its physical
scene. Moving among logical pages within the same physical PDF sheet changes the SVG viewBox
and associated links/inspector without reconstructing the original scene. Switching between
Original PDF and recognised character representations continues to rebuild the SVG because the
representation changes. Document navigation retains glyph highlights, physical coordinate
associations, overlays and all existing reviewer controls.

Stage C retains up to six completed physical-sheet responses in a bounded LRU client cache.
Entries expire after 30 seconds, and pending requests are deduplicated. Explicit document
selection and navigation refresh, glyph save/undo and semantic line corrections invalidate both
completed and in-flight entries. Adjacent physical sheets can be prefetched without blocking
the current view; prefetching is cancelled logically when the active navigation changes. A
logical page never owns an independent duplicate physical-sheet cache entry.

The Python Reviewer memoises up to four parsed semantic layouts. Its keys include the physical
registration, inode, size and modification/change timestamps of both physical.json and
page-layout.json, so an externally refreshed or replaced layout does not reuse a stale tree.
Semantic line updates operate on a private deep copy before atomic publication and explicitly
clear the layout cache. The renderer, grammar, catalogue and revision validation remain the
only authorities for their respective data. Browser profiling requires local browser access.

## Reviewer performance: delegated SVG interaction and incremental catalogue (v0.4.3)

Stage D uses one click listener for each interactive SVG rather than one
listener per scene object and recognised glyph. The reconstruction registers
physical scene IDs as it creates nodes, so recognised mode does not need a
separate scan of the SVG. The nearest registered target determines whether
an original object is inspected, a uniquely associated glyph is selected,
or ambiguous associations are presented for review. Passive examples and
ink previews install no click listener. The SVG allowlist, local reference
prefixes, clipping, original glyph geometry, Type 3/bitmap handling and
legacy bounds fallback are retained. Shared bitmap definitions are inspected
at most once per recognised scene. Coincident traces still require agreement
on the effective character, bold and italic values.

Stage E prepares searchable fields lazily, once per catalogue and interface
language; it retains the current sorted inventory instead of sorting the
filtered subset again on every keypress. Text input is debounced by 120 ms;
explicit search-mode, status and sort changes and exact document-to-glyph
navigation apply immediately. General search retains the original fields,
including the English and translated status labels; exact character search
remains case-sensitive. A change of document or catalogue replaces the index.

The table retains overlapping rows and their existing correction inputs,
selection, style controls and ink when the inventory records are unchanged.
New inventory records receive fresh row handlers so optimistic revisions
cannot become stale silently. Selection, clearing and pagination still
operate on the same 50-row page and 500-entry atomic batch limit. Pending
drafts and checked entries retain their original revisions. The five external
UTF-8 language files and English fallback are unchanged.

Only missing original ink preview IDs are requested from the existing
document-scoped API; overlapping pending requests share the same response.
A bounded LRU retains up to 200 preview payloads and successful viewBoxes
within an approximate 8 MiB serialized UTF-16 payload budget (not a heap
limit). The current visible rows and outstanding requests are separate from
that budget. A fresh catalogue or document switch discards cached previews
and invalidates late responses; save and undo reload the catalogue. Hidden
Glyph Review does not measure previews. Missing graphical definitions are
cached as such; failed or zero SVG-bounds measurements are not cached as
successful geometry. Each displayed preview is reconstructed with a fresh
local SVG prefix, and all newly needed measurements are collected before
writing their viewBoxes. No cached SVG DOM is shared between rows.

Stages B/C remain in place. No changes to extraction, evidence preprocessing,
grammar, parser, glyph recognition, semantic layout, persistence, palette,
translations, export formats or Python Reviewer API are introduced by D/E.
There is no new runtime dependency or user setting. The JSON tree is outside
this stage. Benchmark results are sensitive to the document and browser;
structural work counts are distinct from actual browser rendering timings.

## Progressive document opening, extended zoom and native MathML (v0.4.4)

Document Review now opens first. This permits reading the first physical sheet
without waiting for the complete glyph catalogue. The selected review mode
is retained when switching files after startup. Glyph Review is always
available through the existing vertical mode bar, but its catalogue cannot
be populated until the document's stable glyph identities have been indexed.

The Reviewer uses a lightweight, read-only path for initial browsing. For
current compact physical JSON it scans physical-sheet byte boundaries without
decoding every sheet; legacy JSON uses the existing reader. It reads only
the requested physical sheet and derives logical-page labels from the saved,
revision-verified layout using the same logical-view function as indexed
navigation. Up to eight offset snapshots are retained by full file identity.
The layout's existing physical revision hash still requires reading the file,
and the semantic layout is parsed as a whole; provisional loading is not a
promise of constant first-page latency for arbitrarily large files.

The initial scene uses the extracted physical labels and the saved semantic
layout. It is explicitly marked provisional while the existing full-document
catalogue request runs in the background. The sticky indexing notice no longer
hides the toolbar or mode/zoom bar. While this request holds the catalogue
lock, read-only page browsing, region location, zoom, file selection and
configuration endpoints remain usable. Glyph selections requiring stable
identities, unresolved-glyph counts, line corrections, glyph catalogue editing
and entire/exported JSON requests become available when indexing completes.
Saved glyph overrides are not guessed during provisional browsing.

When indexing finishes, the active logical view upgrades automatically to
authoritative page labels, corrections and navigation. The current page,
focus and scroll position are retained where possible. The JSON branch state
is kept if the active sheet and saved layout are unchanged. If the user is
navigating during completion, the newest requested view wins. Provisional and
indexed cache entries are separate, invalidated on transition, and late
requests cannot update another selected document. Physical and semantic
layout identities must agree between provisional navigation and page responses.
Neighbour prefetch now requests up to two sheets ahead and one behind, within
the existing six-sheet cache. The full catalogue remains serialized through
the original shared database lock; no partial index is published. The same
glyph identity digest is memoized per indexing run for repeated occurrences
(maximum 16,384 cached keys); its inputs and resulting IDs are unchanged.

The zoom slider retains positions 25, 133 and 241, with the existing minimum
31.25% and midpoint 166.25%. The upper half now increases linearly to 753.125%
at its maximum (2.5 times the previous 301.25% maximum). Zoom changes still
update the existing SVG viewport and dimensions without reconstruction.

The JSON content tree now uses the actual serialized Presentation MathML in
mathml_expression.mathml, parsed as XML and inserted into the MathML namespace.
Safe root attributes (including display), operators, spacing, fractions,
scripts, roots, matrices and operand order are preserved; browser-native
MathML rendering and installed mathematical fonts determine appearance. An
allowlist prevents scripts, foreign markup, event handlers, external links,
styles and external entities from entering the document. Valid formulas are
cached as detached parsed roots and cloned for every preview. Older records
without safe serialized MathML fall back to the existing semantic
presentation tree. Truth-table cells use the same expression rendering path.
The Original PDF switch still controls the left scene only; the right tree
continues to show semantic content, and Raw JSON still exposes the data.
No external equation service, network access, or new runtime dependency is
required. Native visual fidelity depends on the browser's support for MathML
Core and on the available maths fonts; it is not pixel-identical across all
browsers or third-party equation editors.
