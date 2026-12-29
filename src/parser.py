"""Recursive document/Presentation MathML recognition from physical JSON.

All grammatical decisions live here. The parser consumes physical IDs only
inside the current sibling scope. Candidate geometry is not a second parser.
"""
import builtins
from collections import Counter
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


def visible_ink(g):
    """Whitespace, invisible text, PDF clipping/group metadata are not ink."""
    if g['kind']=='glyphs':
        return g.get('type')!=3 and not g.get('empty_ink') and not (g.get('unicode') or '').isspace()
    return g['kind']!='paths' or g.get('type') not in ('clip','group')


def spread_document(sources,params):
    """Intersect central whitespace corridors across all landscape sheets."""
    left,right=0,1
    minimum=0
    occupied=False
    rasters={}
    for source in sources:
        w,h=source['width'],source['height']
        if w<=h:
            continue
        if w/2>=h:
            return False,{}
        items=[g for g in ParserContext(source,params).objects.values() if visible_ink(g)]
        minimum=max(minimum,params['geometry']['column_gutter_em']*
                    geo.size([g for g in items if g['kind']=='glyphs'])/w)
        for g in items:
            boxes=[g.get('ink_bbox',g['bbox'])]
            if len(items)==1 and g['kind']=='images' and boxes[0][0]<w/2<boxes[0][2]:
                # A scanned spread is one image occurrence, not one
                # necessarily continuous ink rectangle.
                measured=geo.raster_halves(source,g,params['geometry']['raster_white_fraction'])
                if measured is not None:
                    rasters[source['number']]=(g,measured)
                    boxes=[b for b in measured if b is not None]
            for x,y,X,Y in boxes:
                if X<=0 or x>=w or Y<=0 or y>=h:
                    continue
                occupied=True
                if X<w/2:
                    left=max(left,X/w)
                elif x>w/2:
                    right=min(right,x/w)
                else:
                    return False,{}
    split=occupied and right-left>=minimum
    return split,rasters if split else {}


def logical_scopes(ctx,split,raster=None):
    """Physical-page viewport candidates; no grammatical classification."""
    w,h=ctx.page['width'],ctx.page['height']
    if not split or w<=h:
        return [ctx],[]
    mid=w/2
    groups=[[],[]]; sheet_only=[]
    for g in ctx.objects.values():
        x,y,X,Y=g['bbox']
        if (raster and g['id']==raster[0]['id']) or (x<mid<X and not visible_ink(g)):
            sheet_only.append(g)
        else:
            b=g.get('ink_bbox',g['bbox'])
            groups[int((b[0]+b[2])/2>mid)].append(g)
    scopes=[]
    for i,items in enumerate(groups):
        box=raster[1][i] if raster else None
        occupied=box is not None or any(visible_ink(g) and g['bbox'][2]>i*mid and
                     g['bbox'][0]<(i+1)*mid and g['bbox'][3]>0 and
                     g['bbox'][1]<h for g in items)
        if not occupied:
            sheet_only.extend(items)
            continue
        offset=i*mid
        scope=ctx.logical_page(items,offset,offset+mid,ctx.page['number'])
        scope.page['offset']=offset
        if box is not None:
            scope.page['raster_bbox']=[box[0]-offset,box[1],box[2]-offset,box[3]]
        scopes.append(scope)
    return (scopes,sheet_only) if scopes else ([ctx],[])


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
    names=value if isinstance(value,builtins.list) else [value]
    return node('author',[author_name(v) for v in names])


def author_name(value):
    return node('author_name',value=value)


def institution(value):
    return node('institution',value=value)


def email(value):
    return node('email',value=value)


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
            tail.update(g['id'] for g in notes+note_rules)
            regions=[]
            with ctx.scope([g for g in ctx.available() if g['id'] not in tail]):
                while region:=layout_region(ctx):
                    regions.append(region)
            if not regions:
                raise NoMatch('PAGE requires a layout region')
            rules+=separator(ctx,note_rules)
            note_node=footnote_section(ctx,notes) if notes else None
            rules+=separator(ctx,foot_rules)
            foot_node=footer(ctx,foot) if foot else None
        return node('page',[head_node,*regions,note_node,foot_node],items=rules,
                    number=ctx.page['number'],bbox=[0,0,ctx.page['width'],ctx.page['height']],
                    outside_layout=sorted(outside))


def horizontal(g):
    return abs(g.get('dir',[1,0])[0])>0.9


def centre(g,axis):
    b=g['bbox']
    return (b[axis]+b[axis+2])/2


def page_runs(ctx,items):
    """Physical text runs, not grammatical lines or script attachments."""
    rows=geo.baseline_rows([g for g in items if g['kind']=='glyphs' and horizontal(g)],
                           ctx.params['geometry']['baseline_tolerance'])
    return [r for row in rows for r in row_runs(ctx,row) if r]


def outside_items(ctx):
    """Only fully off-page objects and narrow marginal decorations."""
    items=ctx.available()
    runs=page_runs(ctx,items)
    s=geo.size([g for g in items if g['kind']=='glyphs' and horizontal(g)])
    h,w=ctx.page['height'],ctx.page['width']
    p=ctx.params['geometry']; factor=ctx.params['grouping']['gap_multiplier']
    wide=[geo.bounds(r) for r in runs if geo.bounds(r)[2]-geo.bounds(r)[0]>=w*p['layout_min_run_fraction']]
    left=min((b[0] for b in wide),default=0); right=max((b[2] for b in wide),default=w)
    # Preserve partially visible figure ink. Only fully off-page objects and
    # clear marginal decoration (a tall strip or narrow edge tab) are left
    # outside layout. Rotated labels inside figures are ordinary column ink.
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


def rule_like(ctx,g,s):
    x,y,X,Y=g['bbox']
    p=ctx.params['geometry']
    return g['kind'] in ('paths','images') and visible_ink(g) and X-x>=p['separator_min_width_em']*s and Y-y<=p['separator_max_height_em']*s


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
    if strong or any(getattr(ctx,'margin_support',{}).get(k,0)>=2 for k in keys):
        return items,rules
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
                    children.append(text(ctx,deferred=True))
        return node(name,children,contents_deferred=True,bbox=display_bounds(ctx,items))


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
    for bar in sorted((g for g in body if rule_like(ctx,g,s)),key=lambda g:g['bbox'][1]):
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
        selected=[g for g in body if g['kind']=='glyphs' and centre(g,1)>Y and
                  x-s<=centre(g,0)<=edge+s]
        if selected:
            notes.extend(g for g in selected if g not in notes); bars.append(bar)
    return notes,bars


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


def region_columns(ctx,items):
    """Column scopes of the first contiguous region of the remaining body."""
    s=geo.size([g for g in items if g['kind']=='glyphs'])
    bands=centre_gutters(ctx,items)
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
    shapes=[geo.bounds(r) for r in runs]+[g['bbox'] for g in items if g['kind']!='glyphs']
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
        if any(g['bbox'][0]<x<g['bbox'][2] for g in selected if g['kind']!='glyphs' for x in xs):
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
    return region


def layout_region(ctx):
    """Recognize one region, then call COLUMN once for each sibling."""
    items=ctx.available()
    if not items:
        if 'region' in ctx.boundaries:
            return None
        with ctx.production():
            ctx.boundaries.add('region')
            return node('layout_region',[column(ctx,allow_empty=True)])
    # The remaining object scope is the input to this production, not an
    # independently classified page tree. Consume only its first region.
    cols=region_columns(ctx,items)
    with ctx.production():
        children=[]
        for col in cols:
            with ctx.scope(col):
                children.append(column(ctx))
        ctx.boundaries.add('region')
        return node('layout_region',children)


def display_bounds(ctx,items):
    b=geo.bounds(items)
    return [max(0,b[0]),max(0,b[1]),min(ctx.page['width'],b[2]),min(ctx.page['height'],b[3])]


def column(ctx,allow_empty=False):
    """Stage A stops here; block* will be activated in the next stage."""
    items=ctx.available()
    if not items and not allow_empty:
        return None
    with ctx.production():
        ctx.consume(items)
        return node('column',items=items,contents_deferred=True,
                    **({'bbox':display_bounds(ctx,items)} if items else
                       {'bbox':ctx.page['raster_bbox']} if 'raster_bbox' in ctx.page else {}))


def block(ctx):
    # Positive specialised evidence first; paragraph is the fallback.
    return alternative(ctx,figure,table,list,heading,block_separator,paragraph)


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


def text(ctx,deferred=False):
    if deferred:
        items=ctx.available('glyphs')
        items.sort(key=lambda g:g['bbox'][0])
        ctx.consume(items)
        return node('text',items=items,value=plain(ctx,items),contents_deferred=True)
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


def footnote_section(ctx,items):
    with ctx.production():
        ctx.consume(items)
        return node('footnote_section',items=items,contents_deferred=True,bbox=display_bounds(ctx,items))


def block_separator(ctx):
    """Dormant block-level separator, retained for isolated legacy tests."""
    gs=ctx.available('glyphs')
    s=geo.size(gs); top=min((g['bbox'][1] for g in gs),default=float('inf'))
    for g in sorted(ctx.available('paths'),key=lambda g:g['bbox'][1]):
        b=g['bbox']
        if b[1]<=top and b[2]-b[0]>ctx.params['geometry']['separator_min_width_em']*s and b[3]-b[1]<ctx.params['geometry']['separator_max_height_em']*s:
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
    def walk(n,seen):
        for k in n.get('objects',[]):
            if k in seen:
                raise ValueError('Duplicate emitted physical ID '+k)
            seen.add(k)
        for child in n.get('children',[]):
            walk(child,seen)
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
        if not re.fullmatch(r'(?:header )?layout_region(?: layout_region)*(?: footnote_section)?(?: footer)?',types):
            raise ValueError('Page children do not match grammar: '+types)
        for r in (c for c in p['children'] if c['type']=='layout_region'):
            if not r['children'] or any(c['type']!='column' or c['children'] for c in r['children']):
                raise ValueError('Stage A region must contain deferred columns only')
        seen=set();walk(p,seen)
        if not set(p.get('outside_layout',[]))<=set(p['unassigned']):
            raise ValueError('Outside-layout object incorrectly assigned')
        if len(seen)+len(p['unassigned'])!=p['physical_object_count']:
            raise ValueError('Physical object count mismatch')
        if seen.intersection(p['unassigned']):
            raise ValueError('Assigned object also unassigned')


def write_layout(record,params):
    """Parse exactly one registered physical revision and publish its sidecar."""
    from pdf2json import read_document,check_document
    path=Path(record['path'])
    check_document(record)
    result=document(read_document(path),params)
    validate(result)
    check_document(record)
    atomic_json(path.with_name('page-layout.json'),dict(format='dex-page-layout',
        source=record['source'],physical_size=record['size'],
        physical_stamp=record['stamp'],document=result))


def page_layout(source,output,glyph_directory):
    """Read catalogued physical JSON without re-extraction; write atomically."""
    catalogue=import_module('glyph-catalogue')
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
                write_layout(record,params)
                print(f'{record["source"]}: {monotonic()-start:.2f} s',flush=True)
            except (ValueError, OSError, NoMatch) as e:
                failures+=1
                print(f'ERROR {record["source"]}: {e}',flush=True)
    if not processed:
        raise ValueError('No matching catalogued documents')
    return int(bool(failures))
