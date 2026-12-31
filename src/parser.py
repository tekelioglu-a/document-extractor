"""Recursive document/Presentation MathML recognition from physical JSON.

All grammatical decisions live here. The parser consumes physical IDs only
inside the current sibling scope. Candidate geometry is not a second parser.
"""
import builtins
from collections import Counter, defaultdict
from functools import lru_cache
import json
import hashlib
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
from xml.etree.ElementTree import tostring

def load_parameters(path=Path(__file__).resolve().with_name('params.json')):
    p=json.loads(Path(path).read_text(encoding='utf-8'))
    for section in ('paragraph','scripts','table','grouping','geometry','layout_detector'):
        for key,value in p[section].items():
            if isinstance(value,bool) or not isinstance(value,(float,int)) or not 0<value<100:
                raise ValueError(f'Invalid recognition parameter {section}.{key}')
    seen=set(); index={}
    for op in p['maths']['protected_operators']:
        if op['id'] in seen:
            raise ValueError('Duplicate protected operator')
        seen.add(op['id'])
        representations=[''.join(chr(int(c.removeprefix('U+'),16)) for c in u.split()) for u in op['unicode']]
        if op['symbol'] not in representations or any(not r for r in representations):
            raise ValueError('Malformed operator Unicode list')
        for representation in representations:
            entries=index.setdefault(representation[0],[])
            if any(r==representation for r,_ in entries):
                raise ValueError('Ambiguous operator Unicode: '+representation)
            entries.append((representation,op))
    p['_delimiter_extenders']={chr(int(u.removeprefix('U+'),16)) for u in p['maths']['delimiter_extenders']}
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


def rule_candidate(g):
    """Vector ink or an expanded, one-pixel monochrome image mask."""
    return (g['kind']=='paths' and visible_ink(g) or
            g['kind']=='images' and g.get('width')==g.get('height')==1
            and g.get('bpc')==1 and g.get('colorspace')==0)


def maths_rules(ctx):
    return [g for g in ctx.available() if rule_candidate(g)]


def script_size(ctx,g,parent):
    return geo.size([g])<=geo.size([parent])*(1+ctx.params['scripts']['maximum_relative_size_increase'])


def maths_baseline(ctx,g):
    # Some large TeX symbols have a drawing origin at the top of their ink.
    # Their mathematical axis, not that origin, establishes the line anchor.
    ink=g.get('ink_bbox'); y=geo.baseline(g); value=glyph_value(g)
    # Bitmap fonts already have their measured layout geometry. Do not
    # reinterpret ordinary text or the initial letter of a textual operator.
    if ink and 'layout_size' not in g and y<(ink[1]+ink[3])/2 and (
            any(rep==value for rep,_ in ctx.params['_operator_index'].get(value[0],[])) or
            brackets.is_delimiter(ctx,g) and ink[3]-ink[1]>geo.size([g])):
        return (ink[1]+ink[3])/2+geo.size([g])*ctx.params['geometry']['math_axis_offset_em']
    return y


def first_row(ctx):
    rows=block_rows(ctx,ctx.available('glyphs'))
    if not rows:
        raise NoMatch()
    return rows[0]


def row_runs(ctx,row):
    return geo.split_runs(sorted(row,key=lambda g:g['bbox'][0]),ctx.params['geometry']['run_gap_em'])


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
        if mathematical_rule(ctx,bar,[g for g in body if g['kind']=='glyphs'],s):
            continue
        selected=[g for g in body if g['kind']=='glyphs' and centre(g,1)>Y and
                  x-s<=centre(g,0)<=edge+s]
        if selected:
            internal=[g for g in body if g is not bar and rule_candidate(g)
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


def region_columns(ctx,items,split_typography=True):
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
    return typography_region(ctx,region) if split_typography else region


def typography_region(ctx,cols):
    """Split at a shared, unusually large gap followed by sustained new typography."""
    if not cols:
        return cols
    cfg=ctx.params['geometry']; tol=ctx.params['paragraph']['minimum_relative_font_size_difference']
    # Graphic labels and captions can have a large typography change without
    # being prose. Keep V4's figure/table/formula scope intact.
    protected=layout_boxes(ctx,'image','chart','figure_title','table','table_title','display_formula')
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
    return attach_drop_capitals(ctx,rows)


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
    ctx=ParserContext(page,params)
    # OCR can change Unicode/style while keeping identical occurrence IDs.
    # A regeneration must never consult the former page's line evidence.
    ctx._saved_lines={}; ctx._saved_rows={}
    outside=outside_items(ctx)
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


def caption_start(ctx,row):
    return re.match(r'^(?:Fig(?:ure)?\.?)\s*\d+(?:[./-]\d+)*(?:[a-z])?(?:\s*[.:–—](?:\s|$)|\s*$)',plain(ctx,row),re.I)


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


def paragraph_extent(ctx,rows=None,normal=None):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    if not rows:
        raise NoMatch()
    first=rows[0]; selected=[first]
    s=geo.size(first); p=ctx.params['geometry']
    if normal is None:
        normal=normal_spacing(rows,s,p)
    continuation_x=None
    indent=p['indent_em']*s
    graphics=ctx.available('images')+ctx.available('paths')
    for index,(previous,r) in enumerate(zip(rows,rows[1:]),1):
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


def layout_boxes(ctx,*labels):
    """Detector regions are hints in displayed coordinates, never owners."""
    if not hasattr(ctx,'_layout_box_cache'):
        ctx._layout_box_cache={}
    if labels not in ctx._layout_box_cache:
        ctx._layout_box_cache[labels]=[q['bbox'] for q in ctx.page.get('layout_proposals',[]) if q['label'] in labels]
    return ctx._layout_box_cache[labels]


def box_contains_center(item,box):
    b=item.get('ink_bbox') or item['bbox']
    return box[0]<=(b[0]+b[2])/2<=box[2] and box[1]<=(b[1]+b[3])/2<=box[3]


def coverage(a,b):
    return geo.overlap(a,b,0)*geo.overlap(a,b,1)/max((a[2]-a[0])*(a[3]-a[1]),1e-9)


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
    return node('text',children,items=ordinary,value=value)


def text_element(ctx,decorated_only=False):
    if decorated_only:
        return decorated_expression(ctx)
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
                if len(symbol)>1 and symbol[-1].isalpha() and i+1<len(items) and glyph_value(items[i+1]).isalpha() and not word_gap(ctx,g,items[i+1]) and abs(geo.baseline(g)-geo.baseline(items[i+1]))<ctx.params['geometry']['baseline_tolerance']*geo.size(items[:i+1]):
                    break
                return op,items[:i+1]
            if not symbol.startswith(acc):
                break
    return None,[]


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
    runs=[r for band in bands for r in geo.split_runs([g for g in band if g['id'] not in reserved],p['run_gap_em'])]
    plans=[]
    for op,base in bases:
        b=geo.bounds(base); s=geo.size(base); y=median(maths_baseline(ctx,g) for g in base)
        groups={}
        peers=[geo.bounds(q) for _,q in bases if q is not base and
               abs(median(maths_baseline(ctx,g) for g in q)-y)<=p['word_baseline_tolerance']*max(s,geo.size(q))]
        siblings=[g for g in gs if g['id'] not in reserved and
                  abs(geo.baseline(g)-y)<=p['word_baseline_tolerance']*s and
                  geo.size([g])>=s*(1-ctx.params['scripts']['maximum_relative_size_increase'])]
        lo=max((g['bbox'][2] for g in siblings if g['bbox'][2]<=b[0]),default=-float('inf'))
        hi=min((g['bbox'][0] for g in siblings if g['bbox'][0]>=b[2]),default=float('inf'))
        def local(g):
            x=centre(g,0)
            return lo<=x<=hi and all(abs(x-(b[0]+b[2])/2)<=abs(x-(q[0]+q[2])/2) for q in peers)
        for key,sign in (('below',1),('above',-1)):
            candidates=[]
            for run in runs:
                r=[g for g in run if local(g)]
                if not r:
                    continue
                a=geo.bounds(r); z=geo.size(r); dy=sign*(row_baseline(r)-y)
                centered=geo.overlap(a,b,0)>0
                side=('lower_' if sign>0 else 'upper_')+('right' if a[0]>=b[2] else 'left')
                adjacent=z<=s*(1+ctx.params['scripts']['maximum_relative_size_increase']) and geo.gap(a,b,0)<=p['script_gap_em']*s and dy<=p['operator_limit_shift_em']*s
                if (z<=s*(1+ctx.params['scripts']['maximum_relative_size_increase']) and (p['block_line_band_em']*z if centered else p['word_baseline_tolerance']*z)<=dy<=p['operator_limit_shift_em']*s
                        and (centered or adjacent)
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
                extra=[g for r in runs for g in r if g not in chosen and g['id'] not in reserved and local(g)
                       and sign*(geo.baseline(g)-y)>=ctx.params['scripts']['minimum_relative_baseline_displacement']*geo.size([g])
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


def script_candidates(ctx,base,others):
    b=geo.bounds(base); root=base[-1]; s=geo.size(base)
    p=ctx.params; ymin=p['scripts']['minimum_relative_baseline_displacement']*s
    maxgap=p['geometry']['script_gap_em']*s
    maxshift=p['geometry']['script_max_shift_em']*s
    groups={k:[] for k in ('lower_right','upper_right','lower_left','upper_left','below','above')}
    for g in others:
        if glyph_value(g).isspace():
            continue
        dy=geo.baseline(g)-geo.baseline(root)
        if abs(dy)<ymin or not script_size(ctx,g,root) or (geo.size([g])>=s and brackets.is_delimiter(ctx,g) and geo.overlap(root['bbox'],g['bbox'],1)>0):
            continue
        gb=g['bbox']; side='right' if gb[0]>=b[0] else 'left'
        if accent_symbol(ctx,g) and geo.overlap(b,gb,0)>0 and abs(dy)<=p['geometry']['operator_limit_shift_em']*s:
            key='below' if dy>0 else 'above'
        elif geo.gap(b,gb,0)<=maxgap and abs(dy)<=maxshift and (
                gb[0]>=b[2]-maxgap if side=='right' else gb[2]<=b[0]+maxgap):
            lo,hi=sorted((centre(root,0),centre(g,0)))
            if any(lo<centre(q,0)<hi and (abs(geo.baseline(q)-geo.baseline(root))<ymin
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
        gs.sort(key=lambda g:(abs(geo.baseline(g)-geo.baseline(root)),geo.gap(b,g['bbox'],0),g['id']))
        anchor=gs[0]; chosen=[anchor]
        for g in sorted(others,key=lambda g:g['bbox'][0]):
            if g in chosen or glyph_value(g).isspace() or (geo.size([g])>=s and brackets.is_delimiter(ctx,g)
                    and geo.overlap(root['bbox'],g['bbox'],1)>0):
                continue
            if key.endswith('right') and g['bbox'][0]<anchor['bbox'][0]:
                continue
            if key.endswith('left') and g['bbox'][2]>anchor['bbox'][2]:
                continue
            if abs(geo.baseline(g)-geo.baseline(root))<ymin:
                continue
            # An intervening ordinary baseline glyph ends this operator/base's
            # right/left script run; do not reach through a sibling operand.
            if key.endswith('right') or key.endswith('left'):
                lo,hi=sorted((centre(anchor,0),centre(g,0)))
                if any(lo<centre(q,0)<hi and abs(geo.baseline(q)-geo.baseline(root))<ymin
                       and not glyph_value(q).isspace() for q in others):
                    continue
            if (geo.baseline(g)-geo.baseline(root))*(geo.baseline(anchor)-geo.baseline(root))<=0:
                continue
            if any(script_size(ctx,g,q) and geo.gap(g['bbox'],q['bbox'],0)<=p['geometry']['script_gap_em']*geo.size([q]) and abs(geo.baseline(g)-geo.baseline(q))<=p['geometry']['script_max_shift_em']*geo.size([q]) for q in chosen):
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
            if not brackets.is_delimiter(ctx,g) and not script_size(ctx,g,a) and geo.gap(a['bbox'],g['bbox'],0)<=ctx.params['geometry']['script_gap_em']*g['size'] and abs(geo.baseline(a)-geo.baseline(g))>=ctx.params['scripts']['minimum_relative_baseline_displacement']*g['size'] and abs(geo.baseline(a)-geo.baseline(g))<=ctx.params['geometry']['script_max_shift_em']*g['size']:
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
    if not children:
        raise NoMatch()
    return children[0] if len(children)==1 else node('mrow',children)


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


def centre_in_ink(g):
    box=g.get('ink_bbox') or g['bbox']
    return (box[1]+box[3])/2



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
def aligned(ctx,a,b):
    A,B=geo.bounds(a),geo.bounds(b)
    tol=ctx.params['table']['relative_alignment_tolerance']*max(geo.size(a),geo.size(b))
    anchors=lambda B:(B[0],B[2],(B[0]+B[2])/2)
    da=next((g['bbox'][0] for g in a if glyph_value(g)=='.'),None)
    db=next((g['bbox'][0] for g in b if glyph_value(g)=='.'),None)
    return any(abs(x-y)<=tol for x,y in zip(anchors(A),anchors(B))) or (da is not None and db is not None and abs(da-db)<=tol)


def masked_table_grid(ctx,rows):
    """V4 plus TeX image-mask rules: recover native closed table cells."""
    if not rows:
        return [],[],[]
    scale=geo.size(rows[0]); first=geo.bounds(rows[0])
    tol=ctx.params['table']['relative_alignment_tolerance']*scale
    hint=next((b for b in layout_boxes(ctx,'table') if geo.contains(b,first,scale)),None)
    if hint is None:
        return [],[],[]
    masks=[]; segments=[]; thickness=[]
    for g in ctx.available('images'):
        if not rule_candidate(g) or not geo.contains(hint,g['bbox'],scale):
            continue
        x,y,X,Y=g['bbox']
        if min(X-x,Y-y)>ctx.params['table']['mask_rule_max_relative_thickness']*max(X-x,Y-y) or max(X-x,Y-y)<scale:
            continue
        masks.append(g); thickness.append(min(X-x,Y-y))
        segments.append((0,(x+X)/2,y,Y) if X-x<Y-y else (1,(y+Y)/2,x,X))
    cells=geo.ruled_cells(segments,max([tol,*thickness]))
    if len(cells)<4 or any(geo.overlap(a,b,0)>0 and geo.overlap(a,b,1)>0
                           for i,a in enumerate(cells) for b in cells[i+1:]):
        return [],[],[]
    grid=geo.bounds([dict(bbox=b) for b in cells])
    band=[]
    for r in rows:
        if not all(box_contains_center(g,grid) for g in r):
            break
        band.append(r)
    if len(band)<2:
        return [],[],[]
    assigned=[[] for b in cells]
    for g in list_flat(band):
        hits=[i for i,b in enumerate(cells) if box_contains_center(g,b)]
        if len(hits)!=1:
            return [],[],[]
        assigned[hits[0]].append(g)
    groups=defaultdict(builtins.list)
    for b,gs in zip(cells,assigned):
        groups[b[1]].append((gs,b))
    return [sorted(v,key=lambda c:c[1][0]) for _,v in sorted(groups.items())],masks,band


def table_rules(ctx,rows):
    """Return leading graphical grid evidence, preserving the source IDs."""
    first=geo.bounds(rows[0]); scale=geo.size(rows[0])
    tol=ctx.params['table']['relative_alignment_tolerance']*scale
    paths=ctx.available('paths')
    frames=[g for g in paths if geo.contains(g['bbox'],first,tol)
            and g['bbox'][3]>first[3] and
            (not g.get('items') or len(g['items'])==1 and g['items'][0][0]=='re')]
    frame=min(frames,key=lambda g:(g['bbox'][2]-g['bbox'][0])*(g['bbox'][3]-g['bbox'][1]),default=None)
    limit=frame['bbox'] if frame else None
    band=[r for r in rows if geo.contains(limit,geo.bounds(r),tol)] if limit else rows
    if not band or band[0] is not rows[0]:
        return [],[],[]
    if not frame:
        # For an unframed grid, search the connected leading rule band,
        # not every unrelated rule or diagram on the rest of the column.
        near=[g for g in paths if geo.gap(first,g['bbox'],1)<=scale
              and geo.overlap(first,g['bbox'],0)>0]
        if not near:
            return [],[],band
        # Expand only through touching orthogonal rules, before any
        # expensive intersection reconstruction.
        candidates=[g for g in paths if (min(g['bbox'][2]-g['bbox'][0],g['bbox'][3]-g['bbox'][1])<=tol
                   or len(g.get('items',[]))==1 and g['items'][0][0]=='re')]
        selected=[g for g in near if g in candidates]
        if not selected:
            return [],[],band
        known={g['id'] for g in selected}
        while selected:
            box=geo.bounds(selected)
            added=[g for g in candidates if g['id'] not in known and
                   all(geo.gap(box,g['bbox'],axis)<=tol for axis in (0,1))]
            if not added:
                break
            selected.extend(added);known.update(g['id'] for g in added)
        paths=selected
    region=geo.bounds(list_flat(band))
    rules=[]; segments=[]
    for g in paths:
        box=g['bbox']; x,y,X,Y=box
        if limit and not geo.contains(limit,box,tol):
            continue
        if not limit and (Y<region[1]-scale or y>region[3]+scale or X<region[0]-scale or x>region[2]+scale):
            continue
        if X-x<=tol and Y-y>tol:
            parts=[(0,x,y,Y)]
        elif Y-y<=tol and X-x>tol:
            parts=[(1,y,x,X)]
        elif g is frame or len(g.get('items',[]))==1 and g['items'][0][0]=='re':
            parts=[(0,x,y,Y),(0,X,y,Y),(1,y,x,X),(1,Y,x,X)]
        else:
            continue
        segments.extend(parts); rules.append(g)
    cells=geo.ruled_cells(segments,tol) if {a for a,*_ in segments}=={0,1} else []
    # A complete grid may contain a spanning cell; an outer frame alone
    # is evidence for a region, not for a one-cell table.
    if len(cells)>1 and not any(geo.overlap(a,b,0)>0 and geo.overlap(a,b,1)>0 for i,a in enumerate(cells) for b in cells[i+1:]):
        grid=geo.bounds([{'bbox':b} for b in cells])
        if geo.contains(grid,first,tol) and not any(
                geo.overlap(grid,g['bbox'],0)>0 and geo.overlap(grid,g['bbox'],1)>0
                for g in ctx.available('images')):
            selected=[r for r in band if geo.contains(grid,geo.bounds(r),tol)]
            if selected and selected[0] is band[0]:
                assigned=[[] for b in cells]
                for g in list_flat(selected):
                    matches=[i for i,b in enumerate(cells) if geo.contains(b,g['bbox'])]
                    if len(matches)!=1:
                        break
                    assigned[matches[0]].append(g)
                else:
                    if sum(bool(c) for c in assigned)>1:
                        groups={}
                        for box,gs in zip(cells,assigned):
                            groups.setdefault(box[1],[]).append((gs,box))
                        return [sorted(v,key=lambda c:c[1][0]) for _,v in sorted(groups.items())],[g for g in rules if geo.contains(grid,g['bbox'],tol)],selected
    return [],[frame] if frame else [],band


def table(ctx,rows=None,normal=None):
    """TABLE proposes a leading region; cells are disjoint before parsing.
    Text alignment network inspired by Camelot and logical rows by Nurminen.
    """
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    if len(rows)<2 or ctx.page.get('raster_bbox'):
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
    note=None
    following=rows[len(band):]
    if following and re.match(r'^Notes?\s*:\s*\S',plain(ctx,following[0]),re.I) and geo.gap(box,geo.bounds(following[0]),1)<=ctx.params['grouping']['gap_multiplier']*geo.size(following[0]):
        selected=paragraph_extent(ctx,following)
        note=scoped(ctx,list_flat(selected),table_note)
    return node('table',[title,*out,note],items=rules)


def table_text_plan(ctx,rows,normal,strong):
    p=ctx.params['geometry']; scale=geo.size(rows[0])
    normal=normal_spacing(rows,scale,p) if strong else normal or normal_spacing(rows,scale,p)
    pitch=max(scale,normal)
    runs=[row_runs(ctx,r) for r in rows]
    # Find a two-dimensional alignment network near the leading edge.
    pairs=[]
    for i,r in enumerate(runs):
        if i and row_baseline(rows[i])-row_baseline(rows[i-1])>ctx.params['grouping']['gap_multiplier']*pitch:
            break
        if len(r)<2:
            if not strong and not pairs:
                break
            continue
        for j in range(i+1,len(runs)):
            if row_baseline(rows[j])-row_baseline(rows[j-1])>ctx.params['grouping']['gap_multiplier']*pitch:
                break
            q=runs[j]
            if len(r)==len(q) and all(aligned(ctx,a,b) for a,b in zip(r,q)):
                pairs.append((i,j,r,q))
                break
            if len(q)>=2 and not strong:
                break
        if pairs:
            break
        if not strong:
            break
    if not pairs:
        return [],[]
    i,j,ref,other=pairs[0]
    if i>0 and not strong:
        return [],[]
    boxes=[geo.bounds(a+b) for a,b in zip(ref,other)]
    corridors=geo.corridors(boxes,0)
    if len(corridors)!=len(ref)-1:
        return [],[]
    splits=[(a+b)/2 for a,b in corridors]
    # Ordinary aligned prose may be short, but needs positive table evidence
    # beyond the left margin: compact columns, numeric data, or a table frame.
    if not strong and not any(
            any(glyph_value(g).isdigit() or g.get('flags',0)&8 for g in a+b)
            or max(geo.bounds(a)[2]-geo.bounds(a)[0],geo.bounds(b)[2]-geo.bounds(b)[0])
               <=max(y-x for x,y in corridors)
            for a,b in zip(ref,other)):
        return [],[]
    starts=[row_baseline(rows[k]) for k,r in enumerate(runs) if len(r)==len(ref)
            and all(aligned(ctx,a,b) for a,b in zip(ref,r))]
    logical_pitch=median([b-a for a,b in zip(starts,starts[1:])] or [pitch])
    plans=[]; accepted=[]
    for k,r in enumerate(runs):
        if k and (row_baseline(rows[k])-row_baseline(rows[k-1])>ctx.params['grouping']['gap_multiplier']*pitch
                  or caption_start(ctx,rows[k]) or re.match(r'^(?:Table|Notes?)\s*[:0-9]',plain(ctx,rows[k]),re.I)):
            break
        assignments=[]
        for run in r:
            b=geo.bounds(run)
            first=sum(b[0]>=x for x in splits); last=sum(b[2]>x for x in splits)
            if first!=last and not (strong and k<i):
                break
            assignments.append((first,last,run))
        else:
            slots={a for a,b,_ in assignments}
            d=row_baseline(rows[k])-row_baseline(rows[k-1]) if k else 0
            # First-column text normally opens a row; a tight continuation
            # with the same leading style remains inside the preceding cell.
            continuation=plans and (0 not in slots and k>=i or strong and d<logical_pitch/p['paragraph_spacing_ratio'] and d<=pitch*p['paragraph_spacing_ratio'] and
                any(0==a and row_font(run)==row_font(plans[-1][0][0]) for a,_,run in assignments if plans[-1][0][0]))
            if not strong and len(slots)<2 and (not plans or d>pitch*p['paragraph_spacing_ratio']):
                break
            if not continuation:
                plans.append([])
            for a,b,run in assignments:
                cell=next((c for c in plans[-1] if c[1]==a and c[2]==b),None)
                if cell is None:
                    cell=[[],a,b];plans[-1].append(cell)
                cell[0].extend(run)
            accepted.append(rows[k])
            continue
        break
    if len(plans)<2 or len(accepted)<=j:
        return [],[]
    # Weak text networks must not steal unknown ink, graph labels or equations.
    # An explicit frame/title can still legitimately enclose such cells.
    if not strong and (not any(g.get('unicode','').strip() if g.get('unicode') else False
                               for g in list_flat(accepted))
            or any(abs(g.get('dir',[1,0])[1])>abs(g.get('dir',[1,0])[0])
                   for g in list_flat(accepted))
            or any('=' in plain(ctx,r) and sum(unicodedata.category(c)=='Sm'
                       for c in plain(ctx,r))>1 for r in accepted)):
        return [],[]
    # Empty positions remain empty; a span owns one cell, never copies.
    result=[]
    for plan in plans:
        if any(a<=d and c<=b for i,(_,a,b) in enumerate(plan) for _,c,d in plan[i+1:]):
            return [],[]
        y,Y=geo.bounds(list_flat([c[0] for c in plan]))[1::2]
        left=min(boxes[0][0],min(geo.bounds(c[0])[0] for c in plan))
        right=max(boxes[-1][2],max(geo.bounds(c[0])[2] for c in plan))
        edges=[left,*splits,right]
        occupied={j for _,a,b in plan for j in range(a,b+1)}
        plan+= [([],j,j) for j in range(len(edges)-1) if j not in occupied]
        result.append([(gs,[edges[a],y,edges[b+1],Y]) for gs,a,b in sorted(plan,key=lambda c:c[1])])
    return result,accepted


def table_title(ctx):
    return node('table_title',one_or_more(ctx,paragraph))


def table_positions(plans,ruled):
    """Convert already recognised cell edges to one-based grid positions."""
    boxes=[b for cells in plans for _,b in cells]
    xs=sorted({x for b in boxes for x in (b[0],b[2])}) if ruled else sorted({b[2] for cells in plans for _,b in cells[:-1]})
    ys=sorted({y for b in boxes for y in (b[1],b[3])}) if ruled else []
    for i,cells in enumerate(plans):
        positions=[]
        for j,(_,b) in enumerate(cells):
            if ruled:
                c,C=xs.index(b[0]),xs.index(b[2])
                r,R=ys.index(b[1]),ys.index(b[3])
            else:
                c=0 if j==0 else xs.index(b[0])+1
                C=len(xs)+1 if j==len(cells)-1 else xs.index(b[2])+1
                r,R=i,i+1
            positions.append(dict(row=r+1,column=c+1,rowspan=R-r,colspan=C-c))
        yield positions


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


def table_note(ctx):
    return node('table_note',one_or_more(ctx,paragraph))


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


def figure_proposals(ctx):
    """Join overlapping panels or panels sharing one external V4 caption."""
    if hasattr(ctx,'_figure_proposals'):
        return ctx._figure_proposals
    raw=layout_boxes(ctx,'image','chart')
    p=ctx.params['layout_detector']
    w,h=ctx.page['width'],ctx.page['height']
    caps=[c for c in layout_boxes(ctx,'figure_title') if c[2]-c[0]>=p['caption_min_page_width']*w
          and max((coverage(c,b) for b in raw),default=0)<p['caption_max_internal_overlap']]
    def anchor(b):
        found=[(max(0,c[1]-b[3]),i) for i,c in enumerate(caps)
               if -p['caption_above_tolerance']*h<=c[1]-b[3]<=p['caption_max_gap']*h and
               geo.overlap(b,c,0)>=p['caption_horizontal_overlap']*min(b[2]-b[0],c[2]-c[0])]
        return min(found)[1] if found else None
    groups=[]
    for b in raw:
        cap=anchor(b)
        joined=[q for q in groups if any(max(coverage(a,b),coverage(b,a))>=p['panel_overlap']
                or cap is not None and anchor(a)==cap for a in q)]
        for q in joined:
            groups.remove(q)
        groups.append([b]+list_flat(joined))
    out=[]
    for g in groups:
        b=[min(a[0] for a in g),min(a[1] for a in g),max(a[2] for a in g),max(a[3] for a in g)]
        area=(b[2]-b[0])*(b[3]-b[1])/(w*h)
        if area<p['figure_max_page_area'] and (anchor(b) is not None or area>=p['figure_min_page_area']) and not any(
                coverage(b,t)>p['table_formula_veto_coverage'] for t in layout_boxes(ctx,'table')):
            out.append(b)
    ctx._figure_proposals=out
    return out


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
        caption=None
        left,_,right,_=display_bounds(ctx,[ctx.objects[k] for k in ctx.scope_order])
        with ctx.scope(native+glyphs):
            picture=image(ctx,left,right,b)
        if caps:
            cap=min(caps,key=lambda c:c[1]-b[3])
            selected=[[g for g in r if g['id'] not in ctx.consumed and box_contains_center(g,cap)] for r in rows]
            selected=[r for r in selected if r]
            if selected:
                with ctx.scope(list_flat(selected)):
                    caption=figure_caption(ctx,selected)
        return node('figure',[picture,caption])
    return None


def figure(ctx,rows=None,normal=None):
    """FIGURE recognises a leading graphic band, then owns its caption."""
    if ctx.page.get('raster_bbox'):
        raise NoMatch()
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    gs=list_flat(rows); s=geo.size(gs); p=ctx.params['geometry']
    factor=ctx.params['grouping']['gap_multiplier']
    margin=factor*max(s,normal or s)
    graphics=ctx.available('images')+ctx.available('paths')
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
    caption=None
    if cap is not None:
        caption_rows=rows[cap:]
        if guided_caption is not None and any(box_contains_center(g,guided_caption) for g in caption_rows[0]):
            selected=[[g for g in r if g['id'] not in ctx.consumed and box_contains_center(g,guided_caption)]
                      for r in caption_rows]
            selected=[r for r in selected if r]
            if selected:
                with ctx.scope(list_flat(selected)):
                    caption=figure_caption(ctx,selected)
                return node('figure',[picture,caption])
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
            caption=figure_caption(ctx,caption_rows[:end],spacing)
    return node('figure',[picture,caption])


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


def figure_caption(ctx,rows=None,normal=None):
    rows=block_rows(ctx,ctx.available('glyphs')) if rows is None else rows
    children=[]
    while rows:
        children.append(paragraph(ctx,rows,normal))
        rows=[r for r in rows if r[0]['id'] not in ctx.consumed]
    if not children:
        raise NoMatch()
    return node('figure_caption',children)


# Lists and footnotes: marker belongs to the item, continuation lines belong
# to its paragraph. A sibling item can never be consumed inside the scope.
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


def list_flat(rows):
    return [g for r in rows for g in r]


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
                     'figure':r'image(?: figure_caption)?',
                     'image':r'',
                     'figure_caption':r'paragraph(?: paragraph)*',
                     'table':r'(?:table_title )?table_row(?: table_row)*(?: table_note)?',
                     'table_row':r'table_cell(?: table_cell)*',
                     'table_title':r'paragraph(?: paragraph)*', 'table_note':r'paragraph(?: paragraph)*'}
    def walk(n,seen,parent=None,in_maths=False):
        in_maths=in_maths or n['type']=='mathml_expression'
        if n['type']=='image' and (parent!='figure' or not n.get('objects') or 'scene_crop' not in n):
            raise ValueError('Image requires owned graphics in a figure')
        if n['type'] in ('figure_text','image_marker','coordinates','subfigure'):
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
