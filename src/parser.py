"""Recursive document/Presentation MathML recognition from physical JSON.

All grammatical decisions live here. The parser consumes physical IDs only
inside the current sibling scope. Candidate geometry is not a second parser.
"""
import builtins
from collections import Counter, defaultdict
import json
import re
import unicodedata
from pathlib import Path
from statistics import median
from time import monotonic

import geometry as geo
from parser_context import (ParserContext, NoMatch, attempt, alternative,
                            optional, one_or_more, terminal)
from emitter import node, atomic_json, mathml, elapsed
from physical_profiles import (
    glyph_value, horizontal, list_flat, attach_drop_capitals,
    row_baseline, normal_spacing, glyph_style, normal_font_name,
    font_name, row_font, typography_profile, visible_profile_glyph,
    underline_rules, line_underline, line_profile, paragraph_profile,
    paragraph_gaps, profile_signature, saved_line_index, saved_column,
    line_evidence, column_profiles, physical_paragraph_profiles)
from xml.etree.ElementTree import tostring
from geometry import load_parameters, maths_baseline, script_baseline
from physical_profiles import (
    word_gap, plain, rule_candidate, maths_rules, script_size,
    row_runs, visible_ink, spread_document, logical_scopes, centre,
    page_runs, outside_items, rule_like, centre_gutters, region_columns,
    typography_region, block_rows, recognised_paragraph_profile, caption_start, heading_rows,
    paragraph_extent, layout_boxes, box_contains_center, coverage, operator_prefix,
    operator_plans, formula_atoms, fraction_operands, centre_in_ink, marker_match)
from table_profiles import (
    aligned, masked_table_grid, table_rules, table_text_plan, table_positions)
from layout_entities import (
    figure_proposals)



from parser_helpers import (first_row,scoped,glyph_node,finish_page,metadata_field,page_number_value,display_bounds,optional_probe,ordinary_glyph,translate_page_node,metadata_values,figure_same_style,inside_maths,url_candidates,row_content)
from parser_maths import (math_evidence,neural_math,maths_order,accent_symbol,accent_base,script_delta,script_candidates,decoration,math_leaf,radical_parts,matrix_parts,ElementMath)
from parser_mathml import extensible_delimiter,brackets
from parser_mathml import (maths_subtree,decorated,decorate_base,msub,msup,msubsup,mmultiscripts,mover,munder,munderover,decorated_expression,mrow,maths_function,mathml_element,fenced_expression,protected_operator,mathml_expression,mfrac,mathematical_rule,bar_decoration,msqrt,mroot,mathematical_array,mtable,mtr,mtd)
from parser_layout import (margin_observation,margin_candidate,claim_margin,footnote_candidate,profiled_table,table_caption,coalesce_contained_figures,separate_guided_figure,item_rows,bracketed_truth_table)
from page_layout import validate,write_layout,page_layout
## @brief DOCUMENT: metadata followed by physical sheets, in document order.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param physical Physical JSON record or document header supplied by the caller.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return Document semantic root with metadata and physical sheet children.
def document(physical,params):
    """DOCUMENT: metadata followed by physical sheets, in document order."""
    sources=physical.get('pages')
    if not sources:
        raise ValueError('document requires at least one page')
    arrangements,rasters=spread_document(sources,params)
    support=Counter()
    for source in sources:
        ctx=ParserContext(source,params)
        scopes,_=logical_scopes(ctx,arrangements.get(source['number'],(1,1)),rasters.get(source['number']))
        keys={key for scope in scopes for top in (True,False)
              for key in margin_observation(scope,top)[3]}
        support.update(keys)
    result=node('document',[metadata(physical)])
    number=1
    for source in sources:
        ctx=ParserContext(source,params)
        sheet=physical_page(ctx,arrangements.get(source['number'],(1,1)),number,rasters.get(source['number']),support)
        result['children'].append(sheet)
        number+=len(sheet['children'])
    return result



## @brief PHYSICAL_PAGE: single, opposite-orientation pair, or same-orientation quad.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param arrangement Persistent centred grid geometry (rows, columns).
# @param number Physical or logical page number as defined by the caller.
# @param raster Detected full-page image or spread evidence.
# @param support Repeated margin evidence collected across the document.
# @return Recognized semantic node; a failed production may raise NoMatch.
def physical_page(ctx,arrangement,number,raster=None,support=None):
    """PHYSICAL_PAGE: logical pages in a persistent centred grid."""
    w,h=ctx.page['width'],ctx.page['height']
    physical_number=ctx.page['number']
    scopes,sheet_only=logical_scopes(ctx,arrangement,raster)
    children=[]
    for child_ctx in scopes:
        child_ctx.margin_support=support or {}
        child_ctx.page=dict(child_ctx.page,number=number+len(children))
        child=finish_page(child_ctx,page(child_ctx),physical_number)
        offset=child_ctx.page.get('offset',(0,0))
        if any(offset):
            translate_page_node(child,offset)
        if 'logical_slot' in child_ctx.page:
            child['logical_slot']=child_ctx.page['logical_slot']
        children.append(child)
    # A scanned imposed sheet has one image occurrence shared by its viewports.
    # Its ID belongs to the sheet, never twice to sibling logical pages.
    sheet_items=[g for g in sheet_only if raster and g['id']==raster[0]['id']]
    sheet_only=[g for g in sheet_only if g not in sheet_items]
    unassigned=[g['id'] for g in sheet_only]+[k for c in children for k in c['unassigned']]
    return node('physical_page',children,items=sheet_items,number=physical_number,bbox=[0,0,w,h],
                arrangement=[*arrangement],
                physical_object_count=len(ctx.objects),unassigned=unassigned,
                unassigned_glyphs=[g['id'] for g in sheet_only if g['kind']=='glyphs']+
                    [k for c in children for k in c['unassigned_glyphs']],
                outside_layout=[g['id'] for g in sheet_only]+[k for c in children for k in c['outside_layout']])



## @brief Recognize document metadata from the supplied physical JSON header.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param physical Physical JSON record or document header supplied by the caller.
# @return Recognized semantic node; a failed production may raise NoMatch.
def metadata(physical):
    values={}
    for source in ('source_metadata','metadata'):
        for key,value in (physical.get(source) or {}).items():
            if value is None or value==[] or value=={} or isinstance(value,str) and not value.strip():
                continue
            values.setdefault(metadata_field(key),(key,value))
    return node('metadata',[metadata_item(k,v) for k,value in values.values()
                            for v in (value if metadata_field(k)=='author' and isinstance(value,builtins.list) else [value])])



## @brief Map one source metadata field into its grammatical semantic representation.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param key Stable field or record identifier.
# @param value Input value to inspect, normalize, serialize or store.
# @return Recognized semantic node; a failed production may raise NoMatch.
def metadata_item(key,value):
    field=metadata_field(key)
    if field=='author':
        return author(value)
    allowed={'title','publisher','publication_date','identifier','abstract','keywords','subject','category','language','copyright','source_identifier'}
    return node(field if field in allowed else 'custom_metadata',key=key,value=value)



## @brief Recognize author data and optional institutional or email children.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param value Input value to inspect, normalize, serialize or store.
# @return Recognized semantic node; a failed production may raise NoMatch.
def author(value):
    if not isinstance(value,dict):
        return node('author',[author_name('; '.join(map(str,value)) if isinstance(value,builtins.list) else value)])
    names=value.get('name',value.get('author_name',''))
    return node('author',[author_name(names),*[institution(v) for v in metadata_values(value,'institution')],
                          *[email(v) for v in metadata_values(value,'email')]])



## @brief Emit the author-name production with its owned textual meaning.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param value Input value to inspect, normalize, serialize or store.
# @return Recognized semantic node; a failed production may raise NoMatch.
def author_name(value):
    return node('author_name',[node('text',value=str(value))])



## @brief Emit the institution metadata production.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param value Input value to inspect, normalize, serialize or store.
# @return Recognized semantic node; a failed production may raise NoMatch.
def institution(value):
    return node('institution',[node('text',value=str(value))])



## @brief Emit the email metadata production.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param value Input value to inspect, normalize, serialize or store.
# @return Recognized semantic node; a failed production may raise NoMatch.
def email(value):
    return node('email',[node('text',value=str(value))])



## @brief PAGE controls grammar order, optional alternatives and repetition.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def page(ctx):
    """PAGE controls grammar order, optional alternatives and repetition."""
    with ctx.production():
        # Non-layout marks remain accounted for on the physical sheet, but
        # cannot be offered to prose, maths or figure productions.
        outside=outside_items(ctx)
        with ctx.scope([g for g in ctx.available() if g['id'] not in outside]):
            # Margin candidates are excluded from body scope only after
            # the appropriate header/footer evidence has been established.
            head,head_rules=margin_candidate(ctx,True)
            head_node=header(ctx,head) if head else None
            rules=horizontal_separator(ctx,head_rules)
            foot,foot_rules=margin_candidate(ctx,False)
            tail={g['id'] for g in foot+foot_rules}
            notes,note_rules=footnote_candidate(ctx,[g for g in ctx.available() if g['id'] not in tail])
            if notes and not optional_probe(ctx,lambda c:footnote_section(c,notes)):
                notes,note_rules=[],[]
            # Reserve the accepted trailing notes before recognizing body
            # regions, preventing the paragraph fallback from owning them.
            tail.update(g['id'] for g in list_flat(notes)+note_rules)
            regions=[]
            # REGION repetition is bounded by the inherited body scope,
            # not by re-scanning the whole physical page on each call.
            with ctx.scope([g for g in ctx.available() if g['id'] not in tail]):
                while item:=region(ctx):
                    regions.append(item)
            if not regions:
                raise NoMatch('PAGE requires a layout region')
            rules+=horizontal_separator(ctx,note_rules)
            note_node=footnote_section(ctx,notes) if notes else None
            rules+=horizontal_separator(ctx,foot_rules)
            foot_node=footer(ctx,foot) if foot else None
        return node('page',[head_node,*regions,note_node,foot_node],items=rules,
                    number=ctx.page['number'],bbox=[0,0,ctx.page['width'],ctx.page['height']],
                    outside_layout=sorted(outside))



## @brief Recognize and consume a page header only from its assigned margin scope.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @return Semantic header node, or ordinary grammatical rejection.
def header(ctx,items=None):
    return claim_margin(ctx,'header',margin_candidate(ctx,True)[0] if items is None else items,lambda c:row_content(c,[maths_order(c)],[],lambda q:[text(q)],url))



## @brief Recognize and consume a page footer from its isolated margin scope.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @return Semantic footer node, or ordinary grammatical rejection.
def footer(ctx,items=None):
    return claim_margin(ctx,'footer',margin_candidate(ctx,False)[0] if items is None else items,lambda c:row_content(c,[maths_order(c)],[],lambda q:[text(q)],url))



## @brief Recognize one region, then call COLUMN once for each sibling.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def region(ctx):
    """Recognize one region, then call COLUMN once for each sibling."""
    items=ctx.available()
    if not items:
        if 'region' in ctx.boundaries:
            return None
        with ctx.production():
            ctx.boundaries.add('region')
            return node('region',[column(ctx,allow_empty=True)])
    # The remaining object scope is the input to this production, not an
    # independently classified page tree. Consume only its first region.
    cols=region_columns(ctx,items)
    with ctx.production():
        children=[]
        for col in cols:
            with ctx.scope(col):
                children.append(column(ctx))
        ctx.boundaries.add('region')
        return node('region',children)



## @brief COLUMN repeats BLOCK in its own scope; unrecognised ink stays intact.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param allow_empty Permit an empty column only when grammar requires the initial region.
# @return Recognized semantic node; a failed production may raise NoMatch.
def column(ctx,allow_empty=False):
    """COLUMN repeats BLOCK in its own scope; unrecognised ink stays intact."""
    items=ctx.available()
    if not items and not allow_empty:
        return None
    with ctx.production():
        glyphs=ctx.available('glyphs')
        _,saved=saved_column(ctx,items,glyphs) if all(horizontal(g) for g in glyphs) else (None,None)
        if saved:
            rows=[[dict(ctx.objects[k],_drop_capital_span=q['drop_capital_span']) if k==q['drop_capital_id']
                   else ctx.objects[k] for k in q['glyph_ids']] for q in saved]
        else:
            rows=block_rows(ctx,glyphs)
        normal=normal_spacing(rows,geo.size(glyphs),ctx.params['geometry'],ctx.params['grouping']['gap_multiplier'])
        body=geo.size(glyphs if len(rows)>2 else [g for g in ctx.objects.values() if g['kind']=='glyphs'])
        children=[]
        while rows or ctx.available('images') or ctx.available('paths'):
            before=ctx.checkpoint()
            result=optional(ctx,lambda c:block(c,rows,normal,body,children))
            if result is None:
                break
            if ctx.checkpoint()==before:
                raise ValueError('BLOCK made no progress')
            children.append(result)
            rows=[[g for g in row if g['id'] not in ctx.consumed] for row in rows]
            rows=[r for r in rows if r]
        children=coalesce_contained_figures(children)
        run=[]
        for child in children+[None]:
            if child is not None and child['type']=='paragraph':
                run.append(child['typography'])
            elif run:
                paragraph_gaps(run,ctx.params)
                run=[]
        residual=ctx.available()
        ctx.consume(residual)
        return node('column',children,items=residual,contents_deferred=bool(residual or ctx.page.get('raster_bbox')),
                    **({'bbox':display_bounds(ctx,items)} if items else
                       {'bbox':ctx.page['raster_bbox']} if 'raster_bbox' in ctx.page else {}))



## @brief Try the approved block alternatives in grammar order, leaving paragraph as fallback.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @param body Body-region recognition context.
# @param previous Previously accepted sibling semantic nodes, used as context.
# @return First matching grammatical block node.
def block(ctx,rows=None,normal=None,body=None,previous=()):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    return alternative(ctx,lambda c:table(c,rows,normal),lambda c:figure(c,rows,normal),
                       lambda c:heading(c,rows,normal,body),lambda c:list(c,rows,normal),
                       lambda c:block_separator(c,previous),lambda c:paragraph(c,rows,normal))



## @brief Recognize consecutive prose or maths-containing lines as one paragraph.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @return Recognized semantic node; a failed production may raise NoMatch.
def paragraph(ctx,rows=None,normal=None):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    if not rows:
        raise NoMatch()
    selected=paragraph_extent(ctx,rows,normal)
    # A displayed formula can span multiple adjacent baseline bands. Only
    # wholly enclosed rows may be joined; inline prose stays in its row.
    if 'layout_proposals' in ctx.page:
        for b in layout_boxes(ctx,'display_formula'):
            if all(box_contains_center(g,b) for g in selected[-1]):
                while len(selected)<len(rows) and all(box_contains_center(g,b) for g in rows[len(selected)]):
                    selected.append(rows[len(selected)])
        merged=[]
        for r in selected:
            if merged and any(all(box_contains_center(g,b) for g in merged[-1]+r)
                              for b in layout_boxes(ctx,'display_formula')):
                merged[-1]+=r
            else:
                merged.append(r[:])
        selected=merged
    children=[]
    # Merge only independently supported formula bands, within this paragraph.
    gs=list_flat(selected); box=geo.bounds(gs); scale=geo.size(gs)
    margin=scale*ctx.params['geometry']['fraction_margin_em']
    paths=[p for p in maths_rules(ctx) if geo.overlap(box,p['bbox'],0)>0 and box[1]-margin<=p['bbox'][1]<=p['bbox'][3]<=box[3]+margin
           and p['bbox'][3]-p['bbox'][1]<=scale*ctx.params['geometry']['fraction_bar_height_em']]
    with ctx.scope(gs+paths):
        children=row_content(ctx,selected,paths,text_content,url)
    return node('paragraph',children,typography=recognised_paragraph_profile(ctx,selected))



## @brief Recognize a heading using positive layout and typography evidence.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @param body Body-region recognition context.
# @return Recognized semantic node; a failed production may raise NoMatch.
def heading(ctx,rows=None,normal=None,body=None):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    if not rows:
        raise NoMatch()
    body=geo.size(list_flat(rows[1:]) or rows[0]) if body is None else body
    normal=normal or normal_spacing(rows,body,ctx.params['geometry'])
    box=geo.bounds([g for g in ctx.objects.values() if g['id'] in ctx.scope_ids])
    width=box[2]-box[0]
    selected=heading_rows(ctx,rows,normal,body,width)
    if not selected or neural_math(ctx,list_flat(selected)):
        raise NoMatch()
    children=[]
    # A numeric heading prefix is a leaf, not another paragraph/list item.
    r=selected[0]
    match=re.match(r'^\s*\d+(?:\.\d+)*\.\s+|^\s*\d+(?:\.\d+)+\s+',plain(ctx,r))
    if match:
        count=match.end()
        prefix=[]
        for i,g in enumerate(r):
            if i and word_gap(ctx,r[i-1],g):
                count-=1
            if count<=0:
                break
            prefix.append(g)
            count-=len(glyph_value(g))
        if prefix and len(prefix)<len(r):
            ctx.consume(prefix)
            children.append(node('heading_number',items=prefix,value=plain(ctx,prefix)))
            selected=[r[len(prefix):],*selected[1:]]
    with ctx.scope(list_flat(selected)):
        children.extend(row_content(ctx,selected,[],lambda c:[text(c)],url))
    return node('heading',children)



## @brief Use V4 detection, then parse original glyphs with recursive maths.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized textual and mathematical content in the current scope.
def text_content(ctx):
    """Use V4 detection, then parse original glyphs with recursive maths."""
    gs=maths_order(ctx)
    if not gs:
        raise NoMatch()
    # Detector and native array candidates are proposals of occurrence
    # membership, not a second semantic grammar.
    groups=neural_math(ctx,gs)
    owners={k:i for i,g in enumerate(groups) for k in g}
    # Preserve reading order; a formula proposal cannot consume another
    # sibling's glyphs, nor jump across intervening prose.
    out=[]; start=0
    while start<len(gs):
        owner=owners.get(gs[start]['id'])
        end=start+1
        while end<len(gs) and owners.get(gs[end]['id'])==owner:
            end+=1
        group=gs[start:end]
        # Whitespace and non-mathematical sibling runs stay in text; they
        # must not be appended to an unrelated expression.
        if owner is None or all(glyph_value(g).isspace() for g in group):
            out.append(scoped(ctx,group,text))
        else:
            b=geo.bounds(group); tol=geo.size(group)*ctx.params['geometry']['fraction_margin_em']
            proposals=[q for q in layout_boxes(ctx,'display_formula','inline_formula')
                       if all(box_contains_center(g,q) for g in group)]
            bars=[r for r in maths_rules(ctx) if geo.contains(b,r['bbox'],tol) or
                  any(geo.contains(q,r['bbox'],tol) for q in proposals)]
            # A rejected maths production rolls back before the same
            # group is offered to the ordinary text fallback.
            with ctx.scope(group+bars):
                formula=optional(ctx,mathml_expression)
                out.append(formula if formula is not None else text(ctx))
        start=end
    return out



## @brief Compact ordinary text owns its glyph IDs; decorated text has explicit children.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Semantic text node with its owned physical IDs and optional children.
def text(ctx):
    """Compact ordinary text owns its glyph IDs; decorated text has explicit children."""
    items=ctx.available('glyphs')
    if not items:
        raise NoMatch()
    d=items[0].get('dir',[1,0])
    if any(g.get('dir',[1,0])!=d for g in items):
        d=[1,0]
    items.sort(key=lambda g:g['origin'][0]*d[0]+g['origin'][1]*d[1])
    value=plain(ctx,items)
    children=[]; ordinary=[]
    if abs(d[0])>=abs(d[1]) and len(geo.baseline_rows(items,ctx.params['geometry']['baseline_tolerance']))>1:
        p=ctx.params; min_shift=p['scripts']['minimum_relative_baseline_displacement']
        for i,g in enumerate(items):
            if g['id'] in ctx.consumed:
                continue
            # A local script proposal needs a displaced adjoining glyph with
            # a genuine size/overlap contrast, not bitmap baseline jitter.
            near=[]; scale=geo.size([g])
            for q in items[i+1:]:
                if q['bbox'][0]>g['bbox'][2]+p['geometry']['script_gap_em']*scale:
                    break
                if q['id'] not in ctx.consumed and min_shift*scale<=abs(geo.baseline(q)-geo.baseline(g))<=p['geometry']['script_max_shift_em']*scale and geo.relative_difference(q.get('size',1),g.get('size',1))>=p['paragraph']['minimum_relative_font_size_difference']:
                    near.append(q)
            if near:
                # Include the contiguous displaced run, in the current text scope.
                group=[g]+near
                candidate=optional(ctx,lambda c:scoped(c,group,lambda q:text_element(q,decorated_only=True)))
                if candidate is not None:
                    children.append(candidate);continue
            ordinary.append(g);ctx.consume([g])
    else:
        ordinary=items;ctx.consume(items)
    result=node('text',children,items=ordinary,value=value)
    if any((g.get('label') or {}).get('style_corrected') for g in items):
        runs=[]
        for i,g in enumerate(items):
            style=(glyph_style(g,'bold',16),glyph_style(g,'italic',2))
            v=(' ' if i and word_gap(ctx,items[i-1],g) else '')+glyph_value(g)
            if runs and (runs[-1]['bold'],runs[-1]['italic'])==style:
                runs[-1]['text']+=v
            else:
                runs.append(dict(text=v,bold=style[0],italic=style[1]))
        result['style_runs']=runs
    return result



## @brief Recognize text within the current line while respecting formula and URL ownership.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param decorated_only Restrict recognition to decorated text elements.
# @return Recognized text element or ordinary grammatical rejection.
def text_element(ctx,decorated_only=False):
    if decorated_only:
        return decorated_expression(ctx)
    if len(ctx.available('glyphs'))==1:
        return alternative(ctx,url,ordinary_glyph)
    return alternative(ctx,url,decorated_expression,ordinary_glyph)


## @brief Consume a complete lexical URL candidate; never reparse its syntax.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def url(ctx):
    """Consume a complete lexical URL candidate; never reparse its syntax."""
    items=ctx.available('glyphs')
    # URI recognition was performed by the physical preprocessor; this
    # production only checks complete membership and consumes its IDs.
    ids={g['id'] for g in items}
    if not ids:
        raise NoMatch()
    index=url_candidates(ctx)
    q=next((q for g in items for q in index.get(g['id'],[]) if set(q['glyph_ids'])==ids
            and len(q['glyph_ids'])==len(items)),None)
    if q is None:
        raise NoMatch()
    members=[ctx.objects[k] for k in q['glyph_ids']]
    ctx.consume(members)
    return node('url',items=members,value=q['value'],href=q['href'],link_ids=q.get('link_ids',[]))




## @brief TABLE proposes a leading region; cells are disjoint before parsing. Text alignment network
#   inspired by Camelot and logical rows by Nurminen.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @return Recognized semantic node; a failed production may raise NoMatch.
def table(ctx,rows=None,normal=None):
    """TABLE proposes a leading region; cells are disjoint before parsing.
    Text alignment network inspired by Camelot and logical rows by Nurminen.
    """
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    if not rows or ctx.page.get('raster_bbox'):
        raise NoMatch()
    # Give positively identified Boolean grids a semantic TABLE node
    # before offering more general table or mathematical alternatives.
    if recognised:=optional(ctx,lambda c:bracketed_truth_table(c,table_row,rows[0])):
        return recognised
    if recognised:=optional(ctx,lambda c:profiled_table(c,rows,table_row,caption)):
        return recognised
    if len(rows)<2:
        raise NoMatch()
    title_rows=[]
    if re.match(r'^Table\s+\w',plain(ctx,rows[0]),re.I):
        title_rows=[rows[0]]
        normal_title=normal_spacing(rows,geo.size(rows[0]),ctx.params['geometry'])
        for r in rows[1:]:
            if len(row_runs(ctx,r))>1 or row_baseline(r)-row_baseline(title_rows[-1])>normal_title*ctx.params['geometry']['paragraph_spacing_ratio']:
                break
            if row_font(r)!=row_font(title_rows[0]):
                break
            title_rows.append(r)
        rows=rows[len(title_rows):]
    if len(rows)<2:
        raise NoMatch()
    plans,rules,band=masked_table_grid(ctx,rows)
    if not plans:
        plans,rules,band=table_rules(ctx,rows)
    ruled=bool(plans)
    if not plans:
        if not band:
            raise NoMatch()
        hint=next((b for b in layout_boxes(ctx,'table') if all(box_contains_center(g,b) for g in band[0])),None)
        if hint:
            bounded=[]
            for r in band:
                if not all(box_contains_center(g,hint) for g in r):
                    break
                bounded.append(r)
            if len(bounded)>=2:
                band=bounded
        plans,band=table_text_plan(ctx,band,normal,bool(rules or title_rows or hint))
        if not plans:
            raise NoMatch()
        if not rules:
            with ctx.scope(list_flat(band)):
                if matrix_parts(ctx) is not None:
                    raise NoMatch()
    box=geo.bounds(list_flat(band)+rules)
    rule_ids={g['id'] for g in rules}
    # Graphics that are not table rules are obstacles, not table content.
    if any(g['id'] not in rule_ids and g['id'] not in ctx.page.get('shared_table_rule_ids',[]) and geo.overlap(box,g['bbox'],0)>0
           and geo.overlap(box,g['bbox'],1)>0 for g in ctx.available('images')+ctx.available('paths')
           if not (g['kind']=='paths' and (g['bbox'][2]-g['bbox'][0]<=geo.size(band[0])
                                          or g['bbox'][3]-g['bbox'][1]<=geo.size(band[0])))):
        raise NoMatch()
    items=list_flat(title_rows+band)+rules
    with ctx.scope(items):
        title=scoped(ctx,list_flat(title_rows),table_title) if title_rows else None
        ctx.consume(rules)
        out=[]
        for cells,positions in zip(plans,table_positions(plans,ruled)):
            with ctx.scope(list_flat([gs for gs,_ in cells])):
                out.append(table_row(ctx,cells,positions))
        if ctx.available():
            raise NoMatch()
    following=[r for r in rows if all(g['id'] not in ctx.consumed for g in r)]
    from table_profiles import truth_table_evidence
    truth=truth_table_evidence([[gs for gs,_ in cells] for cells in plans])
    return node('table',[title,*out,table_caption(ctx,following,box,parse_caption=caption)],
                items=rules,**({'table_kind':'truth_table'} if truth else {}))



## @brief Recognize the title of an already scoped table.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def table_title(ctx):
    return node('table_title',one_or_more(ctx,paragraph))



## @brief Recognize every disjoint cell of a physical row using the assigned grid positions.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param cells Physical glyph groups for each cell in the current row.
# @param positions Grid coordinates and spans of the row's cells.
# @return Recognized semantic node; a failed production may raise NoMatch.
def table_row(ctx,cells,positions):
    children=[]
    for (gs,box),position in zip(cells,positions):
        with ctx.scope(gs):
            children.append(table_cell(ctx,box,**position))
    return node('table_row',children)



## @brief Parse one cell's contents in its inherited scope and retain its position.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param box Bounding rectangle in the current displayed coordinate system.
# @param position Grid cell row, column and span metadata.
# @return Recognized semantic node; a failed production may raise NoMatch.
def table_cell(ctx,box=None,**position):
    # Same block/paragraph production, but wholly within a single cell.
    children=[]
    while ctx.available():
        rows=block_rows(ctx,ctx.available('glyphs'))
        children.append(attempt(ctx,lambda c:block(c,rows,previous=children)))
    return node('table_cell',children,**position,**({'bbox':box} if box else {}))



## @brief FIGURE recognises a leading graphic band, then owns its caption.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @return Recognized semantic node; a failed production may raise NoMatch.
def figure(ctx,rows=None,normal=None):
    """FIGURE recognises a leading graphic band, then owns its caption."""
    if ctx.page.get('raster_bbox'):
        raise NoMatch()
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    gs=list_flat(rows); s=geo.size(gs); p=ctx.params['geometry']
    factor=ctx.params['grouping']['gap_multiplier']
    margin=factor*max(s,normal or s)
    first={g['id'] for g in rows[0]} if rows else set()
    reserved={k for q in ctx.page.get('table_profiles',[]) if q['rows']
              and not first.intersection(q['glyph_ids'])
              and set(q['glyph_ids']+q['rule_ids'])<=ctx.scope_ids-ctx.consumed
              for k in q['rule_ids']}
    # A compound PDF path can hold rules from multiple independent tables.
    # Its union envelope is not a native figure; leave its original ID to
    # the enclosing column rather than claiming unrelated prose.
    reserved.update(ctx.page.get('shared_table_rule_ids',[]))
    # The physical preprocessor has already associated isolated top labels
    # with an uncaptioned vector diagram. Accept the complete candidate only
    # when its leading glyph row is reached and every ID is still available.
    # Pending members are reserved from the older native-band fallback.
    available=ctx.scope_ids-ctx.consumed
    for q in ctx.page.get('recognition_candidates',{}).get('figure',[]):
        glyph_ids=set(q.get('glyph_ids',[]))
        graphic_ids=set(q.get('graphic_ids',[]))
        members=glyph_ids|graphic_ids
        if not glyph_ids or not graphic_ids or not members<=available or graphic_ids&reserved:
            continue
        if first and first<=glyph_ids:
            left,_,right,_=display_bounds(ctx,[ctx.objects[k] for k in ctx.scope_order])
            with ctx.scope([ctx.objects[k] for k in members]):
                picture=image(ctx,left,right,q['bbox'])
            return node('figure',[picture])
        reserved.update(graphic_ids)
    graphics=[g for g in ctx.available('images')+ctx.available('paths') if g['id'] not in reserved]
    candidates=[g for g in graphics if g['bbox'][2]-g['bbox'][0]>p['figure_min_width_em']*s
                    and g['bbox'][3]-g['bbox'][1]>p['figure_min_height_em']*s]
    # V4 may recognise a chart composed entirely of small vector strokes.
    # Accept only graphics within this column, not a page-wide background
    # or a table that V4 itself identifies. Native geometry remains fallback.
    visuals=figure_proposals(ctx)
    separated=separate_guided_figure(ctx,rows,visuals,graphics,margin,image,caption)
    if separated is not None:
        return separated
    detector=ctx.params['layout_detector']
    guided=None
    for b in sorted(visuals,key=lambda b:(b[1],b[0])):
        native=[g for g in graphics if visible_ink(g) and box_contains_center(g,b)
                and (coverage(g['bbox'],b)>=detector['native_graphic_coverage'] or g['bbox'][0]==g['bbox'][2] or g['bbox'][1]==g['bbox'][3])]
        if native and (not rows or b[1]<=geo.bounds(rows[0])[3]+margin):
            guided=b
            # Occurrence IDs are unique; dictionary membership repeatedly
            # compares large vector path payloads on densely plotted charts.
            candidate_ids={g['id'] for g in candidates}
            candidates.extend(g for g in native if g['id'] not in candidate_ids)
            break
    if not candidates:
        raise NoMatch()
    seed=min(candidates,key=lambda g:(g['bbox'][1],g['bbox'][0]))
    if guided is not None and not box_contains_center(seed,guided):
        guided=None
    if guided is None and any(coverage(seed['bbox'],t)>detector['table_formula_veto_coverage'] for t in layout_boxes(ctx,'table','display_formula','inline_formula')):
        raise NoMatch()
    if rows and seed['bbox'][1]>geo.bounds(rows[0])[3]+margin:
        raise NoMatch()
    guided_caption=None
    # Caption text inside a detected enclosing physical graphic is an
    # internal label, not the external caption of the complete figure.
    entity_body=None
    if guided is not None:
        ids={g['id'] for g in graphics}
        entities=[q['bbox'] for q in ctx.page.get('native_figure_entities',[])
                  if ids.intersection(q['native_ids']) and coverage(guided,q['bbox'])>=.99]
        if entities:
            entity_body=max(entities,key=lambda b:(b[2]-b[0])*(b[3]-b[1]))
        caption_body=entity_body or guided
        caps=[c for c in layout_boxes(ctx,'figure_title')
              if -detector['caption_above_tolerance']*ctx.page['height']<=c[1]-caption_body[3]<=detector['caption_max_gap']*ctx.page['height']
              and geo.overlap(c,caption_body,0)>=detector['caption_horizontal_overlap']*min(c[2]-c[0],caption_body[2]-caption_body[0])
              and coverage(c,caption_body)<detector['caption_max_internal_overlap']]
        if caps:
            guided_caption=min(caps,key=lambda c:abs(c[1]-caption_body[3]))
    cap=next((i for i,r in enumerate(rows) if (caption_start(ctx,r) or
              guided_caption is not None and any(box_contains_center(g,guided_caption) for g in r))
              and geo.bounds(r)[1]>=seed['bbox'][1]
              and (entity_body is None or coverage(geo.bounds(r),entity_body)<.5)),None)
    if cap is not None:
        limit=geo.bounds(rows[cap])[1]
        candidates=[g for g in candidates if g['bbox'][3]<=limit]
        if not candidates or limit-max(g['bbox'][3] for g in candidates)>margin:
            cap=None
    if cap is None:
        obstacles=[b for r in rows for b in [geo.bounds(r)] if len(row_runs(ctx,r))==1
                   and b[2]-b[0]>=seed['bbox'][2]-seed['bbox'][0]
                   and not any(geo.overlap(b,g['bbox'],1)>0 for g in candidates)]
        group=geo.region_proposal(seed,candidates,obstacles,margin,factor)
        box=geo.bounds(group)
        inside=[r for r in rows if geo.contains(box,geo.bounds(r))]
        # A leading frame with positive table evidence is an obstacle for
        # FIGURE even when preceding prose has not yet been consumed.
        if seed['kind']=='paths' and len(inside)>1:
            grid,frame,band=table_rules(ctx,inside)
            if grid or frame and table_text_plan(ctx,band,normal,True)[0]:
                raise NoMatch()
    else:
        # A caption anchors the full graphic band; stop at a genuine
        # preceding gap rather than cutting distant components by line count.
        group=geo.expand(seed,candidates,factor)
        if geo.gap(geo.bounds(group),geo.bounds(rows[cap]),1)>margin:
            raise NoMatch()
        # Include disconnected components at the same vertical band.
        b=geo.bounds(group)
        group=[g for g in candidates if geo.gap(b,g['bbox'],1)<=margin]
    if guided is not None:
        # Keep the native group and include disconnected V4 panel strokes
        # within the same visual envelope; never cross the caption boundary.
        limit=geo.bounds(rows[cap])[1] if cap is not None else guided[3]
        ids={g['id'] for g in group}
        group.extend(g for g in graphics if g['id'] not in ids and visible_ink(g)
                     and box_contains_center(g,guided) and g['bbox'][3]<=limit
                     and coverage(g['bbox'],guided)>=detector['native_graphic_coverage'])
    # Physical extraction has already identified contained raster constituents.
    # Consume all in-scope members of any such entity in the same figure.
    ids={g['id'] for g in group}
    for entity in ctx.page.get('native_figure_entities',[]):
        if ids.intersection(entity['native_ids']):
            group.extend(g for g in graphics if g['id'] in entity['native_ids'] and g['id'] not in ids)
            ids.update(entity['native_ids'])
    b=geo.bounds(group)
    if rows and geo.bounds(rows[0])[3]<b[1] and geo.bounds(rows[0])[2]-geo.bounds(rows[0])[0]>b[2]-b[0]:
        raise NoMatch()
    limit=geo.bounds(rows[cap])[1] if cap is not None else b[3]+margin
    # Small strokes and labels belong to the same geometric band, not to the
    # adjacent caption or another column.
    group_ids={g['id'] for g in group}
    group=[g for g in graphics if g['id'] in group_ids or
           b[1]-margin<=g['bbox'][1] and g['bbox'][3]<=limit and
           geo.gap(b,g['bbox'],1)<=margin and
           (geo.overlap(b,g['bbox'],1)>0 or geo.gap(b,g['bbox'],0)<=margin)]
    b=geo.bounds(group)
    obstacles=layout_boxes(ctx,'text','paragraph_title','doc_title','header','footer','footnote','reference_content','table')
    label_glyphs=[g for r in (rows[:cap] if cap is not None else rows) for g in r
                  if (guided is None or box_contains_center(g,guided) or
                      not any(box_contains_center(g,o) for o in obstacles))
                  and g['bbox'][3]<=limit and (geo.overlap(b,g['bbox'],1)>0 or
                     cap is not None and geo.gap(b,g['bbox'],1)<=margin)]
    # Extend complete, isolated external label runs using the same bounded
    # region proposal as graphics. Never expand through ordinary body text.
    if cap is None and label_glyphs:
        # Figure labels are not fractions of the surrounding drawing.
        # Keep the row proposal in the labels' own scope; thousands of
        # chart grid lines must not become recursive fraction candidates.
        if 'layout_proposals' in ctx.page:
            with ctx.scope(label_glyphs):
                inner=[r for r in block_rows(ctx,label_glyphs) for r in row_runs(ctx,r)]
        else:
            inner=[r for r in block_rows(ctx,label_glyphs) for r in row_runs(ctx,r)]
        selected={g['id'] for g in label_glyphs}
        proposals=[];obstacles=[]
        for r in rows:
            q=geo.bounds(r)
            if geo.overlap(b,q,1)>0 or q[3]>limit or geo.gap(b,q,1)>margin:
                continue
            for run in row_runs(ctx,r):
                box=geo.bounds(run)
                if (geo.contains([b[0]-margin,b[1]-margin,b[2]+margin,limit],box)
                        and geo.overlap(b,box,0)>0
                        and all(glyph_value(g)!='�' for g in run)
                        and box[2]-box[0]<=p['heading_relative_line_length']*(b[2]-b[0])
                        and not any(g['id'] in selected for g in run)):
                    proposals.append(dict(id=len(proposals),bbox=box,run=run))
                else:
                    obstacles.append(box)
        # Grow only from established label typography. Adjacent stacked
        # runs and repeated aligned labels stay together, not half a label.
        associated=[q for q in proposals if any(figure_same_style(q['run'],r,ctx.params)
                    and geo.overlap(q['bbox'],geo.bounds(r),0)>0 for r in inner)]
        while True:
            remaining=[q for q in proposals if q not in associated]
            added=[q for q in remaining if any(figure_same_style(q['run'],r['run'],ctx.params)
                    and (geo.overlap(q['bbox'],r['bbox'],0)>0
                         and geo.gap(q['bbox'],r['bbox'],1)<=geo.size(q['run'])
                         or geo.overlap(q['bbox'],r['bbox'],1)>0
                         and plain(ctx,q['run'])==plain(ctx,r['run'])) for r in associated)]
            if not added:
                break
            associated.extend(added)
        obstacles.extend(q['bbox'] for q in proposals if q not in associated)
        seed=dict(id=-1,bbox=b)
        grown=geo.region_proposal(seed,[seed,*associated],obstacles,margin,factor)
        label_glyphs+=list_flat([q['run'] for q in grown if q['id']!=-1])
    # If the figure boundary intersects a label, keep the whole connected
    # run rather than slicing off its first or last letters. Restrict this
    # expansion to the existing vertical band and the current column scope.
    selected={g['id']:g for g in label_glyphs}
    for r in (rows[:cap] if cap is not None else rows):
        for run in row_runs(ctx,r):
            if any(g['id'] in selected for g in run) and geo.bounds(run)[3]<=limit:
                selected.update((g['id'],g) for g in run)
    label_glyphs=builtins.list(selected.values())
    # One image owns every graphical object and associated label, including
    # panel markers and rotated text. Do not partition the original artwork.
    # The immutable parent scope supplies the horizontal limits, even if
    # earlier blocks have already consumed some of its objects.
    left,_,right,_=display_bounds(ctx,[ctx.objects[k] for k in ctx.scope_order])
    with ctx.scope(group+label_glyphs):
        picture=image(ctx,left,right,guided)
    cap_node=None
    if cap is not None:
        caption_rows=rows[cap:]
        if guided_caption is not None and any(box_contains_center(g,guided_caption) for g in caption_rows[0]):
            selected=[[g for g in r if g['id'] not in ctx.consumed and box_contains_center(g,guided_caption)]
                      for r in caption_rows]
            selected=[r for r in selected if r]
            if selected:
                with ctx.scope(list_flat(selected)):
                    cap_node=caption(ctx,selected)
                return node('figure',[picture,cap_node])
        # A subsequent large gap, subsequent caption or a differently
        # styled new paragraph can delimit the caption, never its length.
        end=1; first=caption_rows[0]
        spacing=normal_spacing(caption_rows,geo.size(first),p)
        for prev,r in zip(caption_rows,caption_rows[1:]):
            gap=row_baseline(r)-row_baseline(prev)
            if caption_start(ctx,r) or gap>factor*spacing or (gap>spacing*p['paragraph_spacing_ratio'] and row_font(r)!=row_font(first)):
                break
            end+=1
        with ctx.scope(list_flat(caption_rows[:end])):
            cap_node=caption(ctx,caption_rows[:end],spacing)
    return node('figure',[picture,cap_node])



## @brief Recognize image evidence in the assigned figure scope without claiming unrelated text.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param left Left boundary, delimiter or starting coordinate of the scoped object.
# @param right Right boundary, delimiter or ending coordinate of the scoped object.
# @param guided Optional detector or native region evidence for the figure.
# @return Recognized semantic node; a failed production may raise NoMatch.
def image(ctx,left,right,guided=None):
    if not (ctx.available('images') or ctx.available('paths')):
        raise NoMatch()
    items=ctx.available()
    ctx.consume(items)
    x,y,X,Y=geo.bounds(items)
    if 'layout_proposals' in ctx.page:
        # Tight native ownership plus the corresponding detected envelope.
        # A neural rectangle cannot claim a physical ID outside this scope.
        parent_left,parent_right=left,right
        left,right=max(left,x),min(right,X)
        if guided is not None and coverage([x,y,X,Y],guided)>=ctx.params['layout_detector']['native_graphic_coverage']:
            left=max(parent_left,min(left,guided[0]))
            right=min(parent_right,max(right,guided[2]))
            y=min(y,guided[1]); Y=max(Y,guided[3])
        # Ensure nondegenerate crops, bounded by the logical viewport.
        left=max(0,left); right=min(ctx.page['width'],right)
        y=max(0,y);Y=min(ctx.page['height'],Y)
    dx,dy=ctx.page.get('offset',(0,0))
    return node('image',items=items,bbox=[left,y,right,Y],scene_crop=[left+dx,y+dy,right+dx,Y+dy])



## @brief Recognize the shared caption production for tables and figures.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @return Recognized semantic node; a failed production may raise NoMatch.
def caption(ctx,rows=None,normal=None):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    children=[]
    while rows:
        children.append(paragraph(ctx,rows,normal))
        rows=[r for r in rows if r[0]['id'] not in ctx.consumed]
    if not children:
        raise NoMatch()
    return node('caption',children)



## @brief Recognize a list or footnote marker only when its contextual conditions are present.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param footnote Whether the marker belongs to the footnote grammar.
# @return Recognized semantic node; a failed production may raise NoMatch.
def item_marker(ctx,footnote=False):
    rows=block_rows(ctx,ctx.available('glyphs'))
    if not rows:
        raise NoMatch()
    r=rows[0]
    profile=line_evidence(ctx,r)
    evidence=profile.get('footnote_marker_evidence' if footnote else 'item_marker_evidence') if profile else None
    match=evidence or marker_match(ctx,r,footnote)
    if not match:
        raise NoMatch()
    n=match['end'] if isinstance(match,dict) else match.end(); gs=[]; k=0
    for i,g in enumerate(r):
        if i and word_gap(ctx,r[i-1],g):
            k+=1
        if k>=n:
            break
        gs.append(g); k+=len(glyph_value(g))
    ctx.consume(gs)
    return node('footnote_marker' if footnote else 'item_marker',items=gs,value=plain(ctx,gs))



## @brief Recognize a marker and its following grammatical blocks as one item.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @param footnote Whether the marker belongs to the footnote grammar.
# @return Recognized semantic node; a failed production may raise NoMatch.
def list_item(ctx,rows=None,normal=None,footnote=False):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    extent=item_rows(ctx,rows,normal,footnote)
    items=list_flat(extent); box=geo.bounds(items)
    paths=[g for g in maths_rules(ctx) if geo.contains(box,g['bbox'],geo.size(items)*ctx.params['geometry']['fraction_margin_em']) and mathematical_rule(ctx,g,items,geo.size(items))]
    with ctx.scope(items+paths):
        marker=footnote_marker(ctx) if footnote else item_marker(ctx)
        content=one_or_more(ctx,block)
        if ctx.available():
            raise NoMatch()
    return node('footnote' if footnote else 'list_item',[marker,*content])



## @brief Recognize a sequence of list items within the current layout scope.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @return Recognized semantic node; a failed production may raise NoMatch.
def list(ctx,rows=None,normal=None):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    extent=item_rows(ctx,rows,normal)
    first=plain(ctx,rows[0])
    # Bullet is positive evidence. Numbered/lettered prose needs a hanging
    # continuation or another aligned marked item at the next boundary.
    if not re.match(r'^[•◦▪‣●○–—*†‡§¶-]',first) and len(extent)==1 and (
            len(rows)<2 or not marker_match(ctx,rows[1]) or
            abs(geo.bounds(rows[0])[0]-geo.bounds(rows[1])[0])>geo.size(rows[0])*ctx.params['geometry']['indent_em']):
        raise NoMatch()
    out=[]
    while rows and marker_match(ctx,rows[0]):
        item=optional(ctx,lambda c:list_item(c,rows,normal))
        if item is None:
            break
        out.append(item)
        rows=[[g for g in r if g['id'] not in ctx.consumed] for r in rows]
        rows=[r for r in rows if r]
    if not out:
        raise NoMatch()
    return node('list',out)



## @brief Recognize the marker of a scoped footnote.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Semantic footnote marker node.
def footnote_marker(ctx):
    return item_marker(ctx,footnote=True)



## @brief Recognize a complete footnote, not ordinary body prose.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @return Recognized semantic footnote with marker and scoped content.
def footnote(ctx,rows=None,normal=None):
    return list_item(ctx,rows,normal,footnote=True)



## @brief Recognize the scoped footnote group at the end of a logical page.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param groups Grouped physical operand, script or content records.
# @return Recognized semantic node; a failed production may raise NoMatch.
def footnote_section(ctx,groups):
    out=[]
    for items in groups:
        with ctx.scope(items):
            out.extend(one_or_more(ctx,footnote))
            if ctx.available():
                raise NoMatch()
    if not out:
        raise NoMatch()
    return node('footnote_section',out)



## @brief A standalone horizontal divider in the enclosing block scope.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param previous Previously accepted sibling semantic nodes, used as context.
# @return Recognized semantic node; a failed production may raise NoMatch.
def block_separator(ctx,previous=()):
    """A standalone horizontal divider in the enclosing block scope."""
    gs=ctx.available('glyphs')
    # A residual stroke beside already parsed text/math is not suddenly a
    # standalone separator just because its glyphs were consumed.
    evidence=[g for g in ctx.objects.values() if g['id'] in ctx.scope_ids and g['kind']=='glyphs']
    s=geo.size(evidence); top=min((g['bbox'][1] for g in gs),default=float('inf'))
    for g in sorted(ctx.available('paths'),key=lambda g:g['bbox'][1]):
        b=g['bbox']
        if (b[1]<=top and rule_like(ctx,g,s)
                and not any(inside_maths(n,b) for n in previous)
                and not any(geo.overlap(b,q['bbox'],0)>0 and geo.gap(b,q['bbox'],1)<=max(s,geo.size([q])) for q in evidence)):
            ctx.consume([g])
            return node('separator',items=[g])
    raise NoMatch()



## @brief Consume physical rules as boundary clues, not semantic nodes.
# @details Recognition is scoped by the grammar; commit only the physical IDs belonging to the accepted
#   production.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rules Eligible physical rules in the same local scope.
# @return Separator node or ordinary grammatical rejection.
def horizontal_separator(ctx,rules):
    """Consume physical rules as boundary clues, not semantic nodes.

    A physical vertical-gap clue consumes nothing. Physical rules are owned
    once by PAGE, not by a neighbouring column or a separate node.
    """
    with ctx.production():
        ctx.consume(rules)
        return rules

# Compatibility for previous callers of the page boundary production.
separator=horizontal_separator
