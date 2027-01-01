# DEX grammar

The following productions document the recursive-descent parser. The fenced blocks contain the grammar; the parser itself uses Python functions. Ordered block alternatives are tried in the order shown, with transactional rollback and paragraph last as the default.

`{condition}` is a non-consuming recognition predicate. It may inspect provisional physical profiles and competing candidates. It does not own physical objects, and missing candidate annotations must not veto recognition based on other evidence. A successful production still consumes its terminals/physical objects transactionally. The predicates describe required recognition evidence, not obligatory positive V4 classifications.

## Document

```antlr
document
    : metadata physical_page+
    ;

metadata
    : metadata_item*
    ;

metadata_item
    : title
    | author
    | publisher
    | publication_date
    | identifier
    | abstract
    | keywords
    | subject
    | category
    | language
    | copyright
    | source_identifier
    | custom_metadata
    ;

author
    : author_name institution* email*
    ;

author_name
    : text
    ;

institution
    : text
    ;

email
    : text
    ;
```

## Page

```antlr
physical_page
    : page
    | page page
    ;

page
    : header?
      horizontal_separator?
      region+
      horizontal_separator?
      footnote_section?
      horizontal_separator?
      footer?
    ;

header
    : (text | page_number)*
    ;

footer
    : (text | page_number)*
    ;

region
    : column+
    ;

column
    : block*
    ;

block
    : table
    | figure
    | heading
    | list
    | block_separator
    | paragraph
    ;
```

## Headings, paragraphs and text

```antlr
heading
    : {heading_evidence} heading_number? (text | line_break)+
    ;

paragraph
    : text_content (line_break text_content)*
    ;

text_content
    : (text | mathml_expression)+
    ;

mathml_expression
    : mathml_element
    ;

text
    : text_element+
    ;

text_element
    : url
    | glyph
    | decorated_expression
    ;

url
    : url_candidate
    ;

decorated_expression
    : msub
    | msup
    | msubsup
    | mmultiscripts
    | mover
    | munder
    | munderover
    ;
```

`url_candidate` is a complete lexical candidate recognised in physical preprocessing under RFC 3986 (https://www.rfc-editor.org/rfc/rfc3986). It references original glyphs, with the destination supplied by printed text, DOI resolution or a PDF URI annotation. Its internal physical line breaks are not grammatical line breaks. The parser accepts it only as a whole within its inherited scope.

`mathml_element` is an external nonterminal: its syntax and child cardinalities follow W3C Presentation MathML (https://www.w3.org/TR/MathML3/chapter3.html), and are recognised in `src/parser_mathml.py`. This document does not duplicate the MathML standard. DEX-specific geometric evidence (fractions, radicals, fences, arrays and scripts) is supplied by physical preprocessing and contextual recognisers. Mathematical arrays use the physical table/cell alignment facilities; paired round, square and curly brackets, single absolute-value bars and double norm bars can enclose mathematical arrays. One-sided curly braces group equations or piecewise rows; a vertical vector is a one-column array. Horizontal vectors remain ordinary mathematical expressions. Nested arrays and cell-local scripts, fractions and radicals use the same recursive MathML productions. A truth table is treated as a table with logical content, not a separate syntactic production. Physical candidate cell IDs are evidence, not semantic nodes; the enclosing production verifies scope and owns them transactionally. Explicit empty cells emit empty mtd elements, and separating rules may become rowlines or columnlines.

MathML recognition is recursive within the current expression scope. A
decorated expression may use another MathML expression as its base, including
an accented variable or an `mrow` enclosed by paired delimiters. Protected
operator limits, fence contents and script operands have disjoint ownership.
Fence recognition emits standard Presentation MathML rather than a new
document-layout class. The delimiter pairs and accent symbols are defined in
`src/params.json`. Unmatched delimiters are not forced into a pair.

## Tables

The `{table_evidence}` predicate can use physical table profiles, aligned cells or rules; it must not rely exclusively on V4. Tables are tried before figures to preserve previous corrections. Truth tables are tables, while the same physical row/column evidence can support a mathematical `mtable` within MathML.

```antlr
table
    : {table_evidence} table_title? table_row+ caption?
    ;

table_title
    : paragraph+
    ;

table_row
    : table_cell+
    ;

table_cell
    : block*
    ;
```

## Figures

The `{figure_evidence}` predicate may combine V4 proposals with native graphics. Figure evidence is not decisive when the same content qualifies as a table.

The terminal image owns all recognised graphical content and associated text,
including panel markers. It is rendered as a single PNG from the original
scene, excluding the optional caption. The caption remains machine-readable.

```antlr
figure
    : {figure_evidence} image caption?
    ;
```

## Lists

`alphanumeric` means a Unicode letter or digit (excluding underscore); `marker_closer` is `.` or `)`; `special_marker` comprises the configured bullet/symbol markers. Ordinary item markers are separated from subsequent text by whitespace. Recognition additionally requires a hanging continuation or another aligned marker for ambiguous non-bullet items; simple bullets provide positive evidence. These contextual conditions are precomputed where possible in line and paragraph profiles and checked transactionally by the parser.

```antlr
list
    : list_item+
    ;

list_item
    : {item_recognition_conditions} item_marker block+
    ;

item_marker
    : bullet
    | alphanumeric+ marker_closer
    | special_marker+
    ;
```

## Footnotes

The footnote recogniser also permits a bare number followed by whitespace, adjacent symbolic markers, and a displaced superscript number without an intervening space. Page/column context remains necessary; a lexical match alone does not constitute a footnote.

```antlr
footnote_section
    : footnote+
    ;

footnote
    : {footnote_recognition_conditions} footnote_marker block+
    ;

footnote_marker
    : bullet
    | alphanumeric+ marker_closer
    | special_marker+
    | number
    ;
```

## Other

`horizontal_separator()` is the single page-boundary production. The `boundary_evidence` terminal is an abstract physical clue provided by a vector rule or a significant vertical gap relative to ordinary local line and paragraph gaps. A gap consumes no object; an eligible physical rule can be owned by the page. `block_separator()` produces a separate block-level separator when it owns an eligible horizontal rule. Neither function treats spaces or tab characters as page separators.

```antlr
horizontal_separator
    : boundary_evidence
    ;

block_separator
    : horizontal_rule_evidence
    ;

caption
    : paragraph+
    ;

```

