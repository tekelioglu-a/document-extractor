"""Document layout recognition helpers (no grammatical productions)."""
import re
import geometry as geo
from parser_context import NoMatch
from emitter import node
from physical_profiles import glyph_value,horizontal, list_flat, row_baseline, normal_spacing
from physical_profiles import plain, rule_candidate, visible_ink, centre, page_runs, rule_like, block_rows, paragraph_extent, layout_boxes, box_contains_center, marker_match
from table_profiles import table_rules




from parser_helpers import scoped, display_bounds, page_number_value
from parser_maths import matrix_parts,neural_math
from parser_mathml import mathematical_rule
## @brief Isolated outer text band, separator, evidence, recurrence keys.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param top Whether to inspect the top margin rather than the bottom margin.
# @return Tuple of the computed values in the order established by the implementation.
def margin_observation(ctx,top):
    """Isolated outer text band, separator, evidence, recurrence keys.

    No physical IDs are claimed. Compare actual Unicode when known and
    font/glyph IDs otherwise; unknown letters are not equal question marks.
    """
    items=[g for g in ctx.available() if visible_ink(g) or
           g['kind']=='glyphs' and not g.get('type')==3]
    gs=[g for g in items if g['kind']=='glyphs' and horizontal(g) and
        g['bbox'][2]>0 and g['bbox'][0]<ctx.page['width'] and
        g['bbox'][3]>0 and g['bbox'][1]<ctx.page['height']]
    rows=geo.baseline_rows(gs,ctx.params['geometry']['baseline_tolerance'])
    if len(rows)<2:
        return [],[],False,[]
    s=geo.size(gs); h,w=ctx.page['height'],ctx.page['width']
    p=ctx.params['geometry']
    if not top:
        rows.reverse()
    r=rows.pop(0)
    # Adjacent type-3 glyphs and differing fonts can share the same
    # visible line without having exactly the same trace baseline.
    while rows and geo.overlap(geo.bounds(r),geo.bounds(rows[0]),1)>0 and abs(geo.baseline(r[0])-geo.baseline(rows[0][0]))<=max(s,geo.size(r),geo.size(rows[0]))*p['margin_band_em']:
        r.extend(rows.pop(0))
    if not rows:
        return [],[],False,[]
    r.sort(key=lambda g:g['bbox'][0])
    b=geo.bounds(r); inner=geo.bounds(rows[0]); local=max(s,geo.size(rows[0]),geo.size(r))
    gap=inner[1]-b[3] if top else b[1]-inner[3]
    if gap<p['margin_gap_em']*local or (b[3]>h*p['margin_fraction'] if top else b[1]<h*(1-p['margin_fraction'])):
        return [],[],False,[]
    lo,hi=(b[3],inner[1]) if top else (inner[3],b[1])
    rules=[g for g in items if rule_like(ctx,g,local) and lo<=g['bbox'][1]<=g['bbox'][3]<=hi and geo.overlap(g['bbox'],b,0)>0]
    if any(mathematical_rule(ctx,g,gs,local) for g in rules):
        return [],[],False,[]
    # A figure label is not page furniture; a genuine thin separator is.
    if any(g['kind']!='glyphs' and visible_ink(g) and g not in rules and
           geo.gap(g['bbox'],b,1)<s and geo.overlap(g['bbox'],b,0)>0 for g in items):
        return [],[],False,[]
    runs=geo.split_runs(r,p['margin_run_gap_em'])
    values=[plain(ctx,run).strip() for run in runs]
    sparse=sum(geo.bounds(run)[2]-geo.bounds(run)[0] for run in runs)<w*p['margin_sparse_fraction']
    number=(sparse and any(page_number_value(v) for v in values)) or any(re.search(r'(?:^\d+(?:[–-]\d+)?\s*\||\|\s*\d+$)',v) for v in values)
    distinct=geo.size(r)<geo.size(rows[0])*(1-ctx.params['paragraph']['minimum_relative_font_size_difference'])
    # Positive single-sheet evidence: number, isolating rule, widely
    # separated sparse fields, or clearly smaller isolated sparse text.
    strong=bool(number or rules or sparse and (len(runs)>1 or distinct) and
                gap>=p['margin_strong_gap_em']*local)
    y=round((b[1]+b[3])/(2*h)*p['margin_position_bins'])
    keys=[]
    for run,value in zip(runs,values):
        tokens=tuple('#' if (g.get('unicode') or '').isdecimal() else
                     g['unicode'].casefold() if g.get('unicode') else
                     (g.get('font_xref'),g.get('glyph_id')) for g in run)
        if len(tokens)>=4:
            keys.append((top,y,tokens))
            keys.extend((top,y,tokens[i:i+12]) for i in range(len(tokens)-11))
        elif page_number_value(value):
            keys.append((top,y,'number'))
    # An isolated short unknown field in a recurrent pagination position
    # is role evidence, never a proposed Unicode identity.
    if sparse and (not top) and len(r)<=p['margin_short_glyphs']:
        keys.append((top,y,'short',round((b[0]+b[2])/(2*w)*p['margin_position_bins'])))
    if gap<p['margin_strong_gap_em']*local and not (sparse and distinct):
        keys=[]
    return r,rules,strong,keys



## @brief Obtain the candidate header or footer from positive page-margin evidence.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param top Whether to inspect the top margin rather than the bottom margin.
# @return Tuple of the computed values in the order established by the implementation.
def margin_candidate(ctx,top):
    items,rules,strong,keys=margin_observation(ctx,top)
    reserved={k for q in ctx.page.get('table_profiles',[]) if q['rows'] for k in q['glyph_ids']}
    if any(g['id'] in reserved for g in items):
        return [],[]
    table_rules={k for q in ctx.page.get('table_profiles',[]) if q['rows'] for k in q['rule_ids']}
    if strong or any(getattr(ctx,'margin_support',{}).get(k,0)>=2 for k in keys):
        return items,[g for g in rules if g['id'] not in table_rules]
    return [],[]



## @brief Claim a confirmed margin band and invoke its text production.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param name Name or identifier used for the requested lookup.
# @param items Physical records in the current inherited scope.
# @param parse_text Callback for recognizing scoped text.
# @return Recognized semantic header or footer node.
def claim_margin(ctx,name,items,parse_text):
    if not items:
        return None
    with ctx.production():
        children=[]
        for run in geo.split_runs(items,ctx.params['geometry']['margin_run_gap_em']):
            value=plain(ctx,run)
            with ctx.scope(run):
                if page_number_value(value):
                    ctx.consume(run)
                    children.append(node('page_number',items=run,value=value))
                else:
                    children.extend(parse_text(ctx))
        return node(name,children,bbox=display_bounds(ctx,items))



## @brief Look ahead for a column-local note section, without ownership.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param body Body-region recognition context.
# @return Tuple of the computed values in the order established by the implementation.
def footnote_candidate(ctx,body):
    """Look ahead for a column-local note section, without ownership."""
    runs=page_runs(ctx,body)
    s=geo.size([g for g in body if g['kind']=='glyphs' and horizontal(g)])
    h=ctx.page['height']
    p=ctx.params['geometry']; factor=ctx.params['grouping']['gap_multiplier']
    # Local footnote rules: a lower-page short horizontal bar followed by
    # smaller text aligned with its start, within the same column. Infer the
    # right edge from nearby normal body runs, not the whole page.
    notes=[]; bars=[]
    reserved={k for q in ctx.page.get('table_profiles',[]) if q['rows'] for k in q['glyph_ids']+q['rule_ids']}
    for bar in sorted((g for g in body if g['id'] not in reserved and rule_like(ctx,g,s)),key=lambda g:g['bbox'][1]):
        x,y,X,Y=bar['bbox']
        if y<h*p['footnote_start_fraction'] or X-x<p['separator_min_width_em']*s or Y-y>p['separator_max_height_em']*s:
            continue
        above=[r for r in runs if y-factor*s<=geo.bounds(r)[3]<=y and
               abs(geo.bounds(r)[0]-x)<=s and geo.size(r)>=s*(1-p['layout_margin_size_ratio'])]
        if not above:
            continue
        edge=max(geo.bounds(r)[2] for r in above)
        below=[r for r in runs if geo.bounds(r)[1]>=y and
               geo.bounds(r)[0]>=x-s and geo.bounds(r)[2]<=edge+s]
        below.sort(key=lambda r:geo.bounds(r)[1])
        if not below or geo.bounds(below[0])[1]-Y>factor*s or geo.size(below[0])>=s*(1-p['layout_margin_size_ratio']):
            continue
        # A normal-sized continuation in this same column invalidates the
        # candidate; scripts and short fragments do not by themselves do so.
        if any(geo.size(r)>=s*(1-p['layout_margin_size_ratio']) and
               geo.bounds(r)[2]-geo.bounds(r)[0]>edge-x-s for r in below):
            continue
        if mathematical_rule(ctx,bar,[g for g in body if g['kind']=='glyphs'],s):
            continue
        selected=[g for g in body if g['kind']=='glyphs' and centre(g,1)>Y and
                  x-s<=centre(g,0)<=edge+s]
        if selected and not any(g['id'] in reserved for g in selected):
            internal=[g for g in body if g is not bar and g['id'] not in reserved and rule_candidate(g)
                      and geo.contains(geo.bounds(selected),g['bbox'])
                      and mathematical_rule(ctx,g,selected,geo.size(selected))]
            with ctx.scope(selected+internal):
                rows=block_rows(ctx,selected)
            start=next((i for i,r in enumerate(rows) if marker_match(ctx,r,footnote=True)),None)
            if start is not None:
                used={g['id'] for g in list_flat(notes)}
                group=[g for g in list_flat(rows[start:]) if g['id'] not in used]
                if group:
                    notes.append(group+[g for g in internal if g['id'] not in used and geo.contains(geo.bounds(group),g['bbox'])]);bars.append(bar)
    return notes,bars



## @brief Validate a physical plan in the leading grammar scope, then own it.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param parse_row Callback for recognizing a semantic table row.
# @param parse_caption Callback for recognizing the shared caption.
# @return Semantic table from the verified physical cell plan, or None when no plan fits.
def profiled_table(ctx,rows,parse_row=None,parse_caption=None):
    """Validate a physical plan in the leading grammar scope, then own it."""
    if parse_row is None:
        from parser import table_row,caption
        parse_row,parse_caption=table_row,caption
    first={g['id'] for g in rows[0]}
    for q in ctx.page.get('table_profiles',[]):
        if not q['rows']:
            continue
        glyphs=set(q['glyph_ids']); rules=set(q['rule_ids']); ids=glyphs|rules
        if not first<=glyphs or not ids<=ctx.scope_ids-ctx.consumed:
            continue
        # Scope is complete, disjoint, and at the leading edge; no physical
        # object may be reused by a sibling cell or by the figure production.
        actual=[k for r in q['rows'] for c in r for k in c['glyph_ids']]
        if len(actual)!=len(glyphs) or set(actual)!=glyphs or glyphs&rules:
            continue
        with ctx.scope([ctx.objects[k] for k in q['glyph_ids']]):
            if matrix_parts(ctx) is not None:
                continue
        with ctx.production(),ctx.scope([ctx.objects[k] for k in q['glyph_ids']+q['rule_ids']]):
            ctx.consume([ctx.objects[k] for k in q['rule_ids']])
            out=[]
            for r in q['rows']:
                cells=[([ctx.objects[k] for k in c['glyph_ids']],c['bbox']) for c in r]
                positions=[{k:c[k] for k in ('row','column','rowspan','colspan')} for c in r]
                with ctx.scope(list_flat([gs for gs,_ in cells])):
                    out.append(parse_row(ctx,cells,positions))
            if ctx.available():
                raise NoMatch()
        # Captions below confirmed tables are associated only with adjacent
        # remaining text. A V4 figure_title is evidence, not ownership.
        following=[r for r in rows if all(g['id'] not in ctx.consumed for g in r)]
        selected=[]
        if following:
            for candidate in q.get('caption_candidates',[]):
                b=candidate['bbox']
                if b[1]<q['bbox'][3] or not all(box_contains_center(g,b) for g in following[0]):
                    continue
                cap=[]
                for r in following:
                    if not all(box_contains_center(g,b) for g in r):
                        break
                    cap.append(r)
                if cap and (candidate['label']=='table_title' or re.match(r'^Table\s+\w',plain(ctx,cap[0]),re.I)
                            or q['method']=='mask_comparison' and candidate['label']=='figure_title'):
                    selected=cap
                    break
        cap_node=table_caption(ctx,following, q['bbox'],selected,parse_caption)
        from table_profiles import truth_table_evidence
        grid=[[[ctx.objects[k] for k in c['glyph_ids']] for c in r] for r in q['rows']]
        truth=truth_table_evidence(grid)
        return node('table',[*out,cap_node],items=[ctx.objects[k] for k in q['rule_ids']],
                    bbox=q['bbox'],table_profile_id=q['id'],**({'table_kind':'truth_table'} if truth else {}))
    return None



## @brief Select adjacent table caption evidence; use the shared production.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param following Next positive physical gap used to evaluate a boundary.
# @param box Bounding rectangle in the current displayed coordinate system.
# @param selected Caller-selected object or region in the current scope.
# @param parse_caption Callback for recognizing the shared caption.
# @return Recognized shared caption node or no caption.
def table_caption(ctx,following,box,selected=(),parse_caption=None):
    """Select adjacent table caption evidence; use the shared production."""
    selected=[*selected]
    rest=following[len(selected):]
    if rest and re.match(r'^(?:Notes?\s*:|Table\s+(?:\d+|[IVXLCDM]+)\b)',plain(ctx,rest[0]),re.I):
        previous=geo.bounds(selected[-1]) if selected else box
        b=geo.bounds(rest[0])
        if b[1]>=previous[3] and geo.overlap(previous,b,0)>0 and geo.gap(previous,b,1)<=ctx.params['grouping']['gap_multiplier']*geo.size(rest[0]):
            selected+=paragraph_extent(ctx,rest)
    return scoped(ctx,list_flat(selected),parse_caption) if selected else None



## @brief Suppress nested figure crops, retaining every physical occurrence.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param children Ordered child nodes or child elements.
# @return List of resulting values in the order established by the implementation.
def coalesce_contained_figures(children):
    """Suppress nested figure crops, retaining every physical occurrence."""
    figures=[f for f in children if f['type']=='figure']
    removed=set()
    ## @brief Measure the area of a rectangle.
    # @details Use physical evidence to assist the document grammar, without absorbing unrelated
    #   neighbouring content.
    # @param f Figure record whose bounds are measured.
    # @return Nonnegative rectangle area in squared page units.
    def area(f):
        x,y,X,Y=f['bbox']
        return (X-x)*(Y-y)
    ## @brief Collect physical ownership IDs from a semantic subtree.
    # @details Use physical evidence to assist the document grammar, without absorbing unrelated
    #   neighbouring content.
    # @param n Current tree node or local record under examination.
    # @return Physical IDs owned by the semantic subtree.
    def owned(n):
        return n.get('objects',[])+list_flat([owned(c) for c in n['children']])
    for outer in sorted(figures,key=area,reverse=True):
        if id(outer) in removed:
            continue
        picture=outer['children'][0]
        for inner in figures:
            if inner is outer or id(inner) in removed or area(inner)>area(outer):
                continue
            if geo.contains(picture['bbox'],inner['bbox']):
                picture.setdefault('objects',[]).extend(owned(inner))
                removed.add(id(inner))
    return [f for f in children if id(f) not in removed]



## @brief Disjoint side-by-side V4 panels must not become one native band.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param visuals Original scene elements used as displayed physical evidence.
# @param graphics Available drawing paths and image objects.
# @param margin Margin extent or tolerance in displayed page units.
# @param parse_image Callback recognizing the image child of a figure in its inherited scope.
# @param parse_caption Callback for recognizing the shared caption.
# @return Leading figure and remaining unrelated recognition evidence.
def separate_guided_figure(ctx,rows,visuals,graphics,margin,parse_image,parse_caption):
    """Disjoint side-by-side V4 panels must not become one native band."""
    for b in sorted(visuals,key=lambda b:(b[1],b[0])):
        if not any(geo.overlap(b,q,1)>0 and geo.gap(b,q,0)>0 for q in visuals if q is not b):
            continue
        if rows and b[1]>geo.bounds(rows[0])[3]+margin:
            break
        native=[g for g in graphics if visible_ink(g) and box_contains_center(g,b)]
        if not native:
            continue
        glyphs=[g for r in rows for g in r if box_contains_center(g,b)]
        # Caption is independently associated to this panel, never borrowed
        # from a neighbouring figure at the same height.
        caps=[c for c in layout_boxes(ctx,'figure_title') if 0<=c[1]-b[3]<=margin
              and geo.overlap(b,c,0)>=.35*min(b[2]-b[0],c[2]-c[0])]
        cap_node=None
        left,_,right,_=display_bounds(ctx,[ctx.objects[k] for k in ctx.scope_order])
        with ctx.scope(native+glyphs):
            picture=parse_image(ctx,left,right,b)
        if caps:
            cap=min(caps,key=lambda c:c[1]-b[3])
            selected=[[g for g in r if g['id'] not in ctx.consumed and box_contains_center(g,cap)] for r in rows]
            selected=[r for r in selected if r]
            if selected:
                with ctx.scope(list_flat(selected)):
                    cap_node=parse_caption(ctx,selected)
        return node('figure',[picture,cap_node])
    return None



## @brief Find the continuation lines belonging to a marked list or note item.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @param footnote Whether the marker belongs to the footnote grammar.
# @return Rows belonging to the current list item or footnote.
def item_rows(ctx,rows,normal,footnote=False):
    if not rows or not marker_match(ctx,rows[0],footnote):
        raise NoMatch()
    first=rows[0]; b=geo.bounds(first); s=geo.size(first)
    p=ctx.params['geometry']; spacing=normal or normal_spacing(rows,s,p)
    extent=[first]
    for i,(previous,r) in enumerate(zip(rows,rows[1:]),1):
        q=geo.bounds(r)
        formula=bool(neural_math(ctx,r))
        continuation=i+1<len(rows) and geo.bounds(rows[i+1])[0]>=b[0]+p['indent_em']*s and not marker_match(ctx,rows[i+1])
        if (footnote and marker_match(ctx,r,True)) or (not footnote and (
                (row_baseline(r)-row_baseline(previous)>spacing*p['paragraph_spacing_ratio'] and not (formula and continuation)) or
                q[0]<b[0]+p['indent_em']*s)):
            break
        extent.append(r)
    return extent



## @brief Own a physically fenced truth table as the document TABLE production.
# @details Use physical evidence to assist the document grammar, without absorbing unrelated neighbouring
#   content.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param parse_row Callback for recognizing a semantic table row.
# @param first_row Leading physical row that the candidate must own.
# @return Semantic truth-table node with delimiter information, or None if not qualified.
def bracketed_truth_table(ctx,parse_row,first_row=None):
    """Own a physically fenced truth table as the document TABLE production."""
    from table_profiles import truth_table_evidence,array_grid_rules
    parts=matrix_parts(ctx)
    if parts is None:
        return None
    left,right,grid=parts
    if not truth_table_evidence(grid):
        return None
    chains=(left[1] if left else [])+(right[1] if right else [])
    contents=chains+list_flat(list_flat(grid))
    ids={g['id'] for g in contents}
    if first_row and any(g['id'] not in ids and not glyph_value(g).isspace() for g in first_row):
        return None
    rule_plans=array_grid_rules(ctx,grid)
    rules=list({g['id']:g for g,_ in rule_plans}.values())
    with ctx.production():
        ctx.consume(chains+rules)
        rows=[]
        for i,row in enumerate(grid):
            cells=[(cell,geo.bounds(cell)) for cell in row]
            position=[dict(row=i+1,column=j+1,rowspan=1,colspan=1) for j in range(len(row))]
            with ctx.scope(list_flat([c for c,_ in cells])):
                rows.append(parse_row(ctx,cells,position))
        return node('table',rows,items=chains+rules,bbox=geo.bounds(contents+rules),
                    table_kind='truth_table',delimiters=[left[0] if left else None,right[0] if right else None],
                    grid_rules=[r for _,r in rule_plans])
