"""Parser operations independent of grammatical productions."""
import builtins
import re
import geometry as geo
from parser_context import NoMatch, attempt, optional, terminal
from emitter import node
from physical_profiles import glyph_value, row_font, word_gap
from physical_profiles import block_rows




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



def page_number_value(value):
    return bool(re.fullmatch(r'(?:page\s+)?(?:\d+|[ivxlcdm]+)',value,re.I))



def display_bounds(ctx,items):
    b=geo.bounds(items)
    return [max(0,b[0]),max(0,b[1]),min(ctx.page['width'],b[2]),min(ctx.page['height'],b[3])]



def optional_probe(ctx,fn):
    mark=ctx.checkpoint(); boundaries=ctx.boundaries.copy()
    try:
        return optional(ctx,fn) is not None
    finally:
        ctx.rollback(mark);ctx.boundaries=boundaries



def ordinary_glyph(ctx):
    gs=ctx.available('glyphs')
    return glyph_node(ctx,gs[0] if len(gs)==1 else first_row(ctx)[0])



def translate_page_node(n,offset):
    """Translate one logical page subtree into its original sheet coordinates."""
    if 'bbox' in n:
        b=n['bbox'];n['bbox']=[b[0]+offset,b[1],b[2]+offset,b[3]]
    if 'typography' in n and n['typography']['bbox'] is not None:
        b=n['typography']['bbox'];n['typography']['bbox']=[b[0]+offset,b[1],b[2]+offset,b[3]]
    for child in n['children']:
        translate_page_node(child,offset)


def metadata_values(value,key):
    items=value.get(key,[])
    return items if isinstance(items,builtins.list) else [items] if items else []


def figure_same_style(a,q,params):
    return (row_font(a)==row_font(q) and geo.relative_difference(geo.size(a),geo.size(q))
            <params['paragraph']['minimum_relative_font_size_difference'])


def inside_maths(n,b):
    return ('bbox' in n and geo.contains(n['bbox'],b) and
            (n['type']=='mathml_expression' or any(inside_maths(c,b) for c in n['children'])))

def url_candidates(ctx):
    """Index committed physical proposals, not URL syntax."""
    if not hasattr(ctx,'_url_index'):
        ctx._url_index={}
        for q in ctx.page.get('recognition_candidates',{}).get('url',[]):
            if q.get('glyph_ids'):
                ctx._url_index.setdefault(q['glyph_ids'][0],[]).append(q)
    return ctx._url_index


def row_content(ctx,rows,paths,parse_plain,parse_url):
    """Emit scoped line content; a complete URL may absorb internal line breaks.

    The caller has already selected its grammatical paragraph/heading.
    A candidate must be contiguous in its reading order and fully contained.
    """
    index=url_candidates(ctx)
    flat=[(g,i) for i,r in enumerate(rows) for g in r]
    ids=[g['id'] for g,_ in flat]
    out=[]; pos=0; last_row=None
    while pos<len(flat):
        g,row=flat[pos]
        if last_row is not None and row!=last_row:
            out.append(node('line_break'))
        join=bool(pos and row==last_row and not glyph_value(flat[pos-1][0]).isspace()
                  and not glyph_value(g).isspace() and not word_gap(ctx,flat[pos-1][0],g))
        candidate=next((q for q in index.get(g['id'],[]) if
                        ids[pos:pos+len(q['glyph_ids'])]==q['glyph_ids'] and
                        not set(q['glyph_ids'])&ctx.consumed),None)
        if candidate:
            end=pos+len(candidate['glyph_ids'])
            members=[g for g,_ in flat[pos:end]]
            with ctx.scope(members):
                recognised=optional(ctx,parse_url)
            if recognised is not None:
                out.append(node('text',[recognised],value=recognised['value'],**({'join_previous':True} if join else {})))
                last_row=flat[end-1][1];pos=end
                continue
        end=pos+1
        while end<len(flat) and flat[end][1]==row:
            if any(ids[end:end+len(q['glyph_ids'])]==q['glyph_ids'] and
                   not set(q['glyph_ids'])&ctx.consumed for q in index.get(ids[end],[])):
                break
            end+=1
        group=[g for g,_ in flat[pos:end]]
        b=geo.bounds(group); margin=geo.size(group)*ctx.params['geometry']['fraction_margin_em']
        bars=[p for p in paths if p['id'] not in ctx.consumed and geo.overlap(b,p['bbox'],0)>0
              and b[1]-margin<=p['bbox'][1]<=p['bbox'][3]<=b[3]+margin]
        with ctx.scope(group+bars):
            parts=parse_plain(ctx)
        if parts and join:
            parts[0]['join_previous']=True
        out.extend(parts)
        last_row=row;pos=end
    return out
