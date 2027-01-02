"""Validate recognised documents and publish page-layout.json."""
import re
from pathlib import Path
from time import monotonic

from parser_context import NoMatch
from emitter import atomic_json, elapsed
from geometry import load_parameters






## @brief Validate the Presentation MathML subset emitted by DEX.
# @details Validate the recognized structure and physical ownership before publishing the semantic
#   layout.
# @param n Current tree node or local record under examination.
# @return None; effects are applied to the explicitly provided state or destination.
def validate_mathml_children(n):
    """Validate the Presentation MathML subset emitted by DEX.

    Child cardinalities/ordering follow W3C Presentation MathML; glyph/rule
    ownership is separately checked against the physical objects.
    """
    kind=n['type']; children=[c['type'] for c in n['children']]
    # MathML uses rowspan and columnspan (not HTML's colspan). Reject
    # malformed spans before publishing, rather than relying on browser repair.
    for key in ('rowspan','columnspan'):
        if key in n.get('attributes',{}):
            value=n['attributes'][key]
            if kind!='mtd' or not isinstance(value,str) or not re.fullmatch(r'[1-9][0-9]*',value):
                raise ValueError('Invalid MathML cell span: '+key)
    exact={'mfrac':2,'mroot':2,'msub':2,'msup':2,'msubsup':3,
           'munder':2,'mover':2,'munderover':3,'mathml_expression':1}
    leaves={'mi','mn','mo','mtext','mspace','mprescripts','none'}
    if (kind in exact and len(children)!=exact[kind] or
        kind in leaves and children or
        kind=='mtd' and len(children)>1 or
        kind in ('mrow','msqrt','mtable','mtr') and not children or
        kind=='mtable' and any(c!='mtr' for c in children) or
        kind=='mtr' and any(c!='mtd' for c in children) or
        kind=='mmultiscripts' and (len(children)!=6 or children[3]!='mprescripts')):
        raise ValueError('Invalid Presentation MathML structure: '+kind)
    if kind=='mathml_expression' and children and children[0] not in (
            'mrow','mi','mn','mo','mtext','mspace','mfrac','msqrt','mroot','msub','msup','msubsup',
            'mmultiscripts','mover','munder','munderover','mtable'):
        raise ValueError('Invalid mathematical expression root: '+children[0])


## @brief Check leaf ownership, including explicit unassigned physical objects.
# @details Validate the recognized structure and physical ownership before publishing the semantic
#   layout.
# @param root Root or anchor record within the current scope.
# @return None; effects are applied to the explicitly provided state or destination.
def validate(root):
    """Check leaf ownership, including explicit unassigned physical objects."""
    blocks=r'(?:heading|paragraph|table|figure|list|separator)'
    productions={'heading':r'(?:heading_number )?(?:text|line_break)(?: (?:text|line_break))*',
                     'paragraph':r'(?:text|mathml_expression|line_break)(?: (?:text|mathml_expression|line_break))*',
                     'list':r'list_item(?: list_item)*',
                     'list_item':r'item_marker(?: '+blocks+r')+',
                     'footnote_section':r'footnote(?: footnote)*',
                     'footnote':r'footnote_marker(?: '+blocks+r')+',
                     'table_cell':r'(?:'+blocks+r'(?: '+blocks+r')*)?',
                     'author':r'author_name(?: institution)*(?: email)*',
                     'author_name':r'text','institution':r'text','email':r'text',
                     'figure':r'image(?: caption)?',
                     'image':r'',
                     'caption':r'paragraph(?: paragraph)*',
                     'table':r'(?:table_title )?table_row(?: table_row)*(?: caption)?',
                     'table_row':r'table_cell(?: table_cell)*',
                     'table_title':r'paragraph(?: paragraph)*'}
    ## @brief Traverse the current tree recursively while preserving traversal order.
    # @details Validate the recognized structure and physical ownership before publishing the semantic
    #   layout.
    # @param n Current tree node or local record under examination.
    # @param seen Set of already emitted physical IDs; duplicates are rejected.
    # @param parent Parent element or context used for inherited constraints.
    # @param in_maths Whether the current validation node is within a MathML expression.
    # @return None; effects are applied to the explicitly provided state or destination.
    def walk(n,seen,parent=None,in_maths=False):
        in_maths=in_maths or n['type']=='mathml_expression'
        if n['type']=='url' and (parent!='text' or n['children'] or not n.get('objects') or
                not isinstance(n.get('value'),str) or not n['value'] or not isinstance(n.get('href'),str) or not n['href']):
            raise ValueError('URL requires a complete owned text candidate')
        if n['type']=='image' and (parent!='figure' or not n.get('objects') or 'scene_crop' not in n):
            raise ValueError('Image requires owned graphics in a figure')
        if n['type'] in ('figure_text','image_marker','coordinates','subfigure','figure_caption','table_note'):
            raise ValueError('Obsolete figure production')
        if n['type']=='separator' and (in_maths or parent not in ('column','table_cell','list_item','footnote') or n['children']):
            raise ValueError('Separator outside grammatical block scope')
        if in_maths or n['type']=='mathml_expression':
            validate_mathml_children(n)
        if n['type'] in productions and not re.fullmatch(productions[n['type']],
                ' '.join(c['type'] for c in n['children'])):
            raise ValueError('Invalid grammar production: '+n['type'])
        for k in n.get('objects',[]):
            if k in seen:
                raise ValueError('Duplicate emitted physical ID '+k)
            seen.add(k)
        for child in n.get('children',[]):
            walk(child,seen,n['type'],in_maths)
    sheets=[s for s in root['children'] if s['type']=='physical_page']
    if not sheets or len(sheets)!=len(root['children'])-1:
        raise ValueError('Document requires physical pages')
    for sheet in sheets:
        arrangement=tuple(sheet.get('arrangement',(1,2) if len(sheet['children'])>1 else (1,1)))
        if (arrangement not in ((1,1),(1,2),(2,1),(2,2)) or
                not 1<=len(sheet['children'])<=arrangement[0]*arrangement[1] or
                any(p['type']!='page' for p in sheet['children'])):
            raise ValueError('Invalid physical page production')
        slots=[p.get('logical_slot',i) for i,p in enumerate(sheet['children'])]
        if slots!=sorted(set(slots)) or any(not 0<=s<arrangement[0]*arrangement[1] for s in slots):
            raise ValueError('Invalid logical-page slots')
        seen=set();walk(sheet,seen)
        unassigned=sheet['unassigned']
        if len(set(unassigned))!=len(unassigned) or seen.intersection(unassigned) or len(seen)+len(unassigned)!=sheet['physical_object_count']:
            raise ValueError('Physical sheet ownership mismatch')
    for p in (p for s in sheets for p in s['children']):
        # PAGE production order, including the mandatory region sequence.
        types=' '.join(c['type'] for c in p['children'])
        if not re.fullmatch(r'(?:header )?region(?: region)*(?: footnote_section)?(?: footer)?',types):
            raise ValueError('Page children do not match grammar: '+types)
        for r in (c for c in p['children'] if c['type']=='region'):
            if not r['children'] or any(c['type']!='column' for c in r['children']):
                raise ValueError('Region must contain columns')
            for c in r['children']:
                if any(b['type'] not in ('heading','paragraph','figure','table','list','separator') for b in c['children']):
                    raise ValueError('Unexpected active block production')
        seen=set();walk(p,seen)
        if not set(p.get('outside_layout',[]))<=set(p['unassigned']):
            raise ValueError('Outside-layout object incorrectly assigned')
        if len(seen)+len(p['unassigned'])!=p['physical_object_count']:
            raise ValueError('Physical object count mismatch')
        if seen.intersection(p['unassigned']):
            raise ValueError('Assigned object also unassigned')



## @brief Parse exactly one registered physical revision and publish its sidecar.
# @details Validate the recognized structure and physical ownership before publishing the semantic
#   layout.
# @param record Registered document, glyph or dependency record for this operation.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @param db Open SQLite connection for the current catalogue operation.
# @return None; effects are applied to the explicitly provided state or destination.
def write_layout(record,params,db=None):
    """Parse exactly one registered physical revision and publish its sidecar."""
    from pdf2json import physical_header,read_page,check_document
    path=Path(record['path'])
    check_document(record)
    import glyph_catalogue as catalogue
    corrections=catalogue.read_corrections(record)
    physical,offsets=physical_header(path,catalogue.page_index(db,record) if db is not None else None)
    changes=corrections['glyphs']
    if changes and db is None:
        raise ValueError('Document corrections require a document index')
    overrides=catalogue.occurrence_overrides(db,record,changes) if changes else {}
    class Pages:
        ## @brief Iterate the stored values in their existing order.
        # @details Validate the recognized structure and physical ownership before publishing the
        #   semantic layout.
        # @param self Current instance and its local state.
        # @return Yields the matching records in traversal order; does not return a materialized
        #   collection.
        def __iter__(self):
            for offset in offsets:
                page=read_page(record,offset)
                if params.get('_require_v4') and 'layout_proposals' not in page:
                    raise ValueError('Physical data predates V4; rerun dex run on the original PDF')
                catalogue.apply_overrides(page,overrides.get(page['number'],{}))
                from physical_profiles import prepare_page
                prepare_page(page,params)
                yield page
        ## @brief Report whether the current container contains data.
        # @details Validate the recognized structure and physical ownership before publishing the
        #   semantic layout.
        # @param self Current instance and its local state.
        # @return Whether the current iterable has physical pages.
        def __bool__(self):
            return bool(offsets)
    physical['pages']=Pages()
    from parser import document
    result=document(physical,params)
    validate(result)
    check_document(record)
    from output_revision import physical_revision
    data=dict(physical_sha256=physical_revision(record),format='dex-page-layout',source=record['source'],
              physical_size=record['size'],physical_stamp=record['stamp'],document=result)
    if stamp:=catalogue.correction_digest(corrections):
        data['corrections_sha256']=stamp
    if stamp:=catalogue.line_digest(corrections):
        data['line_corrections_sha256']=stamp
    from line_review import replay
    conflicts=replay(db,record,data,refresh_base=True)
    validate(result)
    check_document(record)
    atomic_json(path.with_name('page-layout.json'),data)
    if conflicts:
        print(f'WARNING: {record["source"]}: {len(conflicts)} line correction(s) could not be matched; retained in corrections.json',flush=True)



## @brief Read catalogued physical JSON without re-extraction; write atomically.
# @details Validate the recognized structure and physical ownership before publishing the semantic
#   layout.
# @param source Input document, source path or source metadata identifier.
# @param output Output destination for the requested operation.
# @param glyph_directory Directory containing the shared glyph reference catalogue.
# @param require_v4 Require saved detector evidence instead of silently accepting an absent layout proposal.
# @return Command exit status for layout generation.
def page_layout(source,output,glyph_directory,require_v4=False):
    """Read catalogued physical JSON without re-extraction; write atomically."""
    import glyph_catalogue as catalogue
    from contextlib import closing
    params=load_parameters()
    params['_require_v4']=require_v4
    failures=0; processed=0
    catalogue.prepare_reference(catalogue.database_path(glyph_directory,create=True))
    with closing(catalogue.memory_index(output)) as db:
        documents=catalogue.catalogued_documents(db,output)
        if not documents:
            raise ValueError('No catalogued documents; run dex run first')
        for record in documents:
            if source is not None and not catalogue.matches_source(record,source):
                continue
            processed+=1
            start=monotonic()
            try:
                from parser import write_layout as current_write_layout
                current_write_layout(record,params,db)
                print(f'{record["source"]}: {elapsed(monotonic()-start)}',flush=True)
            except (ValueError, OSError, NoMatch) as e:
                failures+=1
                print(f'ERROR {record["source"]}: {e}',flush=True)
    if not processed:
        raise ValueError('No matching catalogued documents')
    return int(bool(failures))

