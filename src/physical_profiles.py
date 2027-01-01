"""Non-owning physical line and paragraph profiles.

Measurements and saved-evidence validation are shared by extraction and parsing.
The existing grammar-aware scope/row/paragraph candidate helpers are called
lazily to preserve identical feature values; they never commit ownership here.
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
from parser_context import ParserContext

def list_flat(rows):
    return [g for r in rows for g in r]


def horizontal(g):
    return abs(g.get('dir',[1,0])[0])>0.9


def glyph_value(g):
    return g.get('unicode') or '�'


def attach_drop_capitals(ctx,rows):
    from parser import layout_boxes, coverage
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



def row_baseline(row):
    return median(geo.baseline(g) for g in row if not g.get('_drop_capital_span')) if any(not g.get('_drop_capital_span') for g in row) else median(geo.baseline(g) for g in row)


def normal_spacing(rows,s,p,extended=None):
    gaps=[row_baseline(b)-row_baseline(a) for a,b in zip(rows,rows[1:])]
    if extended:
        wider=[d for d in gaps if p['normal_spacing_min_em']*s<=d<=extended*s]
        if len(wider)>=3:
            return median(wider)
    return median([d for d in gaps if p['normal_spacing_min_em']*s<=d<=p['normal_spacing_max_em']*s] or [s])


def glyph_style(g,key,flag):
    value=(g.get('label') or {}).get(key)
    return bool(g.get('flags',0)&flag) if value is None else bool(value)


@lru_cache(maxsize=4096)
def normal_font_name(name):
    return re.sub(r'^[A-Z]{6}\+','',name)


def font_name(g):
    return normal_font_name(g.get('font') or '')


def row_font(row):
    # Keep the joint font/style mode used by existing recognition rules.
    return Counter((font_name(g),glyph_style(g,'bold',16),glyph_style(g,'italic',2))
                   for g in row).most_common(1)[0][0]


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


def visible_profile_glyph(g):
    return g.get('type')!=3 and not g.get('empty_ink') and not (g.get('unicode') or '').isspace()


def underline_rules(ctx):
    # Only simple thin vector strokes/filled strips, not chart outlines.
    if not hasattr(ctx,'_underline_rules'):
        ctx._underline_rules=[g for g in ctx.objects.values() if g['kind']=='paths' and g.get('type') in ('s','f','fs')
                              and len(g.get('items',[]))==1 and g['items'][0][0] in ('l','re')
                              and g['bbox'][2]-g['bbox'][0]>max(1,4*(g['bbox'][3]-g['bbox'][1]))]
    return [g for g in ctx._underline_rules if g['id'] in ctx.scope_ids and g['id'] not in ctx.consumed]


def line_underline(ctx,row,rules=None):
    from parser import coverage, layout_boxes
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


def line_profile(ctx,row,rules=None):
    from parser import plain, operator_prefix, marker_match, caption_start, row_runs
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
    under,under_ids=line_underline(ctx,row,rules)
    near_rules=[r for r in rules or [] if geo.overlap(b,r['bbox'],0) and geo.gap(b,r['bbox'],1)<=size]
    if not hasattr(ctx,'_profile_images'):
        ctx._profile_images=[g for g in ctx.objects.values() if g['kind']=='images']
    image_ids=[g['id'] for g in ctx._profile_images if g['id'] in ctx.scope_ids and geo.overlap(b,g['bbox'],0) and geo.gap(b,g['bbox'],1)<=size]
    return dict(q,id='line:'+row[0]['id'],glyph_ids=[g['id'] for g in row],bbox=b,baseline=base,
                baseline_gap=None,gap=None,direction=row[0].get('dir',[1,0]),glyph_count=len(glyphs),
                word_count=len(value.split()),starts_with_marker=bool(marker_match(ctx,row)),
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
                line_ids=[q['id'] for q in lines] if lines is not None else None,
                underline_fraction=sum(v*n for v,n in under)/denom if denom else None,
                drop_capital_id=cap['id'] if cap else None)


def paragraph_gaps(profiles,params):
    """Store one gap per boundary and a robust typical gap for similar prose."""
    tol=params['paragraph']['minimum_relative_font_size_difference']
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


def profile_signature(params):
    return hashlib.sha256(json.dumps({k:v for k,v in params.items() if not k.startswith('_')},
                                    sort_keys=True).encode()).hexdigest()


def saved_line_index(ctx):
    if not hasattr(ctx,'_saved_lines'):
        valid=not ctx.page.get('_profiles_invalid') and ctx.page.get('profile_signature')==profile_signature(ctx.params)
        ctx._saved_lines={q['id']:q for q in ctx.page.get('line_profiles',[]) if valid}
        ctx._saved_rows={tuple(q['glyph_ids']):q for q in ctx._saved_lines.values()}
    return ctx._saved_lines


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


def line_evidence(ctx,row):
    saved_line_index(ctx)
    return ctx._saved_rows.get(tuple(g['id'] for g in row))


def column_profiles(ctx,col,use_saved=True,store_lines=None):
    """Reuse exact physical evidence; otherwise measure the current column."""
    from parser import block_rows, paragraph_extent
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


def physical_paragraph_profiles(page,params):
    """Persist non-owning, provisional line and paragraph evidence."""
    from parser import outside_items, region_columns
    ctx=ParserContext(page,params)
    # OCR can change Unicode/style while keeping identical occurrence IDs.
    # A regeneration must never consult the former page's line evidence.
    ctx._saved_lines={}; ctx._saved_rows={}
    from table_profiles import table_profiles
    outside=outside_items(ctx)
    with ctx.scope([g for g in ctx.available() if g['id'] not in outside]):
        page['table_profiles']=table_profiles(ctx)
    remaining=[g for g in ctx.available() if g['id'] not in outside]
    all_lines=[]; result=[]
    while remaining:
        cols=region_columns(ctx,remaining,split_typography=False)
        if not cols:
            break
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
    page['line_profiles']=all_lines
    page['profile_signature']=profile_signature(params)
    return result


