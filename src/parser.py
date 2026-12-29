"""Recursive document/Presentation MathML recognition from physical JSON.

All grammatical decisions live here. The parser consumes physical IDs only
inside the current sibling scope. Candidate geometry is not a second parser.
"""
import builtins
import json
import re
import unicodedata
from pathlib import Path
from statistics import median
from time import monotonic
from importlib import import_module
import geometry as geo
from parser_context import (ParserContext, NoMatch, attempt, alternative,
                            optional, zero_or_more, one_or_more, terminal)
from emitter import node, atomic_json, mathml
from xml.etree.ElementTree import tostring

ROOT=Path(__file__).resolve().parent.parent


def load_parameters(path=ROOT/'params.json'):
    p=json.loads(Path(path).read_text(encoding='utf-8'))
    for section in ('paragraph','scripts','table','grouping','geometry'):
        for key,value in p[section].items():
            if isinstance(value,bool) or not isinstance(value,(float,int)) or not 0<value<100:
                raise ValueError(f'Invalid recognition parameter {section}.{key}')
    seen=set(); index={}
    for op in p['maths']['protected_operators']:
        if op['id'] in seen or len(op['symbols'])!=len(op['unicode']):
            raise ValueError('Duplicate or malformed operator')
        seen.add(op['id'])
        for s,u in zip(op['symbols'],op['unicode']):
            if u!=' '.join(f'U+{ord(c):04X}' for c in s):
                raise ValueError('Operator Unicode mismatch: '+s)
        for representation in op['symbols']+op['aliases']:
            index.setdefault(representation[0],[]).append((representation,op))
    p['_operator_index']={c:sorted(entries,key=lambda item:len(item[0]),reverse=True) for c,entries in index.items()}
    return p


def glyph_value(g):
    return g.get('unicode') or '�'


def word_gap(ctx,a,b):
    return (not glyph_value(a).isspace() and not glyph_value(b).isspace()
            and abs(geo.baseline(a)-geo.baseline(b))<=ctx.params["geometry"]["word_baseline_tolerance"]*max(a.get('size',1),b.get('size',1))
            and geo.gap(a['bbox'],b['bbox'],0)>ctx.params["geometry"]["word_gap_em"]*max(a.get('size',1),b.get('size',1)))


def plain(ctx,gs):
    return ''.join((' ' if i and word_gap(ctx,gs[i-1],g) else '')+glyph_value(g)
                   for i,g in enumerate(gs)).strip()


def anchor_rows(ctx, glyphs=None):
    """Candidate rows. A short displaced band can belong to a nearby body
    band rather than to a separate line; preserve the glyph baseline itself."""
    gs=ctx.available('glyphs') if glyphs is None else glyphs
    key=tuple(g['id'] for g in gs)
    cache=getattr(ctx,'_rows_cache',None)
    if cache and cache[0]==key:
        return cache[1]
    bands=geo.baseline_rows(gs,ctx.params['geometry']['baseline_tolerance'])
    if len(bands)<2:
        return bands
    # Candidate script links between adjacent local bands. Equal-sized
    # nested glyphs are allowed. Ordinary text rows with full baseline
    # spacing or many glyphs remain separate.
    parent=builtins.list(range(len(bands)))
    def find(i):
        while parent[i]!=i:
            i=parent[i]
        return i
    for i,r in enumerate(bands):
        for j in (i-1,i+1):
            if not 0<=j<len(bands):
                continue
            q=bands[j]
            if geo.bounds(r)[2]-geo.bounds(r)[0]>geo.size(r)*ctx.params['geometry']['script_band_width_em'] and geo.bounds(q)[2]-geo.bounds(q)[0]>geo.size(q)*ctx.params['geometry']['script_band_width_em']:
                continue
            sr,sq=geo.size(r),geo.size(q)
            shift=abs(geo.baseline(r[0])-geo.baseline(q[0]))
            if not ctx.params['scripts']['minimum_relative_baseline_displacement']*min(sr,sq)<=shift<=ctx.params['geometry']['script_max_shift_em']*max(sr,sq):
                continue
            if any(geo.gap(a['bbox'],b['bbox'],0)<=ctx.params['geometry']['script_gap_em']*max(sr,sq) and (geo.overlap(a['bbox'],b['bbox'],0)>0 or abs(a['bbox'][0]-b['bbox'][0])<=max(sr,sq)*ctx.params['geometry']['script_join_horizontal_em']) for a in r for b in q):
                parent[find(i)]=find(j)
    # Protect operator-owned limit bands before a paragraph can split them.
    for i,r in enumerate(bands):
        for k in range(len(r)):
            op,base=operator_prefix(ctx,r[k:])
            if not op:
                continue
            b=geo.bounds(base); scale=geo.size(base)
            for j,q in enumerate(bands):
                if i==j:
                    continue
                qb=geo.bounds(q)
                if abs(geo.baseline(q[0])-geo.baseline(base[0]))<=ctx.params['geometry']['operator_limit_shift_em']*scale and geo.overlap(b,qb,0)>0 and (abs((qb[0]+qb[2]-b[0]-b[2])/2)<=scale or qb[0]>=b[0]-scale and qb[2]<=b[2]+scale) and geo.gap(b,qb,0)==0:
                    parent[find(j)]=find(i)
    for path in ctx.available('paths'):
        b=path['bbox']; width=b[2]-b[0]
        if width<=0 or b[3]-b[1]>ctx.params['geometry']['fraction_bar_height_em']*width:
            continue
        candidates=[]
        for i,r in enumerate(bands):
            box=geo.bounds(r); scale=geo.size(r)
            if box[0]>=b[0]-ctx.params['geometry']['fraction_margin_em']*scale and box[2]<=b[2]+ctx.params['geometry']['fraction_margin_em']*scale and abs(geo.baseline(r[0])-b[1])<=ctx.params['geometry']['fraction_shift_em']*scale:
                candidates.append(i)
        if len(candidates)>=2 and any(geo.baseline(bands[i][0])<b[1] for i in candidates) and any(geo.baseline(bands[i][0])>b[3] for i in candidates):
            for i in candidates[1:]:
                parent[find(i)]=find(candidates[0])
    grouped={}
    for i,r in enumerate(bands):
        grouped.setdefault(find(i),[]).extend(r)
    result=[sorted(r,key=lambda g:(g['bbox'][0],geo.baseline(g),g['id'])) for r in sorted(grouped.values(),key=lambda r:min(geo.baseline(g) for g in r))]
    ctx._rows_cache=(key,result)
    return result


def first_row(ctx):
    rows=anchor_rows(ctx)
    if not rows:
        raise NoMatch()
    return rows[0]


def row_runs(ctx,row):
    return geo.split_runs(sorted(row,key=lambda g:g['bbox'][0]),ctx.params['geometry']['run_gap_em'])


def scoped(ctx, items, fn):
    with ctx.scope(items):
        return attempt(ctx,fn)


def children_in(ctx, items, fn):
    with ctx.scope(items):
        return zero_or_more(ctx,fn)


def glyph_node(ctx,g,kind='glyph'):
    terminal(ctx,g)
    return node(kind,items=[g],value=glyph_value(g))


def document(physical,params,trace=False):
    """Recursive root: source metadata followed by ordered page productions."""
    if not physical.get('pages'):
        raise ValueError('document requires at least one page')
    result=node('document',[metadata(physical)])
    parsed=[]
    for source in physical['pages']:
        ctx=ParserContext(source,params,trace)
        p=attempt(ctx,page)
        p['unassigned']=[g['id'] for g in ctx.available()]
        p['physical_object_count']=len(ctx.objects)
        p['unassigned_glyphs']=[g['id'] for g in ctx.available('glyphs')]
        if ctx.diagnostics is not None:
            p['trace']=ctx.diagnostics
        parsed.append(p)
    result['children'].extend(parsed)
    return result


def metadata(physical):
    values=dict(physical.get('metadata') or {})
    values.update(physical.get('source_metadata') or {})
    return node('metadata',[metadata_item(k,v) for k,v in values.items() if v not in (None,'',[])])


def metadata_item(key,value):
    field=key.lower().replace(' ','_')
    if field in ('author','authors'):
        return author(value)
    allowed={'title','publisher','publication_date','identifier','abstract','keywords','subject','category','language','copyright','source_identifier'}
    return node(field if field in allowed else 'custom_metadata',key=key,value=value)


def author(value):
    names=value if isinstance(value,list) else [value]
    return node('author',[author_name(v) for v in names])


def author_name(value):
    return node('author_name',value=value)


def institution(value):
    return node('institution',value=value)


def email(value):
    return node('email',value=value)


def page(ctx):
    head=optional(ctx,header)
    # Reserve evidence-backed footer/footnotes before the body, then emit in
    # grammar order. Failed trials restore every consumed ID.
    foot=optional(ctx,footer)
    notes=optional(ctx,footnote_section)
    regions=zero_or_more(ctx,layout_region)
    if not regions:
        regions=[node('layout_region',[node('column')])]
    return node('page',[head,*regions,notes,foot],number=ctx.page['number'],bbox=[0,0,ctx.page['width'],ctx.page['height']])


def margin_text(ctx,top):
    rows=anchor_rows(ctx)
    if not rows:
        raise NoMatch()
    r=rows[0 if top else -1]
    b=geo.bounds(r); h=ctx.page['height']; m=ctx.params['geometry']['margin_fraction']
    if not (b[3]<=h*m if top else b[1]>=h*(1-m)):
        raise NoMatch()
    # Running margin text must be separate from the adjacent body baseline.
    if len(rows)>1:
        other=rows[1 if top else -2]
        if geo.gap(b,geo.bounds(other),1)<geo.size(r):
            raise NoMatch()
    if not top and re.match(r'^\d+[.)]?\s+\S',plain(ctx,r)):
        raise NoMatch()
    return scoped(ctx,r,text)


def header(ctx):
    return node('header',[margin_text(ctx,True)])


def footer(ctx):
    return node('footer',[margin_text(ctx,False)])


def layout_region(ctx):
    items=ctx.available()
    if not items:
        raise NoMatch()
    glyphs=[g for g in items if g['kind']=='glyphs']
    rows=anchor_rows(ctx,glyphs)
    # Find a persistent gutter in overlapping vertical bands. This works
    # even when the separate columns have different baseline offsets.
    runs=[run for row in rows for run in row_runs(ctx,row) if len(plain(ctx,run))>=12]
    runs.sort(key=lambda r:geo.bounds(r)[1])
    boxes=[geo.bounds(r) for r in runs]
    gutter_candidates=[]
    for i,a in enumerate(boxes):
        for j in range(i+1,len(boxes)):
            b=boxes[j]
            if b[1]>=a[3]:
                break
            if geo.overlap(a,b,1)<=0:
                continue
            left,right=sorted((a,b),key=lambda v:v[0])
            gap=right[0]-left[2]
            if gap>=ctx.params['geometry']['column_gutter_em']*min(geo.size(runs[i]),geo.size(runs[j])):
                gutter_candidates.append((left[2],right[0],min(a[1],b[1]),max(a[3],b[3])))
    split=None; band=None
    if gutter_candidates:
        # Choose the coordinate supported by the greatest number of pairwise
        # intervals; no unrelated full-width heading can erase this evidence.
        scores=[]
        for lo,hi,_,_ in gutter_candidates:
            x=(lo+hi)/2
            supporting=[v for v in gutter_candidates if v[0]<x<v[1]]
            scores.append((len(supporting),x,supporting))
        count,x,supporting=max(scores,key=lambda v:v[0])
        if count>=3:
            split=x; band=(min(v[2] for v in supporting),max(v[3] for v in supporting))
    if split is not None:
        # Separate full-width content above the start of the column band.
        before=[g for g in items if (g['bbox'][1]+g['bbox'][3])/2<band[0]]
        if before:
            items=before; split=None
        else:
            crossing=[geo.bounds(r) for r in runs if geo.bounds(r)[0]<split<geo.bounds(r)[2] and geo.bounds(r)[1]>=band[0]]
            barriers=crossing+[g['bbox'] for g in items if g['kind']=='images' and g['bbox'][0]<split<g['bbox'][2]]
            if barriers:
                cut=min(barriers,key=lambda b:b[1])
                prior=[g for g in items if (g['bbox'][1]+g['bbox'][3])/2<cut[1]]
                if prior:
                    items=prior
                else:
                    items=[g for g in items if g['bbox'][1]<cut[3]]; split=None
    if split is None:
        return node('layout_region',[scoped(ctx,items,column)])
    left=[g for g in items if (g['bbox'][0]+g['bbox'][2])/2<=split]
    right=[g for g in items if g not in left]
    if not left or not right:
        return node('layout_region',[scoped(ctx,items,column)])
    ctx.trace('column gutter',x=split)
    return node('layout_region',[scoped(ctx,left,column),scoped(ctx,right,column)])


def column(ctx):
    return node('column',zero_or_more(ctx,block))


def block(ctx):
    # Positive specialised evidence first; paragraph is the fallback.
    return alternative(ctx,figure,table,list,heading,separator,paragraph)


def paragraph_extent(ctx):
    rows=anchor_rows(ctx)
    if not rows:
        raise NoMatch()
    first=rows[0]; selected=[first]
    s=geo.size(first); p=ctx.params
    baseline_gaps=[geo.baseline(b[0])-geo.baseline(a[0]) for a,b in zip(rows,rows[1:])]
    normal=median([d for d in baseline_gaps if p['geometry']['normal_spacing_min_em']*s<=d<=p['geometry']['normal_spacing_max_em']*s] or [s])
    continuation_x=None
    for index,(previous,r) in enumerate(zip(rows,rows[1:]),1):
        if index+1<len(rows):
            runs=row_runs(ctx,r); next_runs=row_runs(ctx,rows[index+1])
            if len(runs)>=2 and len(runs)==len(next_runs) and all(aligned(ctx,x,y) for x,y in zip(runs,next_runs)):
                break
        a,b=geo.bounds(previous),geo.bounds(r)
        d=geo.baseline(r[0])-geo.baseline(previous[0])
        if marker_match(ctx,r) or re.match(r'^(?:Fig(?:ure)?\.?|Table)\s+\w',plain(ctx,r),re.I):
            break
        if d>normal*p['geometry']['paragraph_spacing_ratio']:
            break
        if geo.relative_difference(geo.size(r),s)>=p['paragraph']['minimum_relative_font_size_difference']:
            # an isolated maths band is not a font change in body prose
            if len(r)>4 and len(previous)>4:
                break
        font=lambda row: max(set(g.get('font','') for g in row),key=lambda f:(sum(g.get('font','')==f for g in row),f))
        if len(r)>4 and len(previous)>4 and font(r)!=font(previous):
            break
        if continuation_x is not None and abs(b[0]-continuation_x)>p['geometry']['indent_em']*s:
            break
        if continuation_x is None:
            # A shorter preceding line plus increased indentation supports a
            # new paragraph even when vertical spacing is unchanged.
            if b[0]-a[0]>p['geometry']['indent_em']*s and b[2]-b[0]>a[2]-a[0]+s:
                break
            continuation_x=b[0]
        # Do not group across a graphic region between consecutive lines.
        if any(a[3]<=g['bbox'][1] and g['bbox'][3]<=b[1] for g in ctx.available('images')):
            break
        selected.append(r)
    return selected


def paragraph(ctx):
    matrix=optional(ctx,mathematical_array)
    if matrix is not None:
        return node('paragraph',[node('mathml_expression',[matrix],mathml=ElementMath(matrix))])
    rows=paragraph_extent(ctx)
    children=[]
    for i,r in enumerate(rows):
        if i:
            children.append(node('line_break'))
        b=geo.bounds(r)
        paths=[p for p in ctx.available('paths') if geo.overlap(p['bbox'],b,0)>0 and p['bbox'][0]>=b[0]-geo.size(r) and p['bbox'][2]<=b[2]+geo.size(r) and b[1]<=p['bbox'][1]<=b[3] and p['bbox'][3]-p['bbox'][1]<=geo.size(r)*ctx.params['geometry']['fraction_bar_height_em']]
        children.extend(children_in(ctx,r+paths,text_content))
    if not children:
        raise NoMatch()
    return node('paragraph',children)


def heading(ctx):
    r=first_row(ctx); rows=anchor_rows(ctx)
    if len(rows)<2 or marker_match(ctx,r):
        raise NoMatch()
    body=geo.size([g for row in rows[1:] for g in row])
    strong=geo.size(r)>body and geo.relative_difference(geo.size(r),body)>=ctx.params['paragraph']['minimum_relative_font_size_difference']
    bold=sum(bool(g.get('flags',0)&16) or g.get('label',{}).get('bold') is True for g in r)>len(r)/2
    separate=geo.gap(geo.bounds(r),geo.bounds(rows[1]),1)>ctx.params['geometry']['heading_separation_em']*geo.size(r) or len(plain(ctx,r))<ctx.params['geometry']['heading_relative_line_length']*len(plain(ctx,rows[1]))
    if not (separate and (strong or (bold and all(not (g.get('flags',0)&16) for g in rows[1])))):
        raise NoMatch()
    return node('heading',children_in(ctx,r,text_content))


def text_content(ctx):
    return alternative(ctx,mathml_expression,text)


def optional_probe(ctx,fn):
    mark=ctx.checkpoint()
    try:
        return optional(ctx,fn) is not None
    finally:
        ctx.rollback(mark)


def text(ctx):
    r=first_row(ctx)
    children=[]
    baseline_uniform=all(abs(geo.baseline(g)-geo.baseline(r[0]))<ctx.params['scripts']['minimum_relative_baseline_displacement']*geo.size(r) for g in r)
    with ctx.scope(r):
        if baseline_uniform:
            for i,g in enumerate(r):
                if i and operator_prefix(ctx,r[i:])[0]:
                    break
                if i and word_gap(ctx,r[i-1],g):
                    children.append(node('glyph',value=' ',inferred=True))
                with ctx.scope([g]):
                    children.append(attempt(ctx,text_element))
        else:
            previous=None
            while ctx.available('glyphs'):
                if children and optional_probe(ctx,mathml_element):
                    break
                current=maths_order(ctx)[0]
                if previous is not None and word_gap(ctx,previous,current):
                    children.append(node('glyph',value=' ',inferred=True))
                children.append(attempt(ctx,text_element))
                previous=current
    return node('text',children)


def text_element(ctx):
    if len(ctx.available('glyphs'))==1:
        return ordinary_glyph(ctx)
    return alternative(ctx,decorated_expression,ordinary_glyph)


def ordinary_glyph(ctx):
    gs=ctx.available('glyphs')
    return glyph_node(ctx,gs[0] if len(gs)==1 else first_row(ctx)[0])


# Maths: script attachment operates on the original baseline, never on a
# flattened line or decreasing font size. Every child is parsed recursively.
def maths_order(ctx):
    return sorted(ctx.available('glyphs'),key=lambda g:(g['bbox'][0],geo.baseline(g),g['id']))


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
                if symbol[-1].isalpha() and i+1<len(items) and glyph_value(items[i+1]).isalpha() and not word_gap(ctx,g,items[i+1]) and abs(geo.baseline(g)-geo.baseline(items[i+1]))<ctx.params['geometry']['baseline_tolerance']*geo.size(items[:i+1]):
                    break
                return op,items[:i+1]
            if not symbol.startswith(acc):
                break
    return None,[]


def script_candidates(ctx,base,others,operator=None):
    b=geo.bounds(base); root=base[-1]; s=geo.size(base)
    p=ctx.params; ymin=p['scripts']['minimum_relative_baseline_displacement']*s
    maxgap=p['geometry']['script_gap_em']*s
    maxshift=p['geometry']['script_max_shift_em']*s
    groups={k:[] for k in ('lower_right','upper_right','lower_left','upper_left','below','above')}
    for g in others:
        if glyph_value(g).isspace():
            continue
        dy=geo.baseline(g)-geo.baseline(root)
        if abs(dy)<ymin:
            continue
        gb=g['bbox']; side='right' if gb[0]>=b[0] else 'left'
        if operator and geo.overlap(b,gb,0)>0 and abs(dy)<=p['geometry']['operator_limit_shift_em']*s:
            key='below' if dy>0 else 'above'
        elif geo.gap(b,gb,0)<=maxgap and abs(dy)<=maxshift and (
                gb[0]>=b[2]-maxgap if side=='right' else gb[2]<=b[0]+maxgap):
            key=('lower_' if dy>0 else 'upper_')+side
        else:
            continue
        groups[key].append(g)
    # Nearest anchor in each slot; grow into recursively displaced same-side
    # glyphs, but stop at the first ordinary baseline operand.
    for key,gs in groups.items():
        if not gs:
            continue
        gs.sort(key=lambda g:(abs(geo.baseline(g)-geo.baseline(root)),geo.gap(b,g['bbox'],0),g['id']))
        anchor=gs[0]; chosen=[anchor]
        for g in sorted(others,key=lambda g:g['bbox'][0]):
            if g in chosen or glyph_value(g).isspace():
                continue
            if key.endswith('right') and g['bbox'][0]<anchor['bbox'][0]:
                continue
            if key.endswith('left') and g['bbox'][2]>anchor['bbox'][2]:
                continue
            if abs(geo.baseline(g)-geo.baseline(root))<ymin:
                continue
            if (geo.baseline(g)-geo.baseline(root))*(geo.baseline(anchor)-geo.baseline(root))<=0:
                continue
            if any(geo.gap(g['bbox'],q['bbox'],0)<=p['geometry']['script_gap_em']*geo.size([q]) and abs(geo.baseline(g)-geo.baseline(q))<=p['geometry']['script_max_shift_em']*geo.size([q]) for q in chosen):
                chosen.append(g)
        groups[key]=chosen
    # A protected operator owns overlapping candidates before side scripts.
    used=set()
    for key in ('below','above','lower_right','upper_right','lower_left','upper_left'):
        groups[key]=[g for g in groups[key] if g['id'] not in used]
        used.update(g['id'] for g in groups[key])
    return groups


def decoration(ctx):
    items=maths_order(ctx)
    if len(items)<2:
        raise NoMatch()
    op,base=operator_prefix(ctx,items)
    if not base:
        base=[items[0]]
        # Left scripts: a displaced, nearby first glyph may precede its base.
        for g in items[1:3]:
            a=items[0]
            if g.get('size',1)>a.get('size',1) and geo.gap(a['bbox'],g['bbox'],0)<=ctx.params['geometry']['script_gap_em']*g['size'] and abs(geo.baseline(a)-geo.baseline(g))>=ctx.params['scripts']['minimum_relative_baseline_displacement']*g['size'] and abs(geo.baseline(a)-geo.baseline(g))<=ctx.params['geometry']['script_max_shift_em']*g['size']:
                base=[g];break
    groups=script_candidates(ctx,base,[g for g in items if g not in base],op)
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
        value=plain(ctx,items)
    return node(kind,items=items,value=value,**attrs)


def maths_subtree(ctx,items):
    if not items:
        return node('none')
    with ctx.scope(items):
        return mrow(ctx)


def decorated(ctx,expected):
    kind,base,groups,op=decoration(ctx)
    if kind!=expected:
        raise NoMatch()
    children=[math_leaf(ctx,base,op)]
    slots={'msub':['lower_right'],'msup':['upper_right'],'msubsup':['lower_right','upper_right'],
           'munder':['below'],'mover':['above'],'munderover':['below','above'],
           'mmultiscripts':['lower_right','upper_right','prescripts','lower_left','upper_left']}
    for slot in slots[kind]:
        children.append(node('mprescripts') if slot=='prescripts' else maths_subtree(ctx,groups[slot]))
    result=node(kind,children)
    if kind in ('munder','mover','munderover'):
        lower,upper=groups['lower_right'],groups['upper_right']
        if lower or upper:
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
    children=[]
    while ctx.available('glyphs'):
        n=optional(ctx,decorated_expression)
        if n is None:
            items=maths_order(ctx); op,base=operator_prefix(ctx,items)
            n=math_leaf(ctx,base or items[:1],op)
        children.append(n)
    if not children:
        raise NoMatch()
    return children[0] if len(children)==1 else node('mrow',children)


def mathml_element(ctx):
    return alternative(ctx,mfrac,mroot,msqrt,decorated_expression,protected_operator)


def protected_operator(ctx):
    op,base=operator_prefix(ctx,maths_order(ctx))
    if not op:
        raise NoMatch()
    return math_leaf(ctx,base,op)


def mathml_expression(ctx):
    result=mathml_element(ctx)
    wrapper=ElementMath(result)
    return node('mathml_expression',[result],mathml=wrapper)


def ElementMath(result):
    return '<math xmlns="http://www.w3.org/1998/Math/MathML">'+tostring(mathml(result),encoding='unicode')+'</math>'


def mfrac(ctx):
    # Fraction bar must be horizontal and have glyphs centred above and below.
    gs=ctx.available('glyphs')
    if not gs:
        raise NoMatch()
    first=first_row(ctx)[0]
    for path in ctx.available('paths'):
        b=path['bbox']; s=geo.size(gs)
        if b[2]-b[0]<s*ctx.params['geometry']['fraction_min_width_em'] or b[3]-b[1]>s*ctx.params['geometry']['fraction_bar_height_em']:
            continue
        if not b[0]-s*ctx.params['geometry']['fraction_margin_em']<=first['bbox'][0]<=b[2]+s*ctx.params['geometry']['fraction_margin_em']:
            continue
        candidates=[g for g in gs if b[0]-s*ctx.params['geometry']['fraction_margin_em']<=g['bbox'][0] and g['bbox'][2]<=b[2]+s*ctx.params['geometry']['fraction_margin_em']]
        above=[g for g in candidates if geo.baseline(g)<b[1] and b[1]-geo.baseline(g)<s*ctx.params['geometry']['fraction_shift_em']]
        below=[g for g in candidates if geo.baseline(g)>b[3] and geo.baseline(g)-b[3]<s*ctx.params['geometry']['fraction_shift_em']]
        if above and below and first in above+below:
            ctx.consume([path])
            return node('mfrac',[maths_subtree(ctx,above),maths_subtree(ctx,below)],items=[path])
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
    for path in ctx.available('paths'):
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
    fences={'(':')','[':']','{':'}','|':'|','‖':'‖'}
    scale=geo.size(gs)
    fence_candidates=[g for g in gs if glyph_value(g) in set(fences)|set(fences.values()) and g['bbox'][3]-g['bbox'][1]>=scale*1.8]
    for left in sorted(fence_candidates,key=lambda g:g['bbox'][0]):
        if glyph_value(left) not in fences:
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
def aligned(ctx,a,b):
    A,B=geo.bounds(a),geo.bounds(b)
    tol=ctx.params['table']['relative_alignment_tolerance']*max(geo.size(a),geo.size(b))
    anchors=lambda B:(B[0],B[2],(B[0]+B[2])/2)
    da=next((g['bbox'][0] for g in a if glyph_value(g)=='.'),None)
    db=next((g['bbox'][0] for g in b if glyph_value(g)=='.'),None)
    return any(abs(x-y)<=tol for x,y in zip(anchors(A),anchors(B))) or (da is not None and db is not None and abs(da-db)<=tol)


def table(ctx):
    if matrix_parts(ctx) is not None:
        raise NoMatch()
    rows=anchor_rows(ctx)
    if len(rows)<2:
        raise NoMatch()
    start=1 if re.match(r'^Table\s+\w',plain(ctx,rows[0]),re.I) else 0
    runs=[row_runs(ctx,r) for r in rows[start:]]
    if len(runs)<2 or len(runs[0])<2:
        raise NoMatch()
    reference=runs[0]; count=len(reference)
    # Establish column boundaries before any cell can consume content.
    edges=[(geo.bounds(a)[2]+geo.bounds(b)[0])/2 for a,b in zip(reference,reference[1:])]
    reference_boxes=[geo.bounds(r) for r in reference]
    def full(r):
        return len(r)==count and all(aligned(ctx,a,b) for a,b in zip(reference,r))
    # A table may have multiline cells, but repeated aligned complete rows
    # provide the initial positive evidence.
    next_full=next((i for i,r in enumerate(runs[1:],1) if full(r)),None)
    if next_full is None:
        raise NoMatch()
    mono=all((g.get('flags',0)&8) for r in reference for g in r)
    if not start and not mono and all(len(plain(ctx,c))>30 for r in (reference,runs[next_full]) for c in r):
        raise NoMatch()
    if next_full>1 and geo.baseline(rows[start+next_full][0])-geo.baseline(rows[start][0])>ctx.params['grouping']['gap_multiplier']*geo.size(rows[start])*(next_full+1):
        raise NoMatch()
    plans=[[builtins.list(c) for c in reference]]
    previous=None
    for i,r in enumerate(runs[1:],1):
        last=runs[i-1]
        distance=geo.gap(geo.bounds(list_flat(last)),geo.bounds(list_flat(r)),1)
        if geo.gap_boundary(previous,distance,ctx.params['grouping']['gap_multiplier']):
            break
        if re.match(r'^(?:Table|Fig(?:ure)?\.?|Notes?:)\s*',plain(ctx,list_flat(r)),re.I):
            break
        if full(r):
            plans.append([builtins.list(c) for c in r])
        else:
            # Continuation lines can only be attached to an existing cell
            # when wholly inside its column. A spanning run is not silently
            # split or absorbed into siblings.
            assignments=[]
            for run in r:
                box=geo.bounds(run)
                slot=sum(box[0]>=edge for edge in edges)
                if slot<len(edges) and box[2]>edges[slot]:
                    assignments=[];break
                if not aligned(ctx,reference[slot],run) and not (reference_boxes[slot][0]<=box[0] and box[2]<=(edges[slot] if slot<len(edges) else reference_boxes[slot][2])):
                    assignments=[];break
                assignments.append((slot,run))
            if not assignments:
                break
            # A sparse line after the last full row is only a continuation
            # with close baseline spacing; unrelated prose stays outside.
            if i>next_full and geo.baseline(rows[start+i][0])-geo.baseline(rows[start+i-1][0])>ctx.params['geometry']['normal_spacing_max_em']*geo.size(rows[start+i-1]):
                break
            for slot,run in assignments:
                plans[-1][slot].extend(run)
        if distance>0:
            previous=distance
    if len(plans)<2:
        raise NoMatch()
    title=scoped(ctx,rows[0],table_title) if start else None
    out=[]
    for cells in plans:
        with ctx.scope(list_flat(cells)):
            out.append(table_row(ctx,cells))
    note=None
    remaining=anchor_rows(ctx)
    if remaining and re.match(r'^Notes?\s*:',plain(ctx,remaining[0]),re.I):
        note=scoped(ctx,remaining[0],table_note)
    return node('table',[title,*out,note])


def table_title(ctx):
    return node('table_title',one_or_more(ctx,paragraph))


def table_row(ctx,cells=None):
    return node('table_row',[scoped(ctx,r,table_cell) for r in (cells if cells is not None else row_runs(ctx,first_row(ctx)))])


def table_cell(ctx):
    return node('table_cell',zero_or_more(ctx,block))


def table_note(ctx):
    return node('table_note',one_or_more(ctx,paragraph))


# Figures: preserve source scene references rather than inventing new ink.
def figure(ctx):
    candidates=ctx.available('images')
    gs=ctx.available('glyphs')
    top=min((g['bbox'][1] for g in gs),default=float('inf'))
    if not candidates:
        # Vector figure candidates: nontrivial, non-horizontal drawing paths.
        candidates=[p for p in ctx.available('paths') if p['bbox'][2]-p['bbox'][0]>ctx.params['geometry']['figure_min_width_em']*geo.size(gs) and p['bbox'][3]-p['bbox'][1]>ctx.params['geometry']['figure_min_height_em']*geo.size(gs)]
    if not candidates:
        raise NoMatch()
    seed=min(candidates,key=lambda g:(g['bbox'][1],g['bbox'][0]))
    if seed['bbox'][1]>top+geo.size(gs):
        raise NoMatch()
    group=geo.expand(seed,candidates,ctx.params['grouping']['gap_multiplier'])
    # Combine components that overlap the same panel; separate nonoverlapping
    # raster panels. A compound vector panel is one subfigure.
    panels=[]
    for item in group:
        matching=next((p for p in panels if all(geo.overlap(geo.bounds(p),item['bbox'],a)>0 for a in (0,1))),None)
        if matching is None:
            panels.append([item])
        else:
            matching.append(item)
    if seed['kind']=='paths':
        panels=[group]
    out=[]
    for panel in sorted(panels,key=lambda p:(geo.bounds(p)[1],geo.bounds(p)[0])):
        b=geo.bounds(panel)
        inside=[g for g in ctx.available('glyphs') if all(b[a]<=g['bbox'][a] and g['bbox'][a+2]<=b[a+2] for a in (0,1))]
        # Include paths inside this panel only, never another sibling's labels.
        paths=[g for g in ctx.available('paths') if g not in panel and all(b[a]<=g['bbox'][a] and g['bbox'][a+2]<=b[a+2] for a in (0,1))]
        outside=[]
        for r in anchor_rows(ctx):
            rb=geo.bounds(r)
            if geo.baseline(r[0])>=b[3] and rb[3]-b[3]<=geo.size(r)*ctx.params['grouping']['gap_multiplier'] and rb[0]>=b[0] and rb[2]<=b[2] and re.fullmatch(r'\(?[a-zA-Z0-9]+\)',plain(ctx,r)):
                outside=r;break
        with ctx.scope(panel+inside+paths+outside):
            out.append(subfigure(ctx))
    caption=None
    rows=anchor_rows(ctx)
    if rows and re.match(r'^(?:Fig(?:ure)?\.?)[\s.]*\d',plain(ctx,rows[0]),re.I):
        caption=figure_caption(ctx)
    return node('figure',[*out,caption])


def subfigure(ctx):
    graphics=ctx.available('images')+ctx.available('paths')
    if not graphics:
        raise NoMatch()
    b=geo.bounds(graphics)
    ctx.consume(graphics)
    image=node('image',items=graphics,scene_crop=b)
    rows=anchor_rows(ctx)
    labels=[]; marker=None
    for r in rows:
        with ctx.scope(r):
            if re.fullmatch(r'\(?[a-zA-Z0-9]+\)',plain(ctx,r)) and marker is None:
                marker=subfigure_marker(ctx)
            else:
                labels.append(figure_text_label(ctx,b))
    return node('subfigure',[image,marker,*labels])


def subfigure_marker(ctx):
    return node('subfigure_marker',[text(ctx)])


def figure_text_label(ctx,origin=None):
    t=text(ctx)
    return node('figure_text_label',[t,coordinates(t['bbox'],origin)])


def coordinates(box,origin=None):
    x,y,X,Y=box
    a,b=(origin or [0,0])[:2]
    return node('coordinates',x=x-a,y=y-b,width=X-x,height=Y-y)


def figure_caption(ctx):
    return node('figure_caption',[paragraph(ctx)])


# Lists and footnotes: marker belongs to the item, continuation lines belong
# to its paragraph. A sibling item can never be consumed inside the scope.
def marker_match(ctx,row):
    # Unicode numbers, letters, symbols; no arbitrary marker length cap.
    value=''.join((' ' if i and word_gap(ctx,row[i-1],g) else '')+glyph_value(g) for i,g in enumerate(row))
    return re.match(r'^\s*(?:[•◦▪‣●○–—-]|\(?[\w]+[.)]|[*†‡§¶]+)\s+',value)


def item_marker(ctx):
    r=first_row(ctx); match=marker_match(ctx,r)
    if not match:
        raise NoMatch()
    n=match.end(); gs=[]; k=0
    for i,g in enumerate(r):
        if i and word_gap(ctx,r[i-1],g):
            k+=1
        if k>=n:
            break
        gs.append(g); k+=len(glyph_value(g))
        if k>=n:
            break
    ctx.consume(gs)
    return node('item_marker',items=gs,value=plain(ctx,gs))


def list_item(ctx):
    rows=anchor_rows(ctx)
    if not rows or not marker_match(ctx,rows[0]):
        raise NoMatch()
    items=list_flat(rows[0:1])
    for r in rows[1:]:
        if marker_match(ctx,r):
            break
        if geo.bounds(r)[0]<=geo.bounds(rows[0])[0] and not marker_match(ctx,r):
            break
        items.extend(r)
    with ctx.scope(items):
        marker=item_marker(ctx)
        content=one_or_more(ctx,block)
    return node('list_item',[marker,*content])


def list_flat(rows):
    return [g for r in rows for g in r]


def list(ctx):
    rows=anchor_rows(ctx)
    if not rows or not marker_match(ctx,rows[0]):
        raise NoMatch()
    return node('list',one_or_more(ctx,list_item))


def footnote_marker(ctx):
    m=item_marker(ctx);m['type']='footnote_marker';return m


def footnote(ctx):
    rows=anchor_rows(ctx)
    if not rows or not marker_match(ctx,rows[0]):
        raise NoMatch()
    items=list_flat(rows[:1])
    for r in rows[1:]:
        if marker_match(ctx,r):
            break
        items.extend(r)
    with ctx.scope(items):
        marker=footnote_marker(ctx)
        content=one_or_more(ctx,block)
    return node('footnote',[marker,*content])


def footnote_section(ctx):
    rows=anchor_rows(ctx)
    if len(rows)<2:
        raise NoMatch()
    body=geo.size(list_flat(rows))
    selected=[]
    for r in reversed(rows):
        if geo.bounds(r)[1]<ctx.page['height']*ctx.params['geometry']['footnote_start_fraction'] or geo.size(r)>=body:
            break
        selected.insert(0,r)
    if not selected or not marker_match(ctx,selected[0]):
        raise NoMatch()
    with ctx.scope(list_flat(selected)):
        return node('footnote_section',one_or_more(ctx,footnote))


def separator(ctx):
    gs=ctx.available('glyphs')
    s=geo.size(gs); top=min((g['bbox'][1] for g in gs),default=float('inf'))
    for g in sorted(ctx.available('paths'),key=lambda g:g['bbox'][1]):
        b=g['bbox']
        if b[1]<=top and b[2]-b[0]>ctx.params['geometry']['separator_min_width_em']*s and b[3]-b[1]<ctx.params['geometry']['separator_max_height_em']*s:
            ctx.consume([g])
            return node('separator',items=[g])
    raise NoMatch()


def validate(root):
    """Check leaf ownership, including explicit unassigned physical objects."""
    def walk(n,seen):
        for k in n.get('objects',[]):
            if k in seen:
                raise ValueError('Duplicate emitted physical ID '+k)
            seen.add(k)
        for child in n.get('children',[]):
            walk(child,seen)
    for p in root['children']:
        if p['type']!='page':
            continue
        seen=set();walk(p,seen)
        if len(seen)+len(p['unassigned'])!=p['physical_object_count']:
            raise ValueError('Physical object count mismatch')
        if seen.intersection(p['unassigned']):
            raise ValueError('Assigned object also unassigned')


def page_layout(source,output,glyph_directory,trace=False):
    """Read catalogued physical JSON without re-extraction; write atomically."""
    catalogue=import_module('glyph-catalogue')
    from pdf2json import read_document,check_document
    from contextlib import closing
    params=load_parameters()
    failures=0; processed=0
    with closing(catalogue.connect(catalogue.database_path(glyph_directory))) as db:
        documents=catalogue.catalogued_documents(db,output)
        if not documents:
            raise ValueError('No catalogued documents; run dex run first')
        for record in documents:
            path=Path(record['path'])
            if source is not None and Path(source).resolve()!=path.resolve() and not (Path(source).resolve().is_dir() and Path(source).resolve() in path.resolve().parents) and str(record['source'])!=str(source) and not str(record['source']).startswith(str(source).rstrip('/')+'/') and not str(Path(source)).endswith('/'+record['source']):
                continue
            processed+=1
            start=monotonic()
            try:
                check_document(record)
                physical=read_document(path)
                result=document(physical,params,trace)
                validate(result)
                check_document(record)
                atomic_json(path.with_name('page-layout.json'),dict(format='dex-page-layout',source=record['source'],physical_size=record['size'],physical_stamp=record['stamp'],document=result))
                print(f'{record["source"]}: {monotonic()-start:.2f} s',flush=True)
            except (ValueError, OSError, NoMatch) as e:
                failures+=1
                print(f'ERROR {record["source"]}: {e}',flush=True)
    if not processed:
        raise ValueError('No matching catalogued documents')
    return int(bool(failures))
