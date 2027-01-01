"""Parser operations independent of grammatical productions."""
import builtins
import re
import geometry as geo
from parser_context import NoMatch, attempt, optional, terminal
from emitter import node
from physical_profiles import glyph_value, row_font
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
