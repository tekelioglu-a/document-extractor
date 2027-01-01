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
from importlib import import_module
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



def first_row(ctx):
    rows=block_rows(ctx,ctx.available('glyphs'))
    if not rows:
        raise NoMatch()
    return rows[0]


def scoped(ctx, items, fn):
    with ctx.scope(items):
        return attempt(ctx,fn)


def glyph_node(ctx,g,kind='glyph'):
    terminal(ctx,g)
    return node(kind,items=[g],value=glyph_value(g))


def document(physical,params):
    """DOCUMENT: metadata followed by physical sheets, in document order."""
    sources=physical.get('pages')
    if not sources:
        raise ValueError('document requires at least one page')
    split,rasters=spread_document(sources,params)
    support=Counter()
    for source in sources:
        ctx=ParserContext(source,params)
        scopes,_=logical_scopes(ctx,split,rasters.get(source['number']))
        keys={key for scope in scopes for top in (True,False)
              for key in margin_observation(scope,top)[3]}
        support.update(keys)
    result=node('document',[metadata(physical)])
    number=1
    for source in sources:
        ctx=ParserContext(source,params)
        sheet=physical_page(ctx,split,number,rasters.get(source['number']),support)
        result['children'].append(sheet)
        number+=len(sheet['children'])
    return result


def physical_page(ctx,split,number,raster=None,support=None):
    """PHYSICAL_PAGE: one logical page, or two portrait pages left-to-right."""
    w,h=ctx.page['width'],ctx.page['height']
    physical_number=ctx.page['number']
    scopes,sheet_only=logical_scopes(ctx,split,raster)
    children=[]
    for child_ctx in scopes:
        child_ctx.margin_support=support or {}
        child_ctx.page=dict(child_ctx.page,number=number+len(children))
        child=finish_page(child_ctx,page(child_ctx),physical_number)
        offset=child_ctx.page.get('offset',0)
        def translate(n):
            if 'bbox' in n:
                b=n['bbox']
                n['bbox']=[b[0]+offset,b[1],b[2]+offset,b[3]]
            if 'typography' in n and n['typography']['bbox'] is not None:
                b=n['typography']['bbox']
                n['typography']['bbox']=[b[0]+offset,b[1],b[2]+offset,b[3]]
            for c in n['children']:
                translate(c)
        if offset:
            translate(child)
        children.append(child)
    # A scanned spread has one physical image shared by two viewports.
    # Its ID belongs to the sheet, never twice to sibling logical pages.
    sheet_items=[g for g in sheet_only if raster and g['id']==raster[0]['id']]
    sheet_only=[g for g in sheet_only if g not in sheet_items]
    unassigned=[g['id'] for g in sheet_only]+[k for c in children for k in c['unassigned']]
    return node('physical_page',children,items=sheet_items,number=physical_number,bbox=[0,0,w,h],
                physical_object_count=len(ctx.objects),unassigned=unassigned,
                unassigned_glyphs=[g['id'] for g in sheet_only if g['kind']=='glyphs']+
                    [k for c in children for k in c['unassigned_glyphs']],
                outside_layout=[g['id'] for g in sheet_only]+[k for c in children for k in c['outside_layout']])


def finish_page(ctx,p,physical_number):
    """Verify exact occurrence ownership of a completed PAGE production."""
    p['physical_number']=physical_number
    p['unassigned']=[g['id'] for g in ctx.available()]
    p['physical_object_count']=len(ctx.objects)
    p['unassigned_glyphs']=[g['id'] for g in ctx.available('glyphs')]
    def emitted(n):
        return set(n.get('objects',[])).union(*(emitted(c) for c in n['children']))
    if emitted(p)!=ctx.consumed:
        raise ValueError('Emitted IDs differ from committed physical IDs')
    return p


def metadata_field(key):
    name=key.lower().replace(' ','_')
    return {'authors':'author','institutions':'institution','publishers':'publisher',
            'datepublished':'publication_date','date_published':'publication_date',
            'categories':'category'}.get(name,name)


def metadata(physical):
    values={}
    for source in ('source_metadata','metadata'):
        for key,value in (physical.get(source) or {}).items():
            if value is None or value==[] or value=={} or isinstance(value,str) and not value.strip():
                continue
            values.setdefault(metadata_field(key),(key,value))
    return node('metadata',[metadata_item(k,v) for k,value in values.values()
                            for v in (value if metadata_field(k)=='author' and isinstance(value,builtins.list) else [value])])


def metadata_item(key,value):
    field=metadata_field(key)
    if field=='author':
        return author(value)
    allowed={'title','publisher','publication_date','identifier','abstract','keywords','subject','category','language','copyright','source_identifier'}
    return node(field if field in allowed else 'custom_metadata',key=key,value=value)


def author(value):
    if not isinstance(value,dict):
        return node('author',[author_name('; '.join(map(str,value)) if isinstance(value,builtins.list) else value)])
    names=value.get('name',value.get('author_name',''))
    def values(key):
        v=value.get(key,[])
        return v if isinstance(v,builtins.list) else [v] if v else []
    return node('author',[author_name(names),*[institution(v) for v in values('institution')],
                          *[email(v) for v in values('email')]])


def author_name(value):
    return node('author_name',[node('text',value=str(value))])


def institution(value):
    return node('institution',[node('text',value=str(value))])


def email(value):
    return node('email',[node('text',value=str(value))])


def page(ctx):
    """PAGE controls grammar order, optional alternatives and repetition."""
    with ctx.production():
        outside=outside_items(ctx)
        with ctx.scope([g for g in ctx.available() if g['id'] not in outside]):
            head,head_rules=margin_candidate(ctx,True)
            head_node=header(ctx,head) if head else None
            rules=separator(ctx,head_rules)
            foot,foot_rules=margin_candidate(ctx,False)
            tail={g['id'] for g in foot+foot_rules}
            notes,note_rules=footnote_candidate(ctx,[g for g in ctx.available() if g['id'] not in tail])
            if notes and not optional_probe(ctx,lambda c:footnote_section(c,notes)):
                notes,note_rules=[],[]
            tail.update(g['id'] for g in list_flat(notes)+note_rules)
            regions=[]
            with ctx.scope([g for g in ctx.available() if g['id'] not in tail]):
                while item:=region(ctx):
                    regions.append(item)
            if not regions:
                raise NoMatch('PAGE requires a layout region')
            rules+=separator(ctx,note_rules)
            note_node=footnote_section(ctx,notes) if notes else None
            rules+=separator(ctx,foot_rules)
            foot_node=footer(ctx,foot) if foot else None
        return node('page',[head_node,*regions,note_node,foot_node],items=rules,
                    number=ctx.page['number'],bbox=[0,0,ctx.page['width'],ctx.page['height']],
                    outside_layout=sorted(outside))


def page_number_value(value):
    return bool(re.fullmatch(r'(?:page\s+)?(?:\d+|[ivxlcdm]+)',value,re.I))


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


def margin_candidate(ctx,top):
    items,rules,strong,keys=margin_observation(ctx,top)
    reserved={k for q in ctx.page.get('table_profiles',[]) if q['rows'] for k in q['glyph_ids']}
    if any(g['id'] in reserved for g in items):
        return [],[]
    table_rules={k for q in ctx.page.get('table_profiles',[]) if q['rows'] for k in q['rule_ids']}
    if strong or any(getattr(ctx,'margin_support',{}).get(k,0)>=2 for k in keys):
        return items,[g for g in rules if g['id'] not in table_rules]
    return [],[]


def claim_margin(ctx,name,items):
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
                    children.append(text(ctx))
        return node(name,children,bbox=display_bounds(ctx,items))


def header(ctx,items=None):
    return claim_margin(ctx,'header',margin_candidate(ctx,True)[0] if items is None else items)


def footer(ctx,items=None):
    return claim_margin(ctx,'footer',margin_candidate(ctx,False)[0] if items is None else items)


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


def display_bounds(ctx,items):
    b=geo.bounds(items)
    return [max(0,b[0]),max(0,b[1]),min(ctx.page['width'],b[2]),min(ctx.page['height'],b[3])]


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


def block(ctx,rows=None,normal=None,body=None,previous=()):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    return alternative(ctx,lambda c:table(c,rows,normal),lambda c:figure(c,rows,normal),
                       lambda c:heading(c,rows,normal,body),lambda c:list(c,rows,normal),
                       lambda c:block_separator(c,previous),lambda c:paragraph(c,rows,normal))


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
    for i,r in enumerate(selected):
        if i:
            children.append(node('line_break'))
        b=geo.bounds(r); margin=geo.size(r)*ctx.params['geometry']['fraction_margin_em']
        bars=[p for p in paths if p['id'] not in ctx.consumed and geo.overlap(b,p['bbox'],0)>0 and b[1]-margin<=p['bbox'][1]<=p['bbox'][3]<=b[3]+margin]
        with ctx.scope(r+bars):
            children.extend(text_content(ctx))
    return node('paragraph',children,typography=recognised_paragraph_profile(ctx,selected))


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
    for i,row in enumerate(selected):
        if i:
            children.append(node('line_break'))
        children.append(scoped(ctx,row,text))
    return node('heading',children)


def optional_probe(ctx,fn):
    mark=ctx.checkpoint(); boundaries=ctx.boundaries.copy()
    try:
        return optional(ctx,fn) is not None
    finally:
        ctx.rollback(mark);ctx.boundaries=boundaries


def math_evidence(ctx,token):
    value=plain(ctx,token)
    if not value:
        return False
    operators=any(operator_prefix(ctx,token[i:])[0] for i in range(len(token)) if glyph_value(token[i])[0] in ctx.params['_operator_index'])
    return (any(c in ctx.params['_delimiter_extenders'] or any(c in v for v in ctx.params['maths']['delimiter_components'].values()) for c in value)
            or any(c in '=≠≤≥≈≡∼∝√∛∜∂∇±∓×÷∞∈∉⊂⊆→↔' for c in value)
            or operators and (not value.isalpha() or len(geo.baseline_rows(token,ctx.params['geometry']['baseline_tolerance']))>1)
            or any(c in '+−*/' for c in value) and any(c.isdigit() for c in value))


def neural_math(ctx,gs):
    """Map visual formula proposals to whole native glyphs in this scope."""
    groups=[]
    for b in layout_boxes(ctx,'inline_formula','display_formula'):
        group=[g for g in gs if box_contains_center(g,b)]
        if not group:
            continue
        value=plain(ctx,group).strip()
        # A plain uninterrupted Roman word is not mathematical evidence.
        # Keep Greek, operators, stylised variables and displaced scripts.
        if len(value)>1 and value.isascii() and value.isalpha() and not any(
                g.get('flags',0)&2 or (g.get('label') or {}).get('italic') for g in group) and (
                len(geo.baseline_rows(group,ctx.params['geometry']['baseline_tolerance']))==1
                and value not in ctx.params['maths']['function_names']
                and not operator_prefix(ctx,group)[0]):
            continue
        ids={g['id'] for g in group}
        # Overlapping proposals describe the same native occurrence only once.
        overlap=[q for q in groups if q&ids]
        for q in overlap:
            ids.update(q); groups.remove(q)
        groups.append(ids)
    return groups


def text_content(ctx):
    """Use V4 detection, then parse original glyphs with recursive maths."""
    gs=maths_order(ctx)
    if not gs:
        raise NoMatch()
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
        if owner is None:
            out.append(scoped(ctx,group,text))
        else:
            b=geo.bounds(group); tol=geo.size(group)*ctx.params['geometry']['fraction_margin_em']
            proposals=[q for q in layout_boxes(ctx,'display_formula','inline_formula')
                       if all(box_contains_center(g,q) for g in group)]
            bars=[r for r in maths_rules(ctx) if geo.contains(b,r['bbox'],tol) or
                  any(geo.contains(q,r['bbox'],tol) for q in proposals)]
            with ctx.scope(group+bars):
                def expression(c):
                    matrix=optional(c,mathematical_array)
                    if matrix is not None:
                        return node('mathml_expression',[matrix],mathml=ElementMath(matrix))
                    return mathml_expression(c)
                formula=optional(ctx,expression)
                out.append(formula if formula is not None else text(ctx))
        start=end
    return out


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


def text_element(ctx,decorated_only=False):
    if decorated_only:
        return decorated_expression(ctx)
    if len(ctx.available('glyphs'))==1:
        return ordinary_glyph(ctx)
    return alternative(ctx,decorated_expression,ordinary_glyph)


def ordinary_glyph(ctx):
    gs=ctx.available('glyphs')
    return glyph_node(ctx,gs[0] if len(gs)==1 else first_row(ctx)[0])


# Maths: script attachment reads the prepared physical baseline, never a
# flattened line or decreasing font size. Every child is parsed recursively.
def maths_order(ctx):
    return sorted(ctx.available('glyphs'),key=lambda g:(g['bbox'][0],geo.baseline(g),g['id']))


def accent_symbol(ctx,g):
    return all(unicodedata.category(c).startswith('M') or c in ctx.params['maths']['accent_symbols']
               for c in glyph_value(g))


def accent_base(ctx,accent,items):
    # PDF accents can have the same nominal baseline as the underlying letter.
    a=accent.get('ink_bbox',accent['bbox'])
    candidates=[]
    for g in items:
        if g is accent or accent_symbol(ctx,g) or not glyph_value(g).isalnum():
            continue
        b=g.get('ink_bbox',g['bbox']); s=geo.size([g])
        if (geo.overlap(a,b,0)>0 and (a[1]+a[3])<(b[1]+b[3]) and
                geo.gap(a,b,1)<=ctx.params['geometry']['script_max_shift_em']*s):
            candidates.append(g)
    return min(candidates,key=lambda g:abs(centre(accent,0)-centre(g,0)),default=None)


def script_delta(ctx,g,root):
    return script_baseline(ctx,g)-script_baseline(ctx,root)


def script_candidates(ctx,base,others):
    b=geo.bounds(base); root=base[-1]; s=geo.size(base)
    p=ctx.params; ymin=p['scripts']['minimum_relative_baseline_displacement']*s
    maxgap=p['geometry']['script_gap_em']*s
    maxshift=p['geometry']['script_max_shift_em']*s
    groups={k:[] for k in ('lower_right','upper_right','lower_left','upper_left','below','above')}
    for g in others:
        if glyph_value(g).isspace():
            continue
        dy=script_delta(ctx,g,root)
        if abs(dy)<=ymin or not script_size(ctx,g,root) or (geo.size([g])>=s and brackets.is_delimiter(ctx,g) and geo.overlap(root['bbox'],g['bbox'],1)>0):
            continue
        gb=g['bbox']; side='right' if gb[0]>=b[0] else 'left'
        if accent_symbol(ctx,g) and geo.overlap(b,gb,0)>0 and abs(dy)<=p['geometry']['operator_limit_shift_em']*s:
            key='below' if dy>0 else 'above'
        elif geo.gap(b,gb,0)<=maxgap and abs(dy)<=maxshift and (
                gb[0]>=b[2]-maxgap if side=='right' else gb[2]<=b[0]+maxgap):
            lo,hi=sorted((centre(root,0),centre(g,0)))
            if any(lo<centre(q,0)<hi and (abs(script_delta(ctx,q,root))<=ymin
                   or brackets.is_delimiter(ctx,q) and geo.overlap(root['bbox'],q['bbox'],1)>0)
                   and not glyph_value(q).isspace() and not accent_symbol(ctx,q) for q in others):
                continue
            key=('lower_' if dy>0 else 'upper_')+side
        else:
            continue
        groups[key].append(g)
    # Nearest anchor in each slot; grow into recursively displaced same-side
    # glyphs, but stop at the first ordinary baseline operand.
    for key,gs in groups.items():
        if not gs:
            continue
        gs.sort(key=lambda g:(abs(script_delta(ctx,g,root)),geo.gap(b,g['bbox'],0),g['id']))
        anchor=gs[0]; chosen=[anchor]
        for g in sorted(others,key=lambda g:g['bbox'][0]):
            if g in chosen or glyph_value(g).isspace() or (geo.size([g])>=s and brackets.is_delimiter(ctx,g)
                    and geo.overlap(root['bbox'],g['bbox'],1)>0):
                continue
            if key.endswith('right') and g['bbox'][0]<anchor['bbox'][0]:
                continue
            if key.endswith('left') and g['bbox'][2]>anchor['bbox'][2]:
                continue
            if abs(script_delta(ctx,g,root))<=ymin:
                continue
            # An intervening ordinary baseline glyph ends this operator/base's
            # right/left script run; do not reach through a sibling operand.
            if key.endswith('right') or key.endswith('left'):
                lo,hi=sorted((centre(anchor,0),centre(g,0)))
                if any(lo<centre(q,0)<hi and abs(script_delta(ctx,q,root))<=ymin
                       and not glyph_value(q).isspace() for q in others):
                    continue
            if (script_delta(ctx,g,root))*(script_delta(ctx,anchor,root))<=0:
                continue
            if any(script_size(ctx,g,q) and geo.gap(g['bbox'],q['bbox'],0)<=p['geometry']['script_gap_em']*geo.size([q]) and abs(script_delta(ctx,g,q))<=p['geometry']['script_max_shift_em']*geo.size([q]) for q in chosen):
                chosen.append(g)
        groups[key]=chosen
    # Accents own overlapping candidates before side scripts.
    used=set()
    for key in ('below','above','lower_right','upper_right','lower_left','upper_left'):
        groups[key]=[g for g in groups[key] if g['id'] not in used]
        used.update(g['id'] for g in groups[key])
    return groups


def decoration(ctx):
    items=maths_order(ctx)
    if len(items)<2:
        raise NoMatch()
    atoms=formula_atoms(ctx,items)
    _,first,base,op,owned=atoms[0]
    if op:
        groups={k:owned.get(k,[]) for k in ('lower_right','upper_right','lower_left','upper_left','below','above')}
    elif owned:
        raise NoMatch()
    else:
        items=[a[2][0] for a in atoms if not a[3] and not a[4]]
        base=items[:1]
        accent=accent_base(ctx,items[0],items) if accent_symbol(ctx,items[0]) else None
        if accent is not None:
            base=[accent]
        for g in items[1:3] if accent is None else []:
            a=items[0]
            if not brackets.is_delimiter(ctx,g) and not script_size(ctx,g,a) and geo.gap(a['bbox'],g['bbox'],0)<=ctx.params['geometry']['script_gap_em']*g['size'] and abs(script_delta(ctx,a,g))>ctx.params['scripts']['minimum_relative_baseline_displacement']*g['size'] and abs(script_delta(ctx,a,g))<=ctx.params['geometry']['script_max_shift_em']*g['size']:
                base=[g];break
        accents=[g for g in items if accent_symbol(ctx,g) and accent_base(ctx,g,items) is base[0]]
        groups=script_candidates(ctx,base,[g for g in items if g not in base+accents])
        if accents:
            groups['above']=accents
    if not any(groups.values()):
        raise NoMatch()
    if groups['above'] or groups['below']:
        kind='munderover' if groups['above'] and groups['below'] else 'mover' if groups['above'] else 'munder'
    elif groups['lower_left'] or groups['upper_left']:
        kind='mmultiscripts'
    else:
        kind='msubsup' if groups['lower_right'] and groups['upper_right'] else 'msub' if groups['lower_right'] else 'msup'
    return kind,base,groups,op


def math_leaf(ctx,items,op=None):
    value=''.join(glyph_value(g) for g in items)
    kind='mo' if op or all(unicodedata.category(c).startswith(('S','P')) for c in value) else 'mn' if value.isdecimal() else 'mi'
    ctx.consume(items)
    attrs={}
    if op is not None:
        attrs['operator_id']=op['id']
        attrs['attributes']={k:str(v).lower() if isinstance(v,bool) else str(v) for k,v in op['presentation_mathml'].items() if k!='element'}
        value=op['symbol']
    if any((g.get('label') or {}).get('style_corrected') for g in items):
        styles={(glyph_style(g,'bold',16),glyph_style(g,'italic',2)) for g in items}
        if len(styles)==1:
            bold,italic=styles.pop()
            attrs.setdefault('attributes',{})['mathvariant']='bold-italic' if bold and italic else 'bold' if bold else 'italic' if italic else 'normal'
    return node(kind,items=items,value=value,**attrs)


def maths_subtree(ctx,items):
    if not items:
        return node('none')
    b=geo.bounds(items); tol=geo.size(items)*ctx.params['geometry']['fraction_margin_em']
    paths=[g for g in maths_rules(ctx) if geo.contains(b,g['bbox'],tol) or
           geo.overlap(b,g['bbox'],0)>0 and b[1]<=g['bbox'][1]<=g['bbox'][3]<=b[3]
           and all(fraction_operands(ctx,g,items,geo.size(items)))]
    with ctx.scope(items+paths):
        return mrow(ctx)


def decorated(ctx,expected):
    kind,base,groups,op=decoration(ctx)
    if kind!=expected:
        raise NoMatch()
    return decorate_base(ctx,math_leaf(ctx,base,op),kind,groups)


def decorate_base(ctx,base,kind,groups):
    children=[base]
    slots={'msub':['lower_right'],'msup':['upper_right'],'msubsup':['lower_right','upper_right'],
           'munder':['below'],'mover':['above'],'munderover':['below','above'],
           'mmultiscripts':['lower_right','upper_right','prescripts','lower_left','upper_left']}
    for slot in slots[kind]:
        if slot=='above' and groups[slot] and all(accent_symbol(ctx,g) for g in groups[slot]):
            marks=groups[slot]; ctx.consume(marks)
            children.append(node('mo',items=marks,value=''.join(glyph_value(g) for g in marks)))
        else:
            children.append(node('mprescripts') if slot=='prescripts' else maths_subtree(ctx,groups[slot]))
    attrs={'attributes':{'accent':'true'}} if kind in ('mover','munderover') and groups['above'] and all(accent_symbol(ctx,g) for g in groups['above']) else {}
    result=node(kind,children,**attrs)
    if kind in ('munder','mover','munderover'):
        lower,upper=groups['lower_right'],groups['upper_right']
        left_lower,left_upper=groups['lower_left'],groups['upper_left']
        if left_lower or left_upper:
            result=node('mmultiscripts',[result,maths_subtree(ctx,lower),maths_subtree(ctx,upper),
                        node('mprescripts'),maths_subtree(ctx,left_lower),maths_subtree(ctx,left_upper)])
        elif lower or upper:
            result=node('msubsup' if lower and upper else 'msub' if lower else 'msup',
                        [result]+([maths_subtree(ctx,lower)] if lower else [])+([maths_subtree(ctx,upper)] if upper else []))
    return result


def msub(ctx):
    return decorated(ctx,'msub')


def msup(ctx):
    return decorated(ctx,'msup')


def msubsup(ctx):
    return decorated(ctx,'msubsup')


def mmultiscripts(ctx):
    return decorated(ctx,'mmultiscripts')


def mover(ctx):
    return decorated(ctx,'mover')


def munder(ctx):
    return decorated(ctx,'munder')


def munderover(ctx):
    return decorated(ctx,'munderover')


def decorated_expression(ctx):
    # Select once; each actual production still owns recognition and emission.
    kind,_,_,_=decoration(ctx)
    return attempt(ctx,globals()[kind])


def mrow(ctx):
    glyphs=ctx.available('glyphs')
    # Physical duplicate advances are non-emitting only when their visible
    # counterpart belongs to this grammatical scope.
    ids={g['id'] for g in glyphs}
    advances=[g for g in glyphs if ids.intersection(g.get('redundant_advance_of',()))]
    ctx.consume(advances)
    children=[]
    while ctx.available('glyphs'):
        n=optional(ctx,mathml_element)
        if n is None:
            items=[g for _,group,_,_,_ in formula_atoms(ctx,ctx.available('glyphs')) for g in group]
            if glyph_value(items[0]).isspace():
                ctx.consume(items[:1])
                children.append(node('mspace',items=items[:1]))
                continue
            # Coalesce adjacent numerals, retaining exact occurrence IDs.
            base=items[:1]
            if glyph_value(base[0]).isdecimal():
                for g in items[1:]:
                    if not glyph_value(g).isdecimal() or word_gap(ctx,base[-1],g):
                        break
                    if abs(geo.baseline(g)-geo.baseline(base[0]))>=ctx.params['scripts']['minimum_relative_baseline_displacement']*geo.size(base):
                        break
                    base.append(g)
            n=math_leaf(ctx,base)
        children.append(n)
    if not children and not advances:
        raise NoMatch()
    return children[0] if len(children)==1 and not advances else node('mrow',children,items=advances)


def maths_function(ctx):
    gs=maths_order(ctx)
    if not gs:
        raise NoMatch()
    for name in ctx.params['maths']['function_names']:
        base=gs[:len(name)]
        if ''.join(glyph_value(g) for g in base)==name and len(geo.baseline_rows(base,ctx.params['geometry']['baseline_tolerance']))==1:
            return math_leaf(ctx,base)
    raise NoMatch()


def mathml_element(ctx):
    return alternative(ctx,mathematical_array,mfrac,mroot,msqrt,bar_decoration,fenced_expression,extensible_delimiter,maths_function,decorated_expression,protected_operator)


brackets=import_module('parser-bracket')
extensible_delimiter=brackets.extensible_delimiter


def fenced_expression(ctx):
    gs=maths_order(ctx)
    atoms=formula_atoms(ctx,gs)
    if not atoms or atoms[0][3] or atoms[0][4]:
        raise NoMatch()
    leading=[]
    try:
        opening,inside,closing=brackets.paired(ctx,gs)
    except NoMatch:
        # A displaced left script may precede an opening fence. Require
        # all preceding glyphs to be its scripts, not ordinary siblings.
        for i,g in enumerate(gs[1:],1):
            if (geo.size([g])<=geo.size([gs[0]]) or geo.gap(gs[0]['bbox'],g['bbox'],0)>ctx.params['geometry']['script_gap_em']*geo.size([g])
                    or abs(geo.baseline(g)-geo.baseline(gs[0]))<ctx.params['scripts']['minimum_relative_baseline_displacement']*geo.size([g])):
                continue
            try:
                opening,inside,closing=brackets.paired(ctx,gs[i:])
            except NoMatch:
                continue
            leading=gs[:i]
            # A normal-sized operand beside a tall fence is not a prescript.
            if geo.size(leading)>=geo.size(inside):
                continue
            groups=script_candidates(ctx,opening[1],leading)
            if {q['id'] for q in groups['upper_left']+groups['lower_left']}=={q['id'] for q in leading}:
                break
        else:
            raise NoMatch()
    left=brackets.emit_delimiter(ctx,opening)
    middle=maths_subtree(ctx,inside)
    right=brackets.emit_delimiter(ctx,closing)
    base=node('mrow',[left,middle,right])
    # Only scripts outside the completed fence can decorate this base.
    trailing=[g for g in ctx.available('glyphs') if g['bbox'][0]>=right['bbox'][0]]
    anchor=closing[1]
    if len(anchor)>1:
        # The assembled fence has no single PDF baseline. Its complete span
        # and the local expression baseline supply the script reference.
        box=geo.bounds(anchor)
        row=max(geo.baseline_rows(inside,ctx.params['geometry']['baseline_tolerance']),key=len)
        anchor=[dict(anchor[-1],bbox=box,origin=[box[0],row_baseline(row)],size=box[3]-box[1])]
    elif maths_baseline(ctx,anchor[0])!=geo.baseline(anchor[0]):
        g=anchor[0]
        anchor=[dict(g,bbox=brackets.fence_bounds(anchor),origin=[g['origin'][0],maths_baseline(ctx,g)])]
    groups=script_candidates(ctx,anchor,trailing)
    if leading:
        left_groups=script_candidates(ctx,opening[1],leading)
        for key in ('upper_left','lower_left'):
            groups[key]=left_groups[key]
        return decorate_base(ctx,base,'mmultiscripts',groups)
    if not groups['upper_right'] and not groups['lower_right']:
        return base
    kind='msubsup' if groups['upper_right'] and groups['lower_right'] else 'msup' if groups['upper_right'] else 'msub'
    return decorate_base(ctx,base,kind,groups)


def protected_operator(ctx):
    _,_,base,op,groups=formula_atoms(ctx,ctx.available('glyphs'))[0]
    if not op or groups:
        raise NoMatch()
    return math_leaf(ctx,base,op)


def mathml_expression(ctx,structural=False):
    result=alternative(ctx,mfrac,mroot,msqrt,bar_decoration) if structural else mrow(ctx)
    wrapper=ElementMath(result)
    return node('mathml_expression',[result],mathml=wrapper)


def ElementMath(result):
    return '<math xmlns="http://www.w3.org/1998/Math/MathML">'+tostring(mathml(result),encoding='unicode')+'</math>'


def mfrac(ctx):
    gs=ctx.available('glyphs')
    if not gs:
        raise NoMatch()
    _,_,above,_,groups=formula_atoms(ctx,gs)[0]
    if 'fraction' in groups:
        path=groups['path']
        ctx.consume(path)
        return node('mfrac',[maths_subtree(ctx,above),maths_subtree(ctx,groups['fraction'])],items=path)
    raise NoMatch()


def mathematical_rule(ctx,path,gs,s):
    """Exclude positive formula rules from margin/footnote boundary evidence."""
    if not rule_candidate(path):
        return False
    above,below=fraction_operands(ctx,path,gs,s)
    b=path['bbox']; tol=s*ctx.params['geometry']['fraction_margin_em']
    if above and below:
        boxes=[geo.bounds(r) for r in (above,below)]
        # A wide real page rule can have prose on either side. Require
        # aligned operand centres and at least one operand fitting the bar.
        if all(abs((q[0]+q[2]-b[0]-b[2])/2)<=s for q in boxes) and any(
                abs(q[0]-b[0])<=tol and abs(q[2]-b[2])<=tol for q in boxes):
            return True
    near=[g for g in gs if geo.gap(b,g['bbox'],1)<=tol and geo.overlap(b,g['bbox'],0)>0]
    for row in geo.baseline_rows(near,ctx.params['geometry']['baseline_tolerance']):
        if optional_probe(ctx,lambda c:scoped(c,row+[path],bar_decoration)):
            return True
    return False


def bar_decoration(ctx):
    """A tight drawn over/underbar on a mathematical operand, not a divider."""
    paths=maths_rules(ctx)
    if not paths:
        raise NoMatch()
    gs=maths_order(ctx)
    if not gs:
        raise NoMatch()
    first=gs[0]; s=geo.size([first]); p=ctx.params['geometry']
    tol=s*p['fraction_margin_em']
    for path in paths:
        b=path['bbox']
        if b[2]-b[0]<s*p['fraction_min_width_em'] or b[3]-b[1]>s*p['fraction_bar_height_em']:
            continue
        base=[g for g in gs if b[0]-tol<=g['bbox'][0] and g['bbox'][2]<=b[2]+tol
              and abs(geo.baseline(g)-geo.baseline(first))<=s*p['baseline_tolerance']]
        if first not in base or not (len(base)==1 and glyph_value(first).isalnum() or math_evidence(ctx,base)):
            continue
        box=geo.bounds(base)
        if abs(box[0]-b[0])>tol or abs(box[2]-b[2])>tol:
            continue
        above=0<=box[1]-b[3]<=tol
        below=0<=b[1]-box[3]<=tol
        if above or below:
            ctx.consume([path])
            return node('mover' if above else 'munder',
                        [maths_subtree(ctx,base),node('mo',value='¯' if above else '_')],items=[path])
    raise NoMatch()


def radical_parts(ctx):
    gs=maths_order(ctx)
    if not gs:
        raise NoMatch()
    radicals=[g for g in gs if glyph_value(g)=='√']
    if not radicals:
        raise NoMatch()
    radical=radicals[0]; b=radical['bbox']; s=geo.size([radical])
    if gs[0] is not radical and geo.gap(gs[0]['bbox'],b,0)>s:
        raise NoMatch()
    for path in maths_rules(ctx):
        bar=path['bbox']
        if bar[2]>b[2] and geo.gap(b,bar,0)<=s and abs(bar[1]-b[1])<=s and bar[3]-bar[1]<=ctx.params['geometry']['fraction_bar_height_em']*s:
            radicand=[g for g in gs if g is not radical and g['bbox'][0]>=b[0] and g['bbox'][2]<=bar[2]+ctx.params['geometry']['fraction_margin_em']*s and geo.baseline(g)>=bar[1]]
            index=[g for g in gs if g not in radicand and g is not radical and g['bbox'][2]<=b[2] and geo.baseline(g)<geo.baseline(radical)-ctx.params['scripts']['minimum_relative_baseline_displacement']*s]
            if radicand:
                return radical,path,radicand,index
    raise NoMatch()


def msqrt(ctx):
    radical,path,radicand,index=radical_parts(ctx)
    if index:
        raise NoMatch()
    ctx.consume([radical,path])
    return node('msqrt',[maths_subtree(ctx,radicand)],items=[radical,path])


def mroot(ctx):
    radical,path,radicand,index=radical_parts(ctx)
    if not index:
        raise NoMatch()
    ctx.consume([radical,path])
    return node('mroot',[maths_subtree(ctx,radicand),maths_subtree(ctx,index)],items=[radical,path])


def matrix_parts(ctx):
    """Positive evidence for a fenced, vertically aligned maths array."""
    gs=ctx.available('glyphs')
    if not gs:
        return None
    fences=ctx.params['maths']['delimiter_pairs']
    scale=geo.size(gs)
    fence_candidates=[g for g in gs if glyph_value(g) in set(fences)|set(fences.values()) and g['bbox'][3]-g['bbox'][1]>=scale*1.8]
    for left in sorted(fence_candidates,key=lambda g:g['bbox'][0]):
        if glyph_value(left) not in fences or any(g['bbox'][2]<left['bbox'][0] and not glyph_value(g).isspace() for g in gs):
            continue
        lb=left['bbox']
        for right in fence_candidates:
            rb=right['bbox']
            if glyph_value(right)!=fences[glyph_value(left)] or rb[0]<=lb[2] or geo.overlap(lb,rb,1)<=0:
                continue
            inside=[g for g in gs if g is not left and g is not right and lb[2]<=g['bbox'][0] and g['bbox'][2]<=rb[0] and g['bbox'][1]>=min(lb[1],rb[1]) and g['bbox'][3]<=max(lb[3],rb[3])]
            rows=geo.baseline_rows(inside,ctx.params['geometry']['baseline_tolerance'])
            if len(rows)<2:
                continue
            if min(lb[3]-lb[1],rb[3]-rb[1])<geo.size(inside)*2:
                continue
            cells=[row_runs(ctx,r) for r in rows]
            if not cells[0] or not all(len(r)==len(cells[0]) and all(aligned(ctx,a,b) for a,b in zip(cells[0],r)) for r in cells[1:]):
                continue
            # The left fence must belong to the first logical line of the
            # current scope, rather than stealing a later array from prose.
            if min(g['bbox'][1] for g in gs)<min(lb[1],rb[1])-geo.size(inside):
                continue
            return left,right,cells
    return None


def mathematical_array(ctx):
    parts=matrix_parts(ctx)
    if parts is None:
        raise NoMatch()
    left,right,cells=parts
    opening=math_leaf(ctx,[left])
    grid=mtable(ctx,cells)
    closing=math_leaf(ctx,[right])
    return node('mrow',[opening,grid,closing])


def mtable(ctx,rows):
    return node('mtable',[mtr(ctx,r) for r in rows])


def mtr(ctx,cells):
    return node('mtr',[scoped(ctx,cell,mtd) for cell in cells])


def mtd(ctx):
    return node('mtd',[mrow(ctx)])


# Tables: row geometry is inferred before opening sibling cell scopes.


def profiled_table(ctx,rows):
    """Validate a physical plan in the leading grammar scope, then own it."""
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
                    out.append(table_row(ctx,cells,positions))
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
        cap_node=table_caption(ctx,following, q['bbox'],selected)
        return node('table',[*out,cap_node],items=[ctx.objects[k] for k in q['rule_ids']],
                    bbox=q['bbox'],table_profile_id=q['id'])
    return None


def table(ctx,rows=None,normal=None):
    """TABLE proposes a leading region; cells are disjoint before parsing.
    Text alignment network inspired by Camelot and logical rows by Nurminen.
    """
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    if not rows or ctx.page.get('raster_bbox'):
        raise NoMatch()
    if recognised:=optional(ctx,lambda c:profiled_table(c,rows)):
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
    if any(g['id'] not in rule_ids and geo.overlap(box,g['bbox'],0)>0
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
    return node('table',[title,*out,table_caption(ctx,following,box)],items=rules)


def table_caption(ctx,following,box,selected=()):
    """Select adjacent table caption evidence; use the shared production."""
    selected=[*selected]
    rest=following[len(selected):]
    if rest and re.match(r'^(?:Notes?\s*:|Table\s+(?:\d+|[IVXLCDM]+)\b)',plain(ctx,rest[0]),re.I):
        previous=geo.bounds(selected[-1]) if selected else box
        b=geo.bounds(rest[0])
        if b[1]>=previous[3] and geo.overlap(previous,b,0)>0 and geo.gap(previous,b,1)<=ctx.params['grouping']['gap_multiplier']*geo.size(rest[0]):
            selected+=paragraph_extent(ctx,rest)
    return scoped(ctx,list_flat(selected),caption) if selected else None


def table_title(ctx):
    return node('table_title',one_or_more(ctx,paragraph))


def table_row(ctx,cells,positions):
    children=[]
    for (gs,box),position in zip(cells,positions):
        with ctx.scope(gs):
            children.append(table_cell(ctx,box,**position))
    return node('table_row',children)


def table_cell(ctx,box=None,**position):
    # Same block/paragraph production, but wholly within a single cell.
    children=[]
    while ctx.available():
        rows=block_rows(ctx,ctx.available('glyphs'))
        children.append(attempt(ctx,lambda c:block(c,rows,previous=children)))
    return node('table_cell',children,**position,**({'bbox':box} if box else {}))


# Figures: preserve source scene references rather than inventing new ink.
def coalesce_contained_figures(children):
    """Suppress nested figure crops, retaining every physical occurrence."""
    figures=[f for f in children if f['type']=='figure']
    removed=set()
    def area(f):
        x,y,X,Y=f['bbox']
        return (X-x)*(Y-y)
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


def separate_guided_figure(ctx,rows,visuals,graphics,margin):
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
            picture=image(ctx,left,right,b)
        if caps:
            cap=min(caps,key=lambda c:c[1]-b[3])
            selected=[[g for g in r if g['id'] not in ctx.consumed and box_contains_center(g,cap)] for r in rows]
            selected=[r for r in selected if r]
            if selected:
                with ctx.scope(list_flat(selected)):
                    cap_node=caption(ctx,selected)
        return node('figure',[picture,cap_node])
    return None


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
    graphics=[g for g in ctx.available('images')+ctx.available('paths') if g['id'] not in reserved]
    candidates=[g for g in graphics if g['bbox'][2]-g['bbox'][0]>p['figure_min_width_em']*s
                    and g['bbox'][3]-g['bbox'][1]>p['figure_min_height_em']*s]
    # V4 may recognise a chart composed entirely of small vector strokes.
    # Accept only graphics within this column, not a page-wide background
    # or a table that V4 itself identifies. Native geometry remains fallback.
    visuals=figure_proposals(ctx)
    separated=separate_guided_figure(ctx,rows,visuals,graphics,margin)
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
        def same_style(a,q):
            return (row_font(a)==row_font(q) and geo.relative_difference(geo.size(a),geo.size(q))
                    <ctx.params['paragraph']['minimum_relative_font_size_difference'])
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
        associated=[q for q in proposals if any(same_style(q['run'],r)
                    and geo.overlap(q['bbox'],geo.bounds(r),0)>0 for r in inner)]
        while True:
            remaining=[q for q in proposals if q not in associated]
            added=[q for q in remaining if any(same_style(q['run'],r['run'])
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
    offset=ctx.page.get('offset',0)
    return node('image',items=items,bbox=[left,y,right,Y],scene_crop=[left+offset,y,right+offset,Y])


def caption(ctx,rows=None,normal=None):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    children=[]
    while rows:
        children.append(paragraph(ctx,rows,normal))
        rows=[r for r in rows if r[0]['id'] not in ctx.consumed]
    if not children:
        raise NoMatch()
    return node('caption',children)


# Lists and footnotes: marker belongs to the item, continuation lines belong
# to its paragraph. A sibling item can never be consumed inside the scope.


def item_marker(ctx,footnote=False):
    rows=block_rows(ctx,ctx.available('glyphs'))
    if not rows:
        raise NoMatch()
    r=rows[0]
    match=marker_match(ctx,r,footnote)
    if not match:
        raise NoMatch()
    n=match.end(); gs=[]; k=0
    for i,g in enumerate(r):
        if i and word_gap(ctx,r[i-1],g):
            k+=1
        if k>=n:
            break
        gs.append(g); k+=len(glyph_value(g))
    ctx.consume(gs)
    return node('footnote_marker' if footnote else 'item_marker',items=gs,value=plain(ctx,gs))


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


def footnote_marker(ctx):
    return item_marker(ctx,footnote=True)


def footnote(ctx,rows=None,normal=None):
    return list_item(ctx,rows,normal,footnote=True)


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


def block_separator(ctx,previous=()):
    """A standalone horizontal divider in the enclosing block scope."""
    gs=ctx.available('glyphs')
    # A residual stroke beside already parsed text/math is not suddenly a
    # standalone separator just because its glyphs were consumed.
    evidence=[g for g in ctx.objects.values() if g['id'] in ctx.scope_ids and g['kind']=='glyphs']
    s=geo.size(evidence); top=min((g['bbox'][1] for g in gs),default=float('inf'))
    def inside_maths(n,b):
        return ('bbox' in n and geo.contains(n['bbox'],b) and
                (n['type']=='mathml_expression' or any(inside_maths(c,b) for c in n['children'])))
    for g in sorted(ctx.available('paths'),key=lambda g:g['bbox'][1]):
        b=g['bbox']
        if (b[1]<=top and rule_like(ctx,g,s)
                and not any(inside_maths(n,b) for n in previous)
                and not any(geo.overlap(b,q['bbox'],0)>0 and geo.gap(b,q['bbox'],1)<=max(s,geo.size([q])) for q in evidence)):
            ctx.consume([g])
            return node('separator',items=[g])
    raise NoMatch()


def separator(ctx,rules):
    """Consume physical rules as boundary clues, not semantic nodes.

    A whitespace boundary consumes nothing. Physical rules are owned
    once by PAGE, not by a neighbouring column or a separate node.
    """
    with ctx.production():
        ctx.consume(rules)
        return rules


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
    def walk(n,seen,parent=None,in_maths=False):
        in_maths=in_maths or n['type']=='mathml_expression'
        if n['type']=='image' and (parent!='figure' or not n.get('objects') or 'scene_crop' not in n):
            raise ValueError('Image requires owned graphics in a figure')
        if n['type'] in ('figure_text','image_marker','coordinates','subfigure','figure_caption','table_note'):
            raise ValueError('Obsolete figure production')
        if n['type']=='separator' and (in_maths or parent not in ('column','table_cell','list_item','footnote') or n['children']):
            raise ValueError('Separator outside grammatical block scope')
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
        if not 1<=len(sheet['children'])<=2 or any(p['type']!='page' for p in sheet['children']):
            raise ValueError('Invalid physical page production')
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


def write_layout(record,params,db=None):
    """Parse exactly one registered physical revision and publish its sidecar."""
    from pdf2json import physical_header,read_page,check_document
    path=Path(record['path'])
    check_document(record)
    catalogue=import_module('glyph-catalogue')
    corrections=catalogue.read_corrections(record)
    physical,offsets=physical_header(path,catalogue.page_index(db,record) if db is not None else None)
    changes=corrections['glyphs']
    if changes and db is None:
        raise ValueError('Document corrections require a document index')
    overrides=catalogue.occurrence_overrides(db,record,changes) if changes else {}
    class Pages:
        def __iter__(self):
            for offset in offsets:
                page=read_page(record,offset)
                if params.get('_require_v4') and 'layout_proposals' not in page:
                    raise ValueError('Physical data predates V4; rerun dex run on the original PDF')
                catalogue.apply_overrides(page,overrides.get(page['number'],{}))
                from physical_profiles import prepare_page
                prepare_page(page,params)
                yield page
        def __bool__(self):
            return bool(offsets)
    physical['pages']=Pages()
    result=document(physical,params)
    validate(result)
    check_document(record)
    data=dict(format='dex-page-layout',source=record['source'],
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


def page_layout(source,output,glyph_directory,require_v4=False):
    """Read catalogued physical JSON without re-extraction; write atomically."""
    catalogue=import_module('glyph-catalogue')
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
                write_layout(record,params,db)
                print(f'{record["source"]}: {elapsed(monotonic()-start)}',flush=True)
            except (ValueError, OSError, NoMatch) as e:
                failures+=1
                print(f'ERROR {record["source"]}: {e}',flush=True)
    if not processed:
        raise ValueError('No matching catalogued documents')
    return int(bool(failures))
