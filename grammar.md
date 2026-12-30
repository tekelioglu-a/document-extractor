# DEX grammar

The following productions document the recursive-descent parser. The fenced blocks contain the grammar; the parser itself uses Python functions.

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
      separator?
      region+
      separator?
      footnote_section?
      separator?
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
    : heading
    | paragraph
    | table
    | figure
    | list
    | separator
    ;
```

## Headings, paragraphs and text

```antlr
heading
    : heading_number? (text | line_break)+
    ;

paragraph
    : text_content+
    ;

text_content
    : text
    | mathml_expression
    | line_break
    ;

mathml_expression
    : mathml_element
    ;

text
    : text_element+
    ;

text_element
    : glyph
    | decorated_expression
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

MathML recognition is recursive within the current expression scope. A
decorated expression may use another MathML expression as its base, including
an accented variable or an `mrow` enclosed by paired delimiters. Protected
operator limits, fence contents and script operands have disjoint ownership.
Fence recognition emits standard Presentation MathML rather than a new
document-layout class. The delimiter pairs and accent symbols are defined in
`src/params.json`. Unmatched delimiters are not forced into a pair.

## Tables

```antlr
table
    : table_title? table_row+ table_note?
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

table_note
    : paragraph+
    ;
```

## Figures and images

An image requires actual owned graphical content, even with no marker.
All associated figure text is owned directly by the figure. Its coordinates
are relative to the upper-left corner of the complete figure.


```antlr
figure
    : image+ figure_text* figure_caption?
    ;

image
    : image_marker?
    ;

image_marker
    : text
    ;

figure_text
    : text coordinates
    ;

coordinates
    : x y width height
    ;

figure_caption
    : paragraph+
    ;
```

## Lists

```antlr
list
    : list_item+
    ;

list_item
    : item_marker block+
    ;

item_marker
    : bullet
    | number
    | letter+
    | symbol+
    ;
```

## Footnotes

```antlr
footnote_section
    : footnote+
    ;

footnote
    : footnote_marker block+
    ;

footnote_marker
    : number
    | letter+
    | symbol+
    ;
```

## Other

```antlr
separator
    : horizontal_bar
    | whitespace
    ;
```

