"""Non-owning physical line and paragraph profiles.

Measurements and saved-evidence validation are shared by extraction and parsing.
Candidate geometry and lexical clues never commit grammatical ownership.
"""
import builtins
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import json
import re
import unicodedata
from statistics import median
import geometry as geo
from physical_context import PhysicalContext
from geometry import maths_baseline, script_baseline
from table_profiles import table_text_plan

## @brief Flatten one nesting level of physical row or cell collections.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return List of resulting values in the order established by the implementation.
def list_flat(rows):
    return [g for r in rows for g in r]


## @brief Check that the glyph has a horizontal reading direction in displayed coordinates.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @return Boolean result of the stated condition.
def horizontal(g):
    return abs(g.get('dir',[1,0])[0])>0.9


## @brief Read the effective Unicode value while preserving unresolved status.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @return Boolean result of the stated condition.
def glyph_value(g):
    return g.get('unicode') or '�'


## @brief Associate a spanning initial capital with its intended opening line.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return Rows including assigned drop capital glyphs.
def attach_drop_capitals(ctx,rows):
    if len(rows)<2:
        return rows
    size=geo.size(list_flat(rows))
    candidates=[g for r in rows for g in r if len(glyph_value(g))==1 and glyph_value(g).isupper()
                and g.get('size',0)>=2*size and horizontal(g)]
    if not candidates:
        return rows
    protected=layout_boxes(ctx,'image','chart','table','inline_formula','display_formula')
    for g in candidates:
        b=g.get('ink_bbox') or g['bbox']
        if any(coverage(b,q)>=.5 for q in protected):
            continue
        neighbours=[]
        for i,r in enumerate(rows):
            ordinary=[a for a in r if a['id']!=g['id'] and visible_profile_glyph(a)]
            if len(ordinary)<4 or sum(glyph_value(a).isalpha() for a in ordinary)<.6*len(ordinary):
                continue
            box=geo.bounds(ordinary); local=geo.size(ordinary)
            if g['size']<2*local or not (b[0]<box[0] and -local*.15<=box[0]-b[2]<=local*1.5):
                continue
            if geo.overlap(b,box,1)>=.5*(box[3]-box[1]):
                neighbours.append((i,box,local))
        if len(neighbours)<2:
            continue
        first,box,local=neighbours[0]
        if abs(b[1]-box[1])>local or any(abs(q[1][0]-box[0])>.5*local for q in neighbours):
            continue
        if any(j-i!=1 and any(a['id']!=g['id'] for r in rows[i+1:j] for a in r)
               for (i,_,_),(j,_,_) in zip(neighbours,neighbours[1:])):
            continue
        for r in rows:
            r[:]=[a for a in r if a['id']!=g['id']]
        rows[first].insert(0,dict(g,_drop_capital_span=len(neighbours)))
    return [r for r in rows if r]



## @brief Derive a representative physical baseline from the row glyphs.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @return Representative vertical baseline in page units.
def row_baseline(row):
    return median(geo.baseline(g) for g in row if not g.get('_drop_capital_span')) if any(not g.get('_drop_capital_span') for g in row) else median(geo.baseline(g) for g in row)


## @brief Estimate normal line spacing from comparable neighbouring physical rows.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param s Local font or geometric scale in page units.
# @param p Point, parameters or local profile supplied by the caller.
# @param extended Optional extra spacing observations.
# @return Estimated normal line spacing in page units.
def normal_spacing(rows,s,p,extended=None):
    gaps=[row_baseline(b)-row_baseline(a) for a,b in zip(rows,rows[1:])]
    if extended:
        wider=[d for d in gaps if p['normal_spacing_min_em']*s<=d<=extended*s]
        if len(wider)>=3:
            return median(wider)
    return median([d for d in gaps if p['normal_spacing_min_em']*s<=d<=p['normal_spacing_max_em']*s] or [s])


## @brief Read effective glyph style evidence without losing explicit manual overrides.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @param key Stable field or record identifier.
# @param flag Specific mask or version argument to inspect.
# @return Effective Boolean style value for the requested glyph property.
def glyph_style(g,key,flag):
    value=(g.get('label') or {}).get(key)
    return bool(g.get('flags',0)&flag) if value is None else bool(value)


## @brief Normalize equivalent PDF font names for physical typography comparison.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param name Name or identifier used for the requested lookup.
# @return Canonicalized font name.
@lru_cache(maxsize=4096)
def normal_font_name(name):
    return re.sub(r'^[A-Z]{6}\+','',name)


## @brief Return the normalized font name for a physical glyph.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @return Normalized font name of the physical glyph.
def font_name(g):
    return normal_font_name(g.get('font') or '')


## @brief Estimate the dominant font represented by the physical row.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @return Representative font of the row.
def row_font(row):
    # Keep the joint font/style mode used by existing recognition rules.
    return Counter((font_name(g),glyph_style(g,'bold',16),glyph_style(g,'italic',2))
                   for g in row).most_common(1)[0][0]


## @brief Measure dominant font, size and style fractions for a group of glyphs.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param glyphs Physical glyph records or reference glyphs to inspect.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return Dictionary of dominant typography and style measurements.
def typography_profile(glyphs,params):
    glyphs=[g for g in glyphs if visible_profile_glyph(g) and not g.get('_drop_capital_span')]
    tol=params['paragraph']['minimum_relative_font_size_difference']
    sizes=Counter(g['size'] for g in glyphs if g.get('size',0)>0)
    groups=[]
    for size,count in sorted(sizes.items()):
        if groups and geo.relative_difference(size,groups[-1][0][0])<tol:
            groups[-1].append((size,count))
        else:
            groups.append([(size,count)])
    mode=max(groups,key=lambda g:sum(n for _,n in g),default=[])
    fonts=Counter(font_name(g) for g in glyphs if font_name(g))
    letters=[g for g in glyphs if glyph_value(g).isalpha()]
    n=len(glyphs)
    return dict(dominant_font_name=fonts.most_common(1)[0][0] if fonts else None,
                dominant_font_size=max(mode,key=lambda p:p[1])[0] if mode else None,
                bold_fraction=sum(glyph_style(g,'bold',16) for g in glyphs)/n if n else None,
                italic_fraction=sum(glyph_style(g,'italic',2) for g in glyphs)/n if n else None,
                uppercase_fraction=sum(glyph_value(g).isupper() for g in letters)/len(letters) if letters else None,
                font_count=len(fonts))


## @brief Exclude blanks and nonvisible records from typography counts.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @return Boolean result of the stated condition.
def visible_profile_glyph(g):
    return g.get('type')!=3 and not g.get('empty_ink') and not (g.get('unicode') or '').isspace()


## @brief Locate paths that may serve as underlines rather than page separators.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return List of resulting values in the order established by the implementation.
def underline_rules(ctx):
    # Only simple thin vector strokes/filled strips, not chart outlines.
    if not hasattr(ctx,'_underline_rules'):
        ctx._underline_rules=[g for g in ctx.objects.values() if g['kind']=='paths' and g.get('type') in ('s','f','fs')
                              and len(g.get('items',[]))==1 and g['items'][0][0] in ('l','re')
                              and g['bbox'][2]-g['bbox'][0]>max(1,4*(g['bbox'][3]-g['bbox'][1]))]
    return [g for g in ctx._underline_rules if g['id'] in ctx.scope_ids and g['id'] not in ctx.consumed]


## @brief Estimate underline coverage of this row from local physical rules.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @param rules Eligible physical rules in the same local scope.
# @return Tuple of the computed values in the order established by the implementation.
def line_underline(ctx,row,rules=None):
    glyphs=[g for g in row if visible_profile_glyph(g) and not g.get('_drop_capital_span')]
    if not glyphs:
        return None,[]
    b=geo.bounds(glyphs); base=row_baseline(row); size=geo.size(glyphs)
    # Fraction bars and table grid lines are not underlining evidence.
    if any(coverage(b,box)>=ctx.params['layout_detector']['native_graphic_coverage']
           for box in layout_boxes(ctx,'table','image','chart','display_formula','inline_formula')):
        return None,[]
    candidates=[g for g in (underline_rules(ctx) if rules is None else rules)
                if base<=g['bbox'][1]<=g['bbox'][3]<=base+.35*size
                and geo.overlap(b,g['bbox'],0) and g['bbox'][2]-g['bbox'][0]<=b[2]-b[0]+size]
    covered=sum(any(geo.overlap(g['bbox'],r['bbox'],0)>=.5*(g['bbox'][2]-g['bbox'][0])
                    for r in candidates) for g in glyphs)
    return covered/len(glyphs),[g['id'] for g in candidates]


## @brief Describe physical typography, layout and recognition clues for one line.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @param rules Eligible physical rules in the same local scope.
# @return Provisional physical line profile with its glyph IDs and measured properties.
def line_profile(ctx,row,rules=None):
    glyphs=[g for g in row if visible_profile_glyph(g)]
    value=plain(ctx,row); b=geo.bounds(row)
    q=typography_profile(glyphs,ctx.params)
    math_count=sum(any(unicodedata.category(c)=='Sm' or c in ctx.params['_delimiter_extenders']
                       for c in glyph_value(g)) for g in glyphs)
    ops=sum(bool(operator_prefix(ctx,row[i:])[0]) for i,g in enumerate(row)
            if glyph_value(g)[0] in ctx.params['_operator_index'])
    proposal_ids=[i for i,p in enumerate(ctx.page.get('layout_proposals',[]))
                  if geo.overlap(b,p['bbox'],0) and geo.overlap(b,p['bbox'],1)]
    base=row_baseline(row); size=q['dominant_font_size'] or geo.size(row)
    displaced=[g for g in glyphs if not g.get('_drop_capital_span') and g.get('size',0)<.9*size
               and abs(geo.baseline(g)-base)>.15*size]
    cap=next((g for g in row if g.get('_drop_capital_span')),None)
    marker=marker_match(ctx,row)
    note_marker=marker_match(ctx,row,footnote=True)
    under,under_ids=line_underline(ctx,row,rules)
    near_rules=[r for r in rules or [] if geo.overlap(b,r['bbox'],0) and geo.gap(b,r['bbox'],1)<=size]
    if not hasattr(ctx,'_profile_images'):
        ctx._profile_images=[g for g in ctx.objects.values() if g['kind']=='images']
    image_ids=[g['id'] for g in ctx._profile_images if g['id'] in ctx.scope_ids and geo.overlap(b,g['bbox'],0) and geo.gap(b,g['bbox'],1)<=size]
    return dict(q,id='line:'+row[0]['id'],glyph_ids=[g['id'] for g in row],bbox=b,baseline=base,
                baseline_gap=None,gap=None,direction=row[0].get('dir',[1,0]),glyph_count=len(glyphs),
                word_count=len(value.split()),starts_with_marker=bool(marker),
                item_marker_evidence=dict(text=marker.group().strip(),end=marker.end()) if marker else None,
                footnote_marker_evidence=dict(text=note_marker.group().strip(),end=note_marker.end()) if note_marker else None,
                starts_with_uppercase=bool(value and value[0].isupper()),
                ends_with_punctuation=value[-1] if value and unicodedata.category(value[-1]).startswith('P') else None,
                ends_with_hyphen=value.endswith(('-', '‐','‑')),caption_marker=bool(caption_start(ctx,row)),
                run_count=len(row_runs(ctx,row)),maths_symbol_count=math_count,maths_operator_count=ops,
                maths_symbol_fraction=math_count/len(glyphs) if glyphs else None,
                has_subscripts=any(geo.baseline(g)>base for g in displaced),
                has_superscripts=any(geo.baseline(g)<base for g in displaced),
                has_fraction_bars=any(r['bbox'][1]<base and b[1]<r['bbox'][1]<b[3] for r in near_rules
                                      if any(ctx.page['layout_proposals'][i]['label'] in ('inline_formula','display_formula')
                                             for i in proposal_ids)),
                layout_proposal_ids=proposal_ids,nearby_rule_ids=[r['id'] for r in near_rules],nearby_image_ids=image_ids,
                underline_fraction=under,underline_path_ids=under_ids,
                drop_capital_id=cap['id'] if cap else None,drop_capital_span=cap['_drop_capital_span'] if cap else None)


## @brief Measure a paragraph's physical evidence, without committing ownership.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @param lines Ordered line profiles or semantic lines.
# @return Provisional physical paragraph profile.
def paragraph_profile(rows,params,lines=None):
    """Measure a paragraph's physical evidence, without committing ownership."""
    glyphs=[g for r in rows for g in r if visible_profile_glyph(g)]
    baselines=[row_baseline(r) for r in rows]
    pitches=[b-a for a,b in zip(baselines,baselines[1:]) if b>a]
    starts=[geo.bounds(r)[0] for r in rows]
    cap=next((g for g in rows[0] if g.get('_drop_capital_span')),None)
    comparisons=starts[cap['_drop_capital_span']:] if cap else starts[1:]
    under=[(q['underline_fraction'],q['glyph_count']) for q in lines or [] if q['underline_fraction'] is not None]
    denom=sum(n for _,n in under)
    return dict(typography_profile(glyphs,params),
                line_spacing=median(pitches) if pitches else None,paragraph_spacing=None,gap=None,
                first_line_indent=starts[0]-median(comparisons) if comparisons else None,
                line_count=len(rows),glyph_count=len(glyphs),bbox=geo.bounds(list_flat(rows)),
                starts_with_marker=bool(lines and lines[0].get('starts_with_marker')),
                hanging_continuation=bool(len(rows)>1 and comparisons and starts[0]<median(comparisons)),
                line_ids=[q['id'] for q in lines] if lines is not None else None,
                underline_fraction=sum(v*n for v,n in under)/denom if denom else None,
                drop_capital_id=cap['id'] if cap else None)


## @brief Store one gap per boundary and a robust typical gap for similar prose.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param profiles Provisional physical profiles used for comparison or reuse.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return None; effects are applied to the explicitly provided state or destination.
def paragraph_gaps(profiles,params):
    """Store one gap per boundary and a robust typical gap for similar prose."""
    tol=params['paragraph']['minimum_relative_font_size_difference']
    ## @brief Compare typography or geometry for the current local grouping decision.
    # @details This stage records provisional physical evidence; the grammatical parser remains
    #   responsible for semantic ownership.
    # @param a First input object, bounding box or scalar for the comparison.
    # @param b Second input object, bounding box or scalar for the comparison.
    # @return Boolean compatibility decision for the compared local records.
    def similar(a,b):
        s,t=a['dominant_font_size'],b['dominant_font_size']
        return bool(s and t and a['dominant_font_name']==b['dominant_font_name'] and geo.relative_difference(s,t)<tol)
    for a,b in zip(profiles,profiles[1:]):
        a['gap']=b['bbox'][1]-a['bbox'][3]
    peers=defaultdict(builtins.list)
    for p,q in zip(profiles,profiles[1:]):
        if p['gap']>=0 and similar(p,q):
            peers[p['dominant_font_name']].append(p)
    values={}
    for a in profiles:
        key=a['dominant_font_name'],a['dominant_font_size']
        if key not in values:
            gaps=[p['gap'] for p in peers[key[0]] if similar(a,p)]
            values[key]=median(gaps) if gaps else None
        a['paragraph_spacing']=values[key]


## @brief Hash the physical evidence schema revision and recognition parameters.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return Stable digest identifying the physical-profile schema and parameters.
def profile_signature(params):
    return hashlib.sha256(json.dumps(dict(profile_revision=9,parameters={k:v for k,v in params.items() if not k.startswith('_')}),
                                    sort_keys=True).encode()).hexdigest()


## @brief Check whether stored physical evidence is valid for the current parameters.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Boolean indicating whether saved physical evidence matches the current profile signature.
def profiles_current(ctx):
    if not hasattr(ctx,'_profiles_current'):
        ctx._profiles_current=(not ctx.page.get('_profiles_invalid') and
                               ctx.page.get('profile_signature')==profile_signature(ctx.params))
    return ctx._profiles_current


## @brief Index current line profiles by IDs and physical glyph membership.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Mapping of line identifiers to current profiles.
def saved_line_index(ctx):
    if not hasattr(ctx,'_saved_lines'):
        valid=profiles_current(ctx)
        ctx._saved_lines={q['id']:q for q in ctx.page.get('line_profiles',[]) if valid}
        ctx._saved_rows={tuple(q['glyph_ids']):q for q in ctx._saved_lines.values()}
    return ctx._saved_lines


## @brief Recover a provisional physical column profile only if it matches the scope.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param col Physical column or its local profile.
# @param glyphs Physical glyph records or reference glyphs to inspect.
# @return Tuple of the computed values in the order established by the implementation.
def saved_column(ctx,col,glyphs):
    index=saved_line_index(ctx)
    if not index:
        return None,None
    for saved in ctx.page.get('paragraph_profiles',[]):
        if saved['column_bbox']!=geo.bounds(col) or saved['glyph_count']!=len(glyphs):
            continue
        if saved.get('other_ids')!=sorted(g['id'] for g in col if g['kind']!='glyphs' or not horizontal(g)):
            continue
        lines=[index.get(k) for k in saved.get('line_ids',[])]
        if not lines or any(q is None for q in lines):
            continue
        ids=[k for q in lines for k in q['glyph_ids']]
        if len(ids)==len(glyphs) and set(ids)=={g['id'] for g in glyphs}:
            return saved,lines
    return None,None


## @brief Retrieve the saved line evidence for exactly the supplied physical row.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @return Matching physical line profile or None if the glyph membership changed.
def line_evidence(ctx,row):
    saved_line_index(ctx)
    return ctx._saved_rows.get(tuple(g['id'] for g in row))


## @brief Reuse exact physical evidence; otherwise measure the current column.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param col Physical column or its local profile.
# @param use_saved Whether existing valid provisional profiles may be reused.
# @param store_lines Optional destination list for provisional physical line profiles.
# @return Provisional paragraph profiles for the column.
def column_profiles(ctx,col,use_saved=True,store_lines=None):
    """Reuse exact physical evidence; otherwise measure the current column."""
    glyphs=[g for g in col if g['kind']=='glyphs' and horizontal(g)]
    if not glyphs:
        return []
    if use_saved:
        saved,_=saved_column(ctx,col,glyphs)
        if saved is not None:
            return saved['paragraphs']
    with ctx.scope(col):
        rows=block_rows(ctx,glyphs)
        normal=normal_spacing(rows,geo.size(glyphs),ctx.params['geometry'],ctx.params['grouping']['gap_multiplier'])
        rules=underline_rules(ctx) if store_lines is not None else None
        lines=[line_profile(ctx,r,rules) for r in rows] if store_lines is not None else None
        if lines is not None:
            for a,b in zip(lines,lines[1:]):
                a['gap']=b['bbox'][1]-a['bbox'][3]
                a['baseline_gap']=b['baseline']-a['baseline']
            store_lines.extend(lines)
            ctx._saved_rows.update((tuple(q['glyph_ids']),q) for q in lines)
        profiles=[]; pos=0
        while rows:
            selected=paragraph_extent(ctx,rows,normal)
            profiles.append(paragraph_profile(selected,ctx.params,lines[pos:pos+len(selected)] if lines is not None else None))
            pos+=len(selected)
            rows=rows[len(selected):]
    paragraph_gaps(profiles,ctx.params)
    return profiles


## @brief Persist non-owning, provisional line and paragraph evidence.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param page Physical page record containing original objects and displayed geometry.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return Provisional column paragraph profiles; also updates the page evidence.
def physical_paragraph_profiles(page,params):
    """Persist non-owning, provisional line and paragraph evidence."""
    geo.prepare_glyph_layout(page,params)
    # Never consult provisional region/figure evidence from an earlier pass.
    for key in ('physical_regions','outside_ids','figure_candidates'):
        page.pop(key,None)
    ctx=PhysicalContext(page,params)
    # OCR can change Unicode/style while keeping identical occurrence IDs.
    # A regeneration must never consult the former page's line evidence.
    ctx._saved_lines={}; ctx._saved_rows={}
    from table_profiles import table_profiles
    outside=outside_items(ctx)
    page['outside_ids']=sorted(outside)
    with ctx.scope([g for g in ctx.available() if g['id'] not in outside]):
        page['table_profiles']=table_profiles(ctx)
    # Persist detached figure membership before line/paragraph grouping:
    # the leading label must not become part of a preceding body paragraph.
    from layout_entities import figure_proposals, figure_membership
    from table_profiles import shared_table_rules
    page['shared_table_rule_ids']=shared_table_rules(ctx,page.get('table_profiles',[]))
    page['figure_candidates']=figure_proposals(ctx)
    figure_evidence=figure_membership(ctx,page['figure_candidates'])
    page['recognition_candidates']=dict(page.get('recognition_candidates',{}),figure=figure_evidence)
    remaining=[g for g in ctx.available() if g['id'] not in outside]
    all_lines=[]; result=[]; regions=[]
    while remaining:
        cols=region_columns(ctx,remaining,split_typography=False)
        if not cols:
            break
        regions.append([[g['id'] for g in col] for col in cols])
        for col in cols:
            lines=[]; profiles=column_profiles(ctx,col,use_saved=False,store_lines=lines)
            if profiles:
                all_lines.extend(lines)
                result.append(dict(column_bbox=geo.bounds(col),glyph_count=sum(g['kind']=='glyphs' and horizontal(g) for g in col),
                                   other_ids=sorted(g['id'] for g in col if g['kind']!='glyphs' or not horizontal(g)),
                                   line_ids=[q['id'] for q in lines],paragraphs=profiles))
        assigned={g['id'] for col in cols for g in col}
        if not assigned:
            break
        remaining=[g for g in remaining if g['id'] not in assigned]
    page['physical_regions']=regions if not remaining else []
    page['line_profiles']=all_lines
    # Non-owning candidates: annotations reference existing physical evidence.
    # An absent candidate never precludes recognition using native geometry.
    table_ids={k for q in page.get('table_profiles',[]) for k in q.get('rule_ids',[])}
    page['recognition_candidates']={
        'table':[{'id':q['id'],'bbox':q['bbox'],'evidence':'table_profile'}
                 for q in page.get('table_profiles',[]) if q.get('rows')],
        'figure':figure_evidence,
        'list_item':[{'line_id':q['id'],'evidence':q['item_marker_evidence']}
                     for q in all_lines if q.get('item_marker_evidence')],
        'footnote':[{'line_id':q['id'],'evidence':q['footnote_marker_evidence']}
                    for q in all_lines if q.get('footnote_marker_evidence')],
        'horizontal_separator':[{'path_id':g['id'],'bbox':g['bbox'],'kind':'horizontal_rule'}
            for g in ctx.available('paths') if g['id'] not in table_ids and rule_like(ctx,g,geo.size(ctx.available('glyphs')))],
    }
    for column in result:
        for a,b in zip(column['paragraphs'],column['paragraphs'][1:]):
            gap=a.get('gap'); typical=a.get('paragraph_spacing')
            if gap is not None and gap>ctx.params['grouping']['gap_multiplier']*max(
                    typical or 0,a.get('dominant_font_size') or 1):
                page['recognition_candidates']['horizontal_separator'].append(
                    {'kind':'vertical_gap','bbox':[a['bbox'][0],a['bbox'][3],a['bbox'][2],b['bbox'][1]],
                     'gap':gap,'paragraph_spacing':typical})
    # V4 formula rectangles can localise a grid which would otherwise be
    # obscured by unrelated neighbouring prose. Store only physical IDs and
    # evidence, leaving syntax and object ownership to the maths parser.
    from table_profiles import array_candidates,truth_table_evidence,native_equation_windows
    candidates=page['recognition_candidates']['mathematical_array']=[]
    glyphs=ctx.available('glyphs')
    scopes=[(formula_members(ctx,glyphs,box),True,False)
            for box in layout_boxes(ctx,'display_formula','inline_formula')]
    scopes.extend(([g for g in glyphs if box_contains_center(g,box)],True,True) for box in layout_boxes(ctx,'table'))
    # Native equation windows are restricted to one already identified column.
    # They supplement, not override, the detector's existing formula scopes.
    # Use profile identities, not guessed page-wide line coordinates,
    # so native equation discovery cannot cross sibling columns.
    index={q['id']:q for q in all_lines}
    for column in result:
        local_rows=[[ctx.objects[k] for k in index[line]['glyph_ids']]
                    for line in column['line_ids'] if line in index]
        local_rows=[r for r in local_rows if r]
        for members in native_equation_windows(ctx,local_rows):
            if not any({g['id'] for g in members}<={g['id'] for g in proposal}
                       for proposal,_,_ in scopes):
                # Only add a native window when a detector proposal
                # does not already cover the entire window.
                scopes.append((members,True,False))
    # Also allow native fenced arrays without V4. Use local fence windows,
    # not the entire physical sheet or across an unrelated column.
    from physical_brackets import is_delimiter,delimiter,fence_bounds
    typical=geo.size(glyphs)
    for g in glyphs:
        if not is_delimiter(ctx,g) or (geo.size([g])<1.6*typical and g.get('unicode') not in ctx.params['_delimiter_extenders'] and not any(g.get('unicode') in parts for parts in ctx.params['maths']['delimiter_components'].values())):
            continue
        token=delimiter(ctx,glyphs,g)
        if not token or token[1][0] is not g:
            continue
        b=fence_bounds(token[1]); z=typical
        if b[3]-b[1]<1.65*z:
            continue
        xlim=page['width']/2 if page['width']>page['height'] and b[0]<page['width']/2 else page['width']
        xmin=page['width']/2 if page['width']>page['height'] and b[0]>=page['width']/2 else 0
        local=[q for q in glyphs if xmin<=centre(q,0)<=xlim and b[1]-.3*z<=centre(q,1)<=b[3]+.3*z]
        scopes.append((local,False,False))
    rules=maths_rules(ctx) if scopes else []
    for members,unfenced,truth_only in scopes:
        if not members:
            continue
        box=geo.bounds(members); margin=geo.size(members)*.3
        local_rules=[r for r in rules if geo.contains(box,r['bbox'],margin)]
        with ctx.scope(members+local_rules):
            for left,right,cells in array_candidates(ctx,members,unfenced):
                if truth_only and not truth_table_evidence(cells):
                    continue
                left_ids=[g['id'] for g in left[1]] if left else []
                right_ids=[g['id'] for g in right[1]] if right else []
                # Publish only physical IDs and anchor extents. Do not
                # insert semantic MathML into physical.json.
                rows=[[[g['id'] for g in cell] for cell in row] for row in cells]
                refs=left_ids+right_ids
                ids=refs+[k for row in rows for cell in row for k in cell]
                if set(ids) not in [set(q['glyph_ids']) for q in candidates]:
                    candidates.append(dict(delimiter_ids=refs,left_ids=left_ids,right_ids=right_ids,
                                           left_symbol=left[0] if left else None,right_symbol=right[0] if right else None,
                                           cells=rows,spans=getattr(cells,'spans',[]),glyph_ids=ids,source='physical_grid',bbox=geo.bounds([ctx.objects[k] for k in ids])))
    # Other candidate kinds can be prepared incrementally without making
    # their absence a negative grammatical decision.
    page['recognition_candidates'].setdefault('heading',[])
    page['recognition_candidates'].setdefault('header',[])
    page['recognition_candidates'].setdefault('footer',[])
    from physical_urls import recognise
    page['recognition_candidates']['url']=recognise(ctx,result,all_lines,word_gap,glyph_value)
    page['profile_signature']=profile_signature(params)
    page['geometry_profile']=1
    page.pop('_profiles_invalid',None)
    return result


## @brief Test horizontal separation relative to glyph size and baseline agreement.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param a First input object, bounding box or scalar for the comparison.
# @param b Second input object, bounding box or scalar for the comparison.
# @return Boolean result of the stated condition.
def word_gap(ctx,a,b):
    return (not glyph_value(a).isspace() and not glyph_value(b).isspace()
            and abs(geo.baseline(a)-geo.baseline(b))<=ctx.params["geometry"]["word_baseline_tolerance"]*max(a.get('size',1),b.get('size',1))
            and geo.gap(a['bbox'],b['bbox'],0)>ctx.params["geometry"]["word_gap_em"]*max(a.get('size',1),b.get('size',1)))



## @brief Identify a Roman prose connective embedded in a mathematical sequence.
# @details Words are distinct from italic mathematical variables. Requiring
#   a complete word prevents taking the start of a longer variable or name.
# @param ctx Current physical context.
# @param gs Ordered remaining glyphs.
# @return Complete connective glyphs or an empty list.
def roman_connective(ctx,gs):
    run=[]
    for g in gs:
        v=glyph_value(g)
        if not v.isascii() or not v.isalpha() or glyph_style(g,'italic',2) or (run and word_gap(ctx,run[-1],g)):
            break
        run.append(g)
    return run if ''.join(glyph_value(g) for g in run).lower() in ('or','and','if','as','for','when','where') else []


## @brief Refine a detector's formula membership at ordinary word boundaries.
# @details Rectangular proposals may slice a prose word. Never move part of
#   an upright alphabetic word into maths; reject clipped whole words
#   while preserving mathematical glyphs.
# @param ctx Current physical context.
# @param gs All glyphs in the inherited scope.
# @param box Detector formula bounding box.
# @return Selected physical glyph records in the corrected scope.
def formula_members(ctx,gs,box):
    selected={g['id'] for g in gs if box_contains_center(g,box)}
    for row in geo.baseline_rows(gs,ctx.params['geometry']['baseline_tolerance']):
        words=[]; run=[]
        for g in row:
            v=glyph_value(g)
            if not (v.isascii() and v.isalpha() and not glyph_style(g,'italic',2)) or (run and word_gap(ctx,run[-1],g)):
                if run:
                    words.append(run);run=[]
            if v.isascii() and v.isalpha() and not glyph_style(g,'italic',2):
                run.append(g)
        if run:words.append(run)
        for word in words:
            ids={g['id'] for g in word}
            if len(word)>1 and ids&selected and not ids<=selected:
                selected-=ids
        # A clipped closing fence is not prose punctuation. Recover it
        # only when the selected run contains its unmatched opening fence
        # and the very next glyph is exactly the expected closer.
        positions=[i for i,g in enumerate(row) if g['id'] in selected]
        if positions and positions==list(range(positions[0],positions[-1]+1)):
            stack=[]
            pairs={'(':')','[':']','{':'}'}
            for i in positions:
                value=glyph_value(row[i])
                if value in pairs:
                    stack.append(pairs[value])
                elif stack and value==stack[-1]:
                    stack.pop()
            j=positions[-1]+1
            while stack and j<len(row) and glyph_value(row[j])==stack[-1] and not word_gap(ctx,row[j-1],row[j]):
                selected.add(row[j]['id']);stack.pop();j+=1
    return [g for g in gs if g['id'] in selected]


## @brief Reconstruct a plain-text view of physical glyphs for evidence tests.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @return Text reconstructed from the physical sequence with inferred word gaps.
def plain(ctx,gs):
    return ''.join((' ' if i and word_gap(ctx,gs[i-1],g) else '')+glyph_value(g)
                   for i,g in enumerate(gs)).strip()



## @brief Vector ink or an expanded, one-pixel monochrome image mask.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @return Boolean result of the stated condition.
def rule_candidate(g):
    """Vector ink or an expanded, one-pixel monochrome image mask."""
    return (g['kind']=='paths' and visible_ink(g) or
            g['kind']=='images' and g.get('width')==g.get('height')==1
            and g.get('bpc')==1 and g.get('colorspace')==0)



## @brief Find eligible thin physical rules in the currently available maths scope.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return List of resulting values in the order established by the implementation.
def maths_rules(ctx):
    return [g for g in ctx.available() if rule_candidate(g)]



## @brief Check relative glyph sizes for script attachment eligibility.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param g Physical glyph or object to inspect.
# @param parent Parent element or context used for inherited constraints.
# @return Boolean result of the stated condition.
def script_size(ctx,g,parent):
    return geo.size([g])<=geo.size([parent])*(1+ctx.params['scripts']['maximum_relative_size_increase'])



## @brief Partition a physical row into candidate horizontal runs.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @return Physical glyph groups split by significant horizontal gaps.
def row_runs(ctx,row):
    return geo.split_runs(sorted(row,key=lambda g:g['bbox'][0]),ctx.params['geometry']['run_gap_em'])



## @brief Whitespace, invisible text, PDF clipping/group metadata are not ink.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @return Boolean result of the stated condition.
def visible_ink(g):
    """Whitespace, invisible text, PDF clipping/group metadata are not ink."""
    if g['kind']=='glyphs':
        return g.get('type')!=3 and not g.get('empty_ink') and not (g.get('unicode') or '').isspace()
    return g['kind']!='paths' or g.get('type') not in ('clip','group')



## @brief Detect persistent centred pair/quad corridors by physical-sheet orientation.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param sources Physical sheet records from the input document.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return Per-sheet (rows, columns) arrangements and scanned raster ink evidence.
def spread_document(sources,params):
    """Select persistent centred gutters for each physical-page orientation.

    A pair reverses orientation (landscape: left/right; portrait: top/bottom).
    A quad preserves orientation. Only evidence found on *every occupied sheet*
    of the same orientation is accepted. Return per-sheet grid arrangements and
    optional scanned-page raster envelopes; no semantic page rules live here.
    """
    by_orientation={True:[],False:[]}
    for source in sources:
        by_orientation[source['width']>source['height']].append(source)
    arrangements={}; rasters={}
    min_fraction=params['geometry']['imposition_min_gutter_fraction']

    def evidence(source,arrangement):
        w,h=source['width'],source['height']
        objects=list(PhysicalContext(source,params).objects.values())
        items=[g for g in objects if visible_ink(g)]
        raster=None
        if len(items)==1 and items[0]['kind']=='images':
            measured=geo.raster_grid(source,items[0],
                            params['geometry']['raster_white_fraction'],arrangement)
            if measured is not None:
                raster=(items[0],measured)
                boxes=[b for b in measured if b is not None]
            else:
                boxes=[items[0].get('ink_bbox',items[0]['bbox'])]
        else:
            boxes=[g.get('ink_bbox',g['bbox']) for g in items]
        glyphs=[g for g in items if g['kind']=='glyphs']
        return boxes,raster,geo.size(glyphs),glyphs,items

    def persistent(group,arrangement):
        rows,columns=arrangement
        axes=[(0,columns),(1,rows)]
        corridors={axis:[0.,1.] for axis,count in axes if count==2}
        occupied=set(); scanned={}; active=False; minimum=0.
        substantive=[False,False] if arrangement==(2,1) else None
        for source in group:
            w,h=source['width'],source['height']
            boxes,raster,em,glyphs,items=evidence(source,arrangement)
            if not boxes:
                continue  # A wholly blank sheet is not positive evidence.
            active=True
            if raster is not None:
                scanned[source['number']]=raster
            if substantive is not None:
                # Portrait sheets can have a large body/footer gap. A genuine
                # vertical pair needs independent substantial content on both
                # halves, not a running header or isolated page number.
                if raster is not None:
                    for half,box in enumerate(raster[1]):
                        if (box and
                                box[2]-box[0]>w*params['geometry']['imposition_raster_min_width_fraction'] and
                                box[3]-box[1]>h*params['geometry']['imposition_raster_min_height_fraction']):
                            substantive[half]=True
                else:
                    by_line={}
                    for g in glyphs:
                        b=g.get('ink_bbox',g['bbox'])
                        mid=(b[1]+b[3])/2
                        half=int(mid>=h/2)
                        key=(half,round(mid/max(1.,em*.7)))
                        by_line.setdefault(key,[]).append(g)
                    for half in (0,1):
                        if sum(len(members)>=params['geometry']['imposition_min_line_glyphs']
                               for (group,_),members in by_line.items()
                               if group==half)>=params['geometry']['imposition_min_substantive_lines']:
                            substantive[half]=True
                    # Graphical-only logical pages are also possible; a
                    # substantial independently bounded native image counts.
                    for g in items:
                        if g['kind']!='images':
                            continue
                        b=g.get('ink_bbox',g['bbox'])
                        half=int((b[1]+b[3])/2>=h/2)
                        if (half*h/2<=b[1] and b[3]<=(half+1)*h/2 and
                                b[2]-b[0]>w*params['geometry']['imposition_raster_min_width_fraction'] and
                                b[3]-b[1]>h*params['geometry']['imposition_raster_min_height_fraction']):
                            substantive[half]=True
            for axis,(left,right) in corridors.items():
                dimension=(w,h)[axis]
                minimum=max(minimum,min_fraction,
                    params['geometry']['column_gutter_em']*em/dimension)
                for b in boxes:
                    a,z=b[axis]/dimension,b[axis+2]/dimension
                    if z<=0 or a>=1:
                        continue
                    if a<.5<z:
                        return None
                    if z<=.5:
                        left=max(left,z)
                    else:
                        right=min(right,a)
                corridors[axis]=[left,right]
            for b in boxes:
                x=(b[0]+b[2])/2/w
                y=(b[1]+b[3])/2/h
                occupied.add((int(y>=.5) if rows==2 else 0,
                              int(x>=.5) if columns==2 else 0))
        # A 2x2 sheet need not populate all four slots. Evidence from both
        # rows and both columns suffices to establish the grid; a lone
        # occupied row/column is indistinguishable from a simpler layout.
        enough=(len({r for r,c in occupied})==2 and len({c for r,c in occupied})==2
                if arrangement==(2,2) else len(occupied)==rows*columns)
        if (not active or not enough or
                (substantive is not None and not all(substantive)) or
                any(right-left<minimum or not left<=.5<=right
                    for left,right in corridors.values())):
            return None
        return scanned

    for landscape,group in by_orientation.items():
        if not group:
            continue
        quad=persistent(group,(2,2))
        if quad is not None:
            chosen=(2,2); scanned=quad
        else:
            pair=(1,2) if landscape else (2,1)
            # The child pages must have the opposite orientation.
            if any((s['width']/pair[1]>s['height']/pair[0])==landscape
                   for s in group):
                continue
            scanned=persistent(group,pair)
            if scanned is None:
                continue
            chosen=pair
        for source in group:
            arrangements[source['number']]=chosen
            if source['number'] in scanned:
                rasters[source['number']]=scanned[source['number']]
    return arrangements,rasters


def logical_scopes(ctx,arrangement,raster=None):
    """One disjoint, rectangular logical scope per occupied grid cell."""
    w,h=ctx.page['width'],ctx.page['height']
    rows,columns=arrangement
    if (rows,columns)==(1,1):
        return [ctx],[]
    groups=[[] for _ in range(rows*columns)]
    sheet_only=[]
    for g in ctx.objects.values():
        if raster and g['id']==raster[0]['id']:
            sheet_only.append(g)
            continue
        x,y,X,Y=g.get('ink_bbox',g['bbox'])
        # Objects crossing a recognised centre must never be given to
        # multiple logical pages. Non-ink PDF scaffolding belongs to the sheet.
        if (columns==2 and x<w/2<X) or (rows==2 and y<h/2<Y):
            sheet_only.append(g)
            continue
        col=min(columns-1,max(0,int((x+X)/2/w*columns)))
        row=min(rows-1,max(0,int((y+Y)/2/h*rows)))
        groups[row*columns+col].append(g)
    scopes=[]
    for i,items in enumerate(groups):
        row,col=divmod(i,columns)
        left,right=w*col/columns,w*(col+1)/columns
        top,bottom=h*row/rows,h*(row+1)/rows
        box=raster[1][i] if raster else None
        occupied=box is not None or any(visible_ink(g) for g in items)
        if not occupied:
            sheet_only.extend(items)
            continue
        scope=ctx.logical_page(items,left,right,ctx.page['number'],top,bottom)
        scope.page['offset']=[left,top]
        scope.page['logical_slot']=i
        if box is not None:
            scope.page['raster_bbox']=[box[0]-left,box[1]-top,box[2]-left,box[3]-top]
        scopes.append(scope)
    return (scopes,sheet_only) if scopes else ([ctx],[])


## @brief Return the centre coordinate of a physical glyph or object.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @param axis Coordinate index: zero for horizontal, one for vertical.
# @return Physical object centre coordinate or coordinates.
def centre(g,axis):
    b=g['bbox']
    return (b[axis]+b[axis+2])/2



## @brief Physical text runs, not grammatical lines or script attachments.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @return List of resulting values in the order established by the implementation.
def page_runs(ctx,items):
    """Physical text runs, not grammatical lines or script attachments."""
    rows=geo.baseline_rows([g for g in items if g['kind']=='glyphs' and horizontal(g)],
                           ctx.params['geometry']['baseline_tolerance'])
    return [r for row in rows for r in row_runs(ctx,row) if r]



## @brief Only fully off-page objects and narrow marginal decorations.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Physical IDs outside usable logical content.
def outside_items(ctx):
    """Only fully off-page objects and narrow marginal decorations."""
    items=ctx.available()
    if 'outside_ids' in ctx.page and len(items)==len(ctx.objects) and profiles_current(ctx):
        return set(ctx.page['outside_ids'])
    runs=page_runs(ctx,items)
    s=geo.size([g for g in items if g['kind']=='glyphs' and horizontal(g)])
    h,w=ctx.page['height'],ctx.page['width']
    p=ctx.params['geometry']; factor=ctx.params['grouping']['gap_multiplier']
    wide=[geo.bounds(r) for r in runs if geo.bounds(r)[2]-geo.bounds(r)[0]>=w*p['layout_min_run_fraction']]
    left=min((b[0] for b in wide),default=0); right=max((b[2] for b in wide),default=w)
    # Preserve partially visible figure ink. Only fully off-page objects and
    # clear marginal decoration (a tall strip or narrow edge tab) are left
    # outside layout. Rotated labels inside figures are ordinary column ink.
    ## @brief Calculate the side of the reference baseline or operator.
    # @details This stage records provisional physical evidence; the grammatical parser remains
    #   responsible for semantic ownership.
    # @param g Physical glyph or object to inspect.
    # @return Boolean result of the stated condition.
    def side(g):
        b=g['bbox']
        return b[2]<left-s or b[0]>right+s
    margin_graphics=[g for g in items if g['kind']!='glyphs' and side(g) and
                     ((g['bbox'][2]-g['bbox'][0]<=w*p['layout_edge_fraction'] and
                       g['bbox'][3]-g['bbox'][1]>h/2) or
                      (g['kind']=='paths' and g.get('fill') is not None and
                       len(g.get('items',[]))==1 and g['items'][0][0]=='re' and
                       g['bbox'][2]-g['bbox'][0]>=factor*s and
                       g['bbox'][2]-g['bbox'][0]<=w*p['layout_edge_fraction'] and
                       g['bbox'][3]-g['bbox'][1]<=h*p['layout_edge_fraction']*2 and
                       (g['bbox'][0]<0 or g['bbox'][2]>w)))]
    outside={g['id'] for g in margin_graphics}
    for g in items:
        b=g['bbox']
        if b[3]<=0 or b[1]>=h or b[2]<=0 or b[0]>=w:
            outside.add(g['id'])
        elif g['kind']=='glyphs' and not horizontal(g) and side(g) and any(
                geo.overlap(b,m['bbox'],0)>0 and geo.overlap(b,m['bbox'],1)>0
                for m in margin_graphics):
            outside.add(g['id'])
    return outside



## @brief Test whether a path has the geometric characteristics of a horizontal separator.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param g Physical glyph or object to inspect.
# @param s Local font or geometric scale in page units.
# @return Boolean result of the stated condition.
def rule_like(ctx,g,s):
    x,y,X,Y=g['bbox']
    p=ctx.params['geometry']
    return g['kind'] in ('paths','images') and visible_ink(g) and X-x>=p['separator_min_width_em']*s and Y-y<=p['separator_max_height_em']*s



## @brief Find sustained adjacent long text runs; return candidate gutter bands.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @return Candidate whitespace intervals separating columns.
def centre_gutters(ctx,items):
    """Find sustained adjacent long text runs; return candidate gutter bands.

    A table's short entries are not evidence for independent reading
    columns. Crossing text and graphics interrupt the local gutter.
    """
    s=geo.size([g for g in items if g['kind']=='glyphs']); p=ctx.params['geometry']
    minimum=ctx.page['width']*p['layout_min_run_fraction']
    runs=[(geo.bounds(r),r) for r in page_runs(ctx,items) if geo.bounds(r)[2]-geo.bounds(r)[0]>=minimum]
    runs.sort(key=lambda pair:pair[0][1])
    pairs=[]
    for i,(a,_) in enumerate(runs):
        for b,_ in runs[i+1:]:
            if b[1]>=a[3]:
                break
            l,r=sorted((a,b),key=lambda box:box[0])
            if r[0]-l[2]>=p['column_gutter_em']*s and not any(
                    l[2]<=c[0] and c[2]<=r[0] and c[1]<min(a[3],b[3]) and c[3]>max(a[1],b[1])
                    for c,_ in runs):
                pairs.append((l[2],r[0],min(a[1],b[1]),max(a[3],b[3])))
    if not pairs:
        return []
    # Sweep interval endpoints instead of comparing every pair with every
    # other pair. Test the strongest coordinates first, locally in y.
    coordinates=sorted({x for a,b,_,_ in pairs for x in (a,b)})
    scores=[]
    for a,b in zip(coordinates,coordinates[1:]):
        x=(a+b)/2
        supporting=[v for v in pairs if v[0]<x<v[1]]
        if len(supporting)>=p['layout_min_gutter_rows']:
            scores.append((len(supporting),b-a,x,supporting))
    if not scores:
        return []
    # Select distinct simultaneously supported gutters. The first coordinate
    # is the strongest; its evidence is removed before looking for another.
    result=[]; used=[]
    for _,__,x,supporting in sorted(scores,reverse=True):
        if any(a<x<b for a,b in used):
            continue
        lo=max(a for a,b,_,_ in supporting); hi=min(b for a,b,_,_ in supporting)
        used.append((lo,hi))
        crossing=[b for b,_ in runs if b[0]<x<b[2]]
        crossing.extend(g['bbox'] for g in items if g['kind']!='glyphs' and
                        g['bbox'][0]<x<g['bbox'][2])
        bands=[]
        for a,b,y,Y in sorted(supporting,key=lambda v:v[2]):
            if any(c[1]<Y and c[3]>y for c in crossing):
                continue
            if bands and y-bands[-1][1]<=ctx.params['grouping']['gap_multiplier']*s and not any(c[1]<y and c[3]>bands[-1][1] for c in crossing):
                bands[-1][1]=max(bands[-1][1],Y);bands[-1][2]+=1
            else:
                bands.append([y,Y,1])
        for y,Y,count in bands:
            if count>=p['layout_min_gutter_rows']:
                result.append((y,Y,x,count))
        # Overlapping candidate intervals are competing descriptions of the
        # same gutter; don't emit multiple boundaries within that interval.
        used.extend((a,b) for a,b,_,_ in supporting)
    return sorted(result)



## @brief Column scopes of the first contiguous region of the remaining body.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @param split_typography Whether to allow typography transitions to split a region.
# @return Candidate columns of the current vertical layout region.
def region_columns(ctx,items,split_typography=True):
    """Column scopes of the first contiguous region of the remaining body."""
    regions=ctx.page.get('physical_regions',[])
    if regions and profiles_current(ctx):
        ids={g['id'] for g in items}
        remaining=set()
        for region in reversed(regions):
            remaining.update(k for col in region for k in col)
            if len(remaining)>len(ids):
                break
            if remaining==ids:
                cols=[[ctx.objects[k] for k in col] for col in region]
                return typography_region(ctx,cols) if split_typography else cols
    s=geo.size([g for g in items if g['kind']=='glyphs'])
    bands=centre_gutters(ctx,items)
    # A certified physical table is a spanning object for page gutter
    # evidence, not a collection of independent document columns.
    ids={g['id'] for g in items}
    protected=[q['bbox'] for q in ctx.page.get('table_profiles',[]) if q['rows']
               and set(q['glyph_ids'])<=ids]
    for b in protected:
        bands=[piece for y,Y,x,n in bands for piece in
               ([(y,min(Y,b[1]),x,n),(max(y,b[3]),Y,x,n)] if b[0]<x<b[2] and y<b[3] and b[1]<Y else [(y,Y,x,n)])
               if piece[0]<piece[1]]
    bands.sort()
    # Group sustained gutter bands with common vertical extent; column count
    # can change after a full-width object. Evidence is local, not page-wide.
    grouped=[]
    for y,Y,x,count in bands:
        if grouped and y<grouped[-1][1] and Y>grouped[-1][0]:
            g=grouped[-1]
            if all(abs(x-v)>s for v in g[2]):
                g[2].append(x)
            g[0]=min(g[0],y);g[1]=max(g[1],Y)
        else:
            grouped.append([y,Y,[x]])
    # Extend column bands through one-sided lines, except at crossing text
    # or graphical objects. Use whole physical run bounds to avoid splitting
    # a title, caption or a baseline band at a region boundary.
    runs=page_runs(ctx,items)
    shapes=[geo.bounds(r) for r in runs]+[g['bbox'] for g in items if g['kind']!='glyphs']+protected
    top,bottom=geo.bounds(items)[1::2]
    segments=[]; cursor=top
    for index,(y,Y,xs) in enumerate(grouped):
        if Y<=cursor:
            continue
        cross=[b for b in shapes if any(b[0]<x<b[2] for x in xs)]
        before=max((b[3] for b in cross if b[3]<=y),default=cursor)
        after=min((b[1] for b in cross if b[1]>=Y),default=bottom)
        # Unpaired text near a supported band belongs to columns provided
        # it is not separated from them by a substantial vertical gap.
        start=y
        # Extend through contiguous one-sided rows (for example, a formula
        # at the head of the other column). Never cross spanning content.
        while True:
            prior=[b for b in shapes if b[1]<start and b[1]>=before and
                   0<=start-b[3]<=s and not any(b[0]<x<b[2] for x in xs)]
            if not prior:
                break
            start=min(b[1] for b in prior)
        if before==cursor and not any(b[3]<=y and b[1]>=cursor for b in shapes if b in cross):
            # At page start, allow a short one-sided lead-in, not distant art.
            if y-cursor<=ctx.params['grouping']['gap_multiplier']*s:
                start=cursor
        start=max(cursor,start)
        end=min(after,bottom,grouped[index+1][0] if index+1<len(grouped) else bottom)
        if start>cursor:
            segments.append((cursor,start,[]))
        segments.append((start,end,sorted(xs)))
        cursor=end
    if cursor<bottom or not segments:
        segments.append((cursor,bottom,[]))
    # Assignment uses glyph baselines only for evidence, never for ownership;
    # every object is assigned intact by its centre, once. Crossing shapes
    # that would straddle sibling columns make that region single-column.
    region=[]; previous_xs=None
    for j,(y,Y,xs) in enumerate(segments):
        selected=[g for g in items if y<=centre(g,1)<Y or j==len(segments)-1 and centre(g,1)==Y]
        if not selected:
            continue
        if any(g['bbox'][0]<x<g['bbox'][2] for g in selected if g['kind']!='glyphs' for x in xs) or any(b[0]<x<b[2] and y<b[3] and b[1]<Y for b in protected for x in xs):
            xs=[]
        cols=[[] for _ in range(len(xs)+1)]
        for g in selected:
            cols[sum(centre(g,0)>x for x in xs)].append(g)
        cols=[c for c in cols if c]
        if not region:
            region=cols
            previous_xs=xs
        elif len(cols)==len(region) and len(previous_xs)==len(xs) and all(abs(a-b)<=s for a,b in zip(previous_xs,xs)):
            for a,b in zip(region,cols):
                a.extend(b)
        else:
            break
    return typography_region(ctx,region) if split_typography else region



## @brief Split at a shared, unusually large gap followed by sustained new typography.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param cols Columns identified by physical grouping.
# @return Region extent supported by local typography evidence.
def typography_region(ctx,cols):
    """Split at a shared, unusually large gap followed by sustained new typography."""
    if not cols:
        return cols
    cfg=ctx.params['geometry']; tol=ctx.params['paragraph']['minimum_relative_font_size_difference']
    # Graphic labels and captions can have a large typography change without
    # being prose. Keep V4's figure/table/formula scope intact.
    protected=layout_boxes(ctx,'image','chart','figure_title','table','table_title','display_formula')+[q['bbox'] for q in ctx.page.get('table_profiles',[]) if q['rows']]
    protection=ctx.params['layout_detector']['native_graphic_coverage']
    windows=[]
    for col in cols:
        profiles=column_profiles(ctx,col)
        changes=[]
        for i,(a,b) in enumerate(zip(profiles,profiles[1:])):
            s,t=a['dominant_font_size'],b['dominant_font_size']
            if not s or not t or a['line_count']<2:
                continue
            size_change=geo.relative_difference(s,t)>=tol
            font_change=bool(a['dominant_font_name'] and b['dominant_font_name'] and a['dominant_font_name']!=b['dominant_font_name'])
            if not (size_change or font_change):
                continue
            if any(coverage(q['bbox'],box)>=protection for q in (a,b) for box in protected):
                continue
            normal=max(a['line_spacing'] or s,b['line_spacing'] or t,
                       a['paragraph_spacing'] or 0,b['paragraph_spacing'] or 0)
            if a['gap']<max(cfg['margin_gap_em']*min(s,t),cfg['paragraph_spacing_ratio']*normal):
                continue
            # A single-column boundary has no corroborating sibling column.
            if len(cols)==1 and a['gap']<ctx.params['grouping']['gap_multiplier']*normal:
                continue
            count=0
            for q in profiles[i+1:]:
                if not q['dominant_font_size'] or geo.relative_difference(q['dominant_font_size'],t)>=tol:
                    break
                if not size_change and q['dominant_font_name']!=b['dominant_font_name']:
                    break
                count+=q['line_count']
                if count>=cfg['layout_min_gutter_rows']:
                    break
            if count>=cfg['layout_min_gutter_rows']:
                changes.append((a['bbox'][3],b['bbox'][1]))
        windows.append(changes)
    shared=windows[0]
    for candidates in windows[1:]:
        shared=[(max(a,c),min(b,d)) for a,b in shared for c,d in candidates if max(a,c)<min(b,d)]
    for a,b in sorted(shared):
        y=(a+b)/2
        if not any(g['bbox'][1]<y<g['bbox'][3] and visible_ink(g) for col in cols for g in col):
            return [[g for g in col if centre(g,1)<y] for col in cols]
    return cols



## @brief Attach displaced ink to the nearest main band, never bridge two lines.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param glyphs Physical glyph records or reference glyphs to inspect.
# @return Ordered physical rows or merged formula bands for the current grammar scope.
def block_rows(ctx,glyphs):
    """Attach displaced ink to the nearest main band, never bridge two lines."""
    p=ctx.params['geometry']
    atoms=formula_atoms(ctx,glyphs)
    compounds=[(base,items) for _,items,base,op,groups in atoms if groups and op]
    for x,items,base,op,groups in atoms:
        if 'fraction' in groups:
            bar=groups['path'][0]['bbox']; z=geo.size(items)
            neighbours=[g for g in glyphs if g not in items and abs(maths_baseline(ctx,g)-bar[1])<=p['block_line_band_em']*geo.size([g])
                        and geo.gap(g['bbox'],bar,0)<=p['script_join_horizontal_em']*max(z,geo.size([g]))]
            compounds.append(([min(neighbours,key=lambda g:geo.gap(g['bbox'],bar,0))] if neighbours else [min(base,key=lambda g:abs(geo.baseline(g)-bar[1]))],items))
    owned={g['id'] for base,items in compounds for g in items if g not in base}
    bands=geo.baseline_rows([g for g in glyphs if g['id'] not in owned],p['baseline_tolerance'],lambda g:maths_baseline(ctx,g))
    # Long horizontal bands anchor prose; short script bands cannot connect
    # two independent anchors. Process larger bands first.
    anchors=[]
    for r in sorted(bands,key=len,reverse=True):
        b=geo.bounds(r); scale=geo.size(r); baseline=median(maths_baseline(ctx,g) for g in r)
        nearby=[(abs(baseline-y),i) for i,(q,y,z,t) in enumerate(anchors)
                if abs(baseline-y)<=p['block_line_band_em']*max(scale,z)
                and geo.overlap(b,t,1)>0 and geo.gap(b,t,0)<=p['script_gap_em']*max(scale,z)]
        if not nearby:
            # A small recursively displaced band can join an already attached
            # script, but cannot link two ordinary full-size rows.
            nearby=[(abs(baseline-geo.baseline(g)),i) for i,(q,y,z,t) in enumerate(anchors)
                    for g in q if abs(geo.baseline(g)-y)>p['baseline_tolerance']*z
                    and scale<=geo.size([g])*(1+ctx.params['scripts']['maximum_relative_size_increase']) and
                    ctx.params['scripts']['minimum_relative_baseline_displacement']*geo.size([g])<=abs(baseline-geo.baseline(g))<=p['script_max_shift_em']*geo.size([g])
                    and geo.gap(b,g['bbox'],0)<=p['script_gap_em']*geo.size([g])
                    and b[2]-b[0]<=p['script_band_width_em']*scale]
        if nearby:
            anchors[min(nearby)[1]][0].extend(r)
        else:
            anchors.append((r[:],baseline,scale,b))
    for base,items in compounds:
        anchor=next((r for r,_,_,_ in anchors if base[0] in r),None)
        if anchor is not None:
            anchor.extend(g for g in items if g not in anchor)
    rows=[sorted(r,key=lambda g:(g['bbox'][0],geo.baseline(g)))
          for r,y,_,_ in sorted(anchors,key=lambda a:a[1])]
    # A single display region can span disconnected script/fraction bands.
    # Anchor those glyphs together before paragraph boundaries are inferred.
    # The original rows remain available as individual glyph records.
    for proposal in ctx.page.get('layout_proposals',[]):
        if proposal['label']!='display_formula':
            continue
        b=proposal['bbox']
        members=[(i,[g for g in r if box_contains_center(g,b)]) for i,r in enumerate(rows)]
        members=[(i,gs) for i,gs in members if gs]
        if len(members)<2:
            continue
        anchor=max(members,key=lambda q:len(q[1]))[0]
        chosen={g['id'] for _,gs in members for g in gs}
        for i,gs in members:
            if i!=anchor:
                rows[i]=[g for g in rows[i] if g['id'] not in chosen]
        rows[anchor]=sorted([g for g in rows[anchor] if g['id'] not in chosen]+
                            list_flat([gs for _,gs in members]),key=lambda g:(g['bbox'][0],geo.baseline(g)))
        rows=[r for r in rows if r]
    for candidate in ctx.page.get('recognition_candidates',{}).get('mathematical_array',[]):
        ids=set(candidate.get('glyph_ids',[]))
        if not ids or not ids<={g['id'] for r in rows for g in r}:
            continue
        members=[(i,[g for g in r if g['id'] in ids]) for i,r in enumerate(rows)]
        members=[(i,g) for i,g in members if g]
        if len(members)>1:
            anchor=max(members,key=lambda q:len(q[1]))[0]
            for i,gs in members:
                if i!=anchor:
                    rows[i]=[g for g in rows[i] if g['id'] not in ids]
            rows[anchor]=sorted([g for g in rows[anchor] if g['id'] not in ids]+list_flat([g for _,g in members]),key=lambda g:(g['bbox'][0],geo.baseline(g)))
            rows=[r for r in rows if r]
    return attach_drop_capitals(ctx,rows)



## @brief Recalculate profile measures when the grammar changes provisional line membership.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return Paragraph profile of the final line membership.
def recognised_paragraph_profile(ctx,rows):
    lines=[line_evidence(ctx,r) for r in rows]
    if all(q is not None for q in lines):
        return paragraph_profile(rows,ctx.params,lines)
    q=paragraph_profile(rows,ctx.params)
    # Re-measure underlining when grammar changes line membership; do not invent physical line IDs.
    rules=underline_rules(ctx)
    values=[(line_underline(ctx,r,rules)[0],sum(visible_profile_glyph(g) for g in r)) for r in rows]
    valid=[(v,n) for v,n in values if v is not None]
    n=sum(n for _,n in valid)
    q['underline_fraction']=sum(v*n for v,n in valid)/n if n else None
    return q



## @brief Test whether a physical line starts with an explicit figure caption marker.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @return Regular expression match object or None.
def caption_start(ctx,row):
    return re.match(r'^(?:Fig(?:ure)?\.?)\s*\d+(?:[./-]\d+)*(?:[a-z])?(?:\s*[.:–—](?:\s|$)|\s*$)',plain(ctx,row),re.I)



## @brief A heading needs positive block typography, not a changed inline font.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @param body Body-region recognition context.
# @param width Width in the coordinate units used by this function.
# @return Leading rows satisfying the heading evidence test.
def heading_rows(ctx,rows,normal,body,width):
    """A heading needs positive block typography, not a changed inline font."""
    if not rows:
        return []
    r=rows[0]; value=plain(ctx,r); p=ctx.params
    s=geo.size(r); style=row_font(r)
    if not re.search(r'[^\W\d_]{2,}',value) or not value.lstrip() or value.rstrip().endswith(('.',',',';','?','!')):
        return []
    if value[0].islower() or '=' in value:
        return []
    bold=style[1] and all(row_font([g])[1] for g in r if glyph_value(g).isalpha())
    prominent=s>body and geo.relative_difference(s,body)>=p['paragraph']['heading_prominent_size_difference']
    evidence=line_evidence(ctx,r)
    under=(evidence['underline_fraction'] if evidence else line_underline(ctx,r)[0]) or 0
    underlined=under>=.7 and geo.bounds(r)[2]-geo.bounds(r)[0]<width*p['geometry']['heading_relative_line_length']
    if not (bold or prominent or underlined) or marker_match(ctx,r) and not bold:
        return []
    selected=[r]
    for q in rows[1:]:
        if underlined and not (bold or prominent):
            q_evidence=line_evidence(ctx,q)
            if ((q_evidence['underline_fraction'] if q_evidence else line_underline(ctx,q)[0]) or 0)<.7:
                break
        if row_font(q)!=style or geo.relative_difference(geo.size(q),s)>=p['paragraph']['minimum_relative_font_size_difference']:
            break
        if row_baseline(q)-row_baseline(selected[-1])>max(normal,s)*p['geometry']['paragraph_spacing_ratio']:
            break
        selected.append(q)
    last=selected[-1]; following=rows[len(selected):]
    # Wrapped prose is not a title merely because it is uniformly bold.
    short=geo.bounds(last)[2]-geo.bounds(last)[0]<width*p['geometry']['heading_relative_line_length']
    if plain(ctx,last).endswith(('.',',',';','?','!')) or len(selected)>1 and plain(ctx,last).endswith(':') or not prominent and not short:
        return []
    if not prominent and not following:
        return []
    if underlined and not (bold or prominent) and following and geo.gap(geo.bounds(last),geo.bounds(following[0]),1)<=p['geometry']['heading_separation_em']*s:
        return []
    if following and not (short or geo.gap(geo.bounds(last),geo.bounds(following[0]),1)>p['geometry']['heading_separation_em']*s):
        return []
    return selected



## @brief Determine a provisional paragraph's line extent using layout and typography evidence.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @return Rows determined to belong to the leading paragraph.
def paragraph_extent(ctx,rows=None,normal=None):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    if not rows:
        return []
    first=rows[0]; selected=[first]
    s=geo.size(first); p=ctx.params['geometry']
    if normal is None:
        normal=normal_spacing(rows,s,p)
    continuation_x=None
    indent=p['indent_em']*s
    graphics=ctx.available('images')+ctx.available('paths')
    table_ids=[set(q['glyph_ids']) for q in ctx.page.get('table_profiles',[]) if q['rows']]
    first_ids={g['id'] for g in first}
    # A positive physical membership boundary has the same precedence as a
    # table boundary. Do not absorb a leading diagram label into body prose.
    figure_ids=[set(q['glyph_ids']) for q in ctx.page.get('recognition_candidates',{}).get('figure',[])
                if q.get('glyph_ids') and set(q['glyph_ids']+q['graphic_ids'])<=ctx.scope_ids-ctx.consumed]
    for index,(previous,r) in enumerate(zip(rows,rows[1:]),1):
        if any(not first_ids&ids and {g['id'] for g in r}<=ids for ids in table_ids+figure_ids):
            break
        a,b=geo.bounds(previous),geo.bounds(r)
        current,prior=line_evidence(ctx,r),line_evidence(ctx,previous)
        d=(current['baseline'] if current else row_baseline(r))-(prior['baseline'] if prior else row_baseline(previous))
        marker=current['starts_with_marker'] if current else marker_match(ctx,r)
        # A citation or parenthesised continuation at the left margin is
        # not evidence of a new list item on its own.
        if (current['caption_marker'] if current else caption_start(ctx,r)) or (marker and (re.match(r'^[•◦▪‣●○–—*†‡§¶-]|^\d+[.)]',plain(ctx,r))
                or plain(ctx,previous).endswith(('.',':',';')) or b[0]<a[0]-indent)):
            break
        if d>normal*p['paragraph_spacing_ratio']:
            break
        if (prior['run_count'] if prior else len(row_runs(ctx,previous)))==1 and (current['run_count'] if current else len(row_runs(ctx,r)))>1 and index+1<len(rows):
            if table_text_plan(ctx,rows[index:index+2],normal,False)[0]:
                break
        if row_font(r)!=row_font(previous) and heading_rows(ctx,rows[index:],normal,s,
                max(geo.bounds(x)[2] for x in rows)-min(geo.bounds(x)[0] for x in rows)):
            break
        if any(a[3]<=g['bbox'][1]<g['bbox'][3]<=b[1] or
               geo.contains(g['bbox'],b) and not geo.contains(g['bbox'],a) for g in graphics):
            break
        # Font changes alone are not paragraph boundaries: formulae,
        # emphasis and small type variation routinely occur in prose.
        cap=next((g for g in first if g.get('_drop_capital_span')),None)
        if cap and index==cap['_drop_capital_span'] and abs(b[0]-cap['bbox'][0])<=indent:
            continuation_x=b[0]
        if continuation_x is not None and abs(b[0]-continuation_x)>indent:
            if b[0]<continuation_x-indent or index+1<len(rows) and abs(geo.bounds(rows[index+1])[0]-continuation_x)<=indent:
                break
        if continuation_x is None:
            continuation_x=b[0]
        selected.append(r)
    return selected



## @brief Detector regions are hints in displayed coordinates, never owners.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param labels Requested detector labels or glyph recognition labels.
# @return Detector rectangles matching the requested labels.
def layout_boxes(ctx,*labels):
    """Detector regions are hints in displayed coordinates, never owners."""
    if not hasattr(ctx,'_layout_box_cache'):
        ctx._layout_box_cache={}
    if labels not in ctx._layout_box_cache:
        ctx._layout_box_cache[labels]=[q['bbox'] for q in ctx.page.get('layout_proposals',[]) if q['label'] in labels]
    return ctx._layout_box_cache[labels]



## @brief Test whether a physical item's centre belongs to a detector rectangle.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param item Physical object or grammar terminal in the inherited scope.
# @param box Bounding rectangle in the current displayed coordinate system.
# @return Boolean result of the stated condition.
def box_contains_center(item,box):
    b=item.get('ink_bbox') or item['bbox']
    return box[0]<=(b[0]+b[2])/2<=box[2] and box[1]<=(b[1]+b[3])/2<=box[3]



## @brief Measure the fraction of one region covered by another.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param a First input object, bounding box or scalar for the comparison.
# @param b Second input object, bounding box or scalar for the comparison.
# @return Fraction of the first box covered by the second.
def coverage(a,b):
    return geo.overlap(a,b,0)*geo.overlap(a,b,1)/max((a[2]-a[0])*(a[3]-a[1]),1e-9)



## @brief Match a configured mathematical operator at the start of a glyph sequence.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @return Tuple of the computed values in the order established by the implementation.
def operator_prefix(ctx,items):
    if not items:
        return None,[]
    first=glyph_value(items[0])
    for symbol,op in ctx.params['_operator_index'].get(first[0],[]):
        acc=''
        for i,g in enumerate(items):
            if i and abs(geo.baseline(g)-geo.baseline(items[0]))>ctx.params['geometry']['baseline_tolerance']*geo.size(items[:i]):
                break
            if i and word_gap(ctx,items[i-1],g):
                acc+=' '
            acc+=glyph_value(g)
            if acc==symbol:
                if len(symbol)>1 and symbol[-1].isalpha() and i+1<len(items) and glyph_value(items[i+1]).isalpha() and not word_gap(ctx,g,items[i+1]) and abs(geo.baseline(g)-geo.baseline(items[i+1]))<ctx.params['geometry']['baseline_tolerance']*geo.size(items[:i+1]):
                    break
                return op,items[:i+1]
            if not symbol.startswith(acc):
                break
    return None,[]



## @brief Recognise an operator and its complete displaced operands on baseline bands.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @return Candidate registered operators and their local operand ownership evidence.
def operator_plans(ctx,gs):
    """Recognise an operator and its complete displaced operands on baseline bands."""
    p=ctx.params['geometry']
    bands=geo.baseline_rows(gs,p['baseline_tolerance'])
    bases=[]
    for row in bands:
        i=0
        while i<len(row):
            op,base=operator_prefix(ctx,row[i:])
            if op:
                bases.append((op,base)); i+=len(base)
            else:
                i+=1
    if not bases:
        return []
    reserved={g['id'] for _,base in bases for g in base}
    prose_ids={g['id'] for band in bands
               if sum(glyph_value(g).isalpha() for g in band)>=5
               and geo.bounds(band)[2]-geo.bounds(band)[0]>p['script_band_width_em']*geo.size(band)
               for g in band}
    runs=[r for band in bands for r in geo.split_runs([g for g in band if g['id'] not in reserved],p['run_gap_em'])]
    plans=[]
    for op,base in bases:
        b=geo.bounds(base); s=geo.size(base); y=median(maths_baseline(ctx,g) for g in base)
        groups={}
        limit_shift=(p['operator_limit_shift_em']+(p['baseline_tolerance'] if 'layout_size' in base[0] else 0))*s
        peers=[geo.bounds(q) for _,q in bases if q is not base and
               abs(median(maths_baseline(ctx,g) for g in q)-y)<=p['word_baseline_tolerance']*max(s,geo.size(q))]
        siblings=[g for g in gs if g['id'] not in reserved and
                  abs(script_baseline(ctx,g)-y)<=p['word_baseline_tolerance']*s and
                  geo.size([g])>=s*(1-ctx.params['scripts']['maximum_relative_size_increase'])]
        lo=max((g['bbox'][2] for g in siblings if g['bbox'][2]<=b[0]),default=-float('inf'))
        hi=min((g['bbox'][0] for g in siblings if g['bbox'][0]>=b[2]),default=float('inf'))
        ## @brief Convert page-space geometry into the current logical viewport.
        # @details This stage records provisional physical evidence; the grammatical parser remains
        #   responsible for semantic ownership.
        # @param g Physical glyph or object to inspect.
        # @return Boolean result of the stated condition.
        def local(g):
            x=centre(g,0)
            return lo<=x<=hi and all(abs(x-(b[0]+b[2])/2)<=abs(x-(q[0]+q[2])/2) for q in peers)
        for key,sign in (('below',1),('above',-1)):
            candidates=[]
            for run in runs:
                r=[g for g in run if g['id'] not in prose_ids and local(g)]
                if not r:
                    continue
                a=geo.bounds(r); z=geo.size(r); dy=sign*(median(script_baseline(ctx,g) for g in r)-y)
                centered=geo.overlap(a,b,0)>0
                side=('lower_' if sign>0 else 'upper_')+('right' if a[0]>=b[2] else 'left')
                adjacent=z<=s*(1+ctx.params['scripts']['maximum_relative_size_increase']) and geo.gap(a,b,0)<=p['script_gap_em']*s and dy<=limit_shift
                if (z<=s*(1+ctx.params['scripts']['maximum_relative_size_increase']) and (p['block_line_band_em']*z if centered else p['word_baseline_tolerance']*z)<=dy<=limit_shift
                        and (centered or adjacent and not ('layout_size' in base[0] and any(geo.size([g])>=s*(1-ctx.params['scripts']['maximum_relative_size_increase']) for g in r)))
                        and a[2]-a[0]<=p['script_band_width_em']*s
                        and not any(g['id'] in reserved for g in r)
                        and not any(g['id'] not in reserved and geo.size([g])>z
                                    and geo.gap(a,g['bbox'],0)<=p['script_gap_em']*geo.size([g])
                                    and (not centered or geo.overlap(a,g['bbox'],0)>0)
                                    and abs(geo.baseline(g)-row_baseline(r))<dy
                                    for g in gs)):
                    candidates.append((not centered,-z,abs((a[0]+a[2]-b[0]-b[2])/2),key if centered else side,r))
            if not candidates:
                continue
            _,_,_,slot,chosen=min(candidates,key=lambda v:v[:3]); chosen=chosen[:]
            # A limit is an expression, including its own recursively nested scripts.
            while True:
                extra=[g for r in runs for g in r if g not in chosen and g['id'] not in reserved and g['id'] not in prose_ids and local(g)
                       and sign*(script_baseline(ctx,g)-y)>=ctx.params['scripts']['minimum_relative_baseline_displacement']*geo.size([g])
                       and any(script_size(ctx,g,q) and
                               geo.gap(g['bbox'],q['bbox'],0)<=p['script_gap_em']*geo.size([q]) and
                               ctx.params['scripts']['minimum_relative_baseline_displacement']*geo.size([q])<=abs(geo.baseline(g)-geo.baseline(q))<=p['script_max_shift_em']*geo.size([q])
                               and g['bbox'][0]>=q['bbox'][0]
                               for q in chosen)]
                if not extra:
                    break
                chosen.extend(extra)
            groups[slot]=chosen
            reserved.update(g['id'] for g in chosen)
        plans.append((op,base,groups))
    return plans



## @brief Order complete operators/fractions at their base, not their leftmost script.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @return Ordered physical mathematical atoms with base, operator and attachment evidence.
def formula_atoms(ctx,gs):
    """Order complete operators/fractions at their base, not their leftmost script."""
    paths=maths_rules(ctx)
    key=(tuple(g['id'] for g in gs),tuple(g['id'] for g in paths))
    cache=getattr(ctx,'_atom_cache',None)
    if cache and cache[0]==key:
        return cache[1]
    atoms=[]; used=set(); fractions=[]
    scale=geo.size(gs); box=geo.bounds(gs)
    # The enclosing fraction owns its complete child scopes before any
    # sibling operator is proposed. Reject overlapping, incomplete proposals.
    for path in paths:
        if not box or not geo.overlap(box,path['bbox'],0) or geo.gap(box,path['bbox'],1)>scale:
            continue
        a,b=fraction_operands(ctx,path,gs,scale,paths)
        if a and b:
            fractions.append((path,a,b))
    for path,a,b in sorted(fractions,key=lambda f:(len(f[1])+len(f[2]),f[0]['bbox'][2]-f[0]['bbox'][0]),reverse=True):
        ids={g['id'] for g in a+b}
        if not ids&used:
            atoms.append((path['bbox'][0],a+b,a,None,{'fraction':b,'path':[path]}))
            used.update(ids)
    for op,base,groups in operator_plans(ctx,[g for g in gs if g['id'] not in used]):
        items=base+list_flat(groups.values())
        atoms.append((geo.bounds(base)[0],items,base,op,groups))
        used.update(g['id'] for g in items)
    atoms.extend((g['bbox'][0],[g],[g],None,{}) for g in gs if g['id'] not in used)
    result=sorted(atoms,key=lambda a:(a[0],row_baseline(a[2])))
    ctx._atom_cache=(key,result)
    return result



## @brief Shared geometric proposal for a fraction rule and its operands.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param path File path or physical path record for the current operation.
# @param gs Physical glyph records belonging to this candidate scope.
# @param s Local font or geometric scale in page units.
# @param rules Eligible physical rules in the same local scope.
# @return Tuple of the computed values in the order established by the implementation.
def fraction_operands(ctx,path,gs,s,rules=None):
    """Shared geometric proposal for a fraction rule and its operands."""
    b=path['bbox']; p=ctx.params['geometry']
    if b[2]-b[0]<s*p['fraction_min_width_em'] or b[3]-b[1]>s*p['fraction_bar_height_em']:
        return [],[]
    candidates=[g for g in gs if b[0]-s*p['fraction_margin_em']<=g['bbox'][0] and g['bbox'][2]<=b[2]+s*p['fraction_margin_em']]
    ids={g['id'] for g in candidates}
    # A cropped fragment of a continuous prose line is not an operand.
    outside=[g for g in gs if g['id'] not in ids and geo.gap(g['bbox'],b,0)<=s*p['run_gap_em']
             and geo.gap(g.get('ink_bbox') or g['bbox'],b,1)<=s*p['fraction_shift_em']]
    rules=maths_rules(ctx) if rules is None else rules
    ## @brief Select the candidate operands on the specified side of a mathematical operator.
    # @details This stage records provisional physical evidence; the grammatical parser remains
    #   responsible for semantic ownership.
    # @param sign Side indicator used to select mathematical operands.
    # @return Physical operand candidates on the requested side of the anchor.
    def operand(sign):
        # Each operand has its own half-plane. Seed its nearest band and
        # follow only local connections; an independent row cannot bridge it.
        side=[g for g in candidates if sign*(centre_in_ink(g)-(b[1]+b[3])/2)>0]
        near=[g for g in side if geo.gap(g.get('ink_bbox') or g['bbox'],b,1)<=p['fraction_shift_em']*geo.size([g])]
        if not near or any(abs(geo.baseline(g)-geo.baseline(q))<=p['baseline_tolerance']*max(geo.size([g]),geo.size([q]))
                           and geo.gap(g['bbox'],q['bbox'],0)<=p['run_gap_em']*max(geo.size([g]),geo.size([q]))
                           for g in near for q in outside):
            return []
        nearest=min(near,key=lambda g:geo.gap(g.get('ink_bbox') or g['bbox'],b,1))
        chosen={g['id']:g for g in near if abs(maths_baseline(ctx,g)-maths_baseline(ctx,nearest))<=p['baseline_tolerance']*max(geo.size([g]),geo.size([nearest]))}
        lo,hi=min(map(centre_in_ink,side)),max(map(centre_in_ink,side))
        pending=[r for r in rules if r is not path and b[0]<=r['bbox'][0]<=r['bbox'][2]<=b[2]
                 and lo<(r['bbox'][1]+r['bbox'][3])/2<hi]
        while True:
            before=len(chosen); box=geo.bounds(chosen.values()); z=geo.size(chosen.values())
            # A contained rule can link both operands of a nested fraction.
            # Its recognition recurses in this strictly smaller half-plane.
            for inner in pending[:]:
                ib=inner['bbox']
                if geo.gap(box,ib,1)<=z*p['fraction_shift_em'] and geo.overlap(box,ib,0)>0:
                    pending.remove(inner)
                    a,c=fraction_operands(ctx,inner,side,z,pending)
                    if a and c and any(g['id'] in chosen for g in a+c):
                        chosen.update((g['id'],g) for g in a+c)
            extra=[g for g in side if g['id'] not in chosen and
                   geo.gap(g['bbox'],box,1)<=max(z,geo.size([g]))*p['fraction_margin_em'] and any(
                       geo.gap(g['bbox'],q['bbox'],0)<=p['script_gap_em']*max(geo.size([g]),geo.size([q]))
                       and geo.gap(g.get('ink_bbox') or g['bbox'],q.get('ink_bbox') or q['bbox'],1)<=p['fraction_margin_em']*max(geo.size([g]),geo.size([q]))
                       for q in chosen.values())]
            chosen.update((g['id'],g) for g in extra)
            if len(chosen)==before:
                return builtins.list(chosen.values())
    return operand(-1),operand(1)



## @brief Use visible glyph ink rather than excessive font advances to determine the anchor.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param g Physical glyph or object to inspect.
# @return Centre of the effective visible ink bounds.
def centre_in_ink(g):
    box=g.get('ink_bbox') or g['bbox']
    return (box[1]+box[3])/2



## @brief Test whether the physical row begins with an eligible list or footnote marker.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @param footnote Whether the marker belongs to the footnote grammar.
# @return Marker match object or None if the physical row lacks the required marker evidence.
def marker_match(ctx,row,footnote=False):
    value=plain(ctx,row)
    # A marker is isolated from the first word; words themselves are not markers.
    form=r'(?:[•◦▪‣●○–—-]|\(?[^\W_]+[.)]|[*†‡§¶]+)'
    if footnote:
        form=r'(?:[•◦▪‣●○–—-]|\(?[^\W_]+[.)]|[*†‡§¶]+|\d+)'
    match=re.match(r'^\s*'+form+r'\s+',value)
    if footnote and not match:
        # Symbolic markers can touch the note text; superscript numeric
        # markers can have a different baseline with no inferred space.
        match=re.match(r'^\s*[*†‡§¶‖∥]+',value)
        if not match and len(row)>1 and glyph_value(row[0]).isdigit() and (
                abs(geo.baseline(row[0])-row_baseline(row))>=ctx.params['scripts']['minimum_relative_baseline_displacement']*geo.size(row)):
            match=re.match(r'^\s*\d+',value)
    return match



## @brief Prepare legacy or corrected input at the physical/grammar boundary.
# @details This stage records provisional physical evidence; the grammatical parser remains responsible
#   for semantic ownership.
# @param page Physical page record containing original objects and displayed geometry.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return The supplied physical page with current provisional evidence.
def prepare_page(page,params):
    """Prepare legacy or corrected input at the physical/grammar boundary."""
    if (page.get('geometry_profile')!=1 or page.get('_profiles_invalid') or
            page.get('profile_signature')!=profile_signature(params)):
        page['paragraph_profiles']=physical_paragraph_profiles(page,params)
    return page
