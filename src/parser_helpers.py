"""Parser operations independent of grammatical productions."""
import builtins
import re
import geometry as geo
from parser_context import NoMatch, attempt, optional, terminal
from emitter import node
from physical_profiles import glyph_value, row_font, word_gap
from physical_profiles import block_rows




## @brief Find the first physical line within the current scope.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Leading visible physical row of the current scope.
def first_row(ctx):
    rows=block_rows(ctx,ctx.available('glyphs'))
    if not rows:
        raise NoMatch()
    return rows[0]



## @brief Execute the supplied production with only its permitted physical items visible.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @param fn Callable to execute using the current context.
# @return Value returned by the supplied production under the restricted scope.
def scoped(ctx, items, fn):
    with ctx.scope(items):
        return attempt(ctx,fn)



## @brief Consume and represent one physical glyph using its effective label.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param g Physical glyph or object to inspect.
# @param kind Requested record, object or grammatical node type.
# @return Semantic node for the consumed physical glyph.
def glyph_node(ctx,g,kind='glyph'):
    terminal(ctx,g)
    return node(kind,items=[g],value=glyph_value(g))



## @brief Verify exact occurrence ownership of a completed PAGE production.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param p Point, parameters or local profile supplied by the caller.
# @param physical_number Physical sheet number.
# @return Completed logical page node including unassigned objects.
def finish_page(ctx,p,physical_number):
    """Verify exact occurrence ownership of a completed PAGE production."""
    p['physical_number']=physical_number
    p['unassigned']=[g['id'] for g in ctx.available()]
    p['physical_object_count']=len(ctx.objects)
    p['unassigned_glyphs']=[g['id'] for g in ctx.available('glyphs')]
    ## @brief Collect emitted physical IDs for ownership inspection.
    # @details Keep non-production utilities separate from the grammar and preserve inherited physical
    #   scopes.
    # @param n Current tree node or local record under examination.
    # @return Physical IDs referenced by the semantic subtree.
    def emitted(n):
        return set(n.get('objects',[])).union(*(emitted(c) for c in n['children']))
    if emitted(p)!=ctx.consumed:
        raise ValueError('Emitted IDs differ from committed physical IDs')
    return p



## @brief Map alternate source metadata keys to canonical semantic fields.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param key Stable field or record identifier.
# @return Canonical grammar metadata field name.
def metadata_field(key):
    name=key.lower().replace(' ','_')
    return {'authors':'author','institutions':'institution','publishers':'publisher',
            'datepublished':'publication_date','date_published':'publication_date',
            'categories':'category'}.get(name,name)



## @brief Identify a possible printed page number rather than arbitrary prose.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param value Input value to inspect, normalize, serialize or store.
# @return Recognized page number or None if the value is not a page number.
def page_number_value(value):
    return bool(re.fullmatch(r'(?:page\s+)?(?:\d+|[ivxlcdm]+)',value,re.I))



## @brief Calculate the displayed union of the supplied physical objects.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @return List of resulting values in the order established by the implementation.
def display_bounds(ctx,items):
    b=geo.bounds(items)
    return [max(0,b[0]),max(0,b[1]),min(ctx.page['width'],b[2]),min(ctx.page['height'],b[3])]



## @brief Probe a grammatical rule without retaining its speculative ownership.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param fn Callable to execute using the current context.
# @return Boolean result of the stated condition.
def optional_probe(ctx,fn):
    mark=ctx.checkpoint(); boundaries=ctx.boundaries.copy()
    try:
        return optional(ctx,fn) is not None
    finally:
        ctx.rollback(mark);ctx.boundaries=boundaries



## @brief Recognize the next ordinary glyph when no specialised production accepts it.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Semantic node for the next ordinary glyph.
def ordinary_glyph(ctx):
    gs=ctx.available('glyphs')
    return glyph_node(ctx,gs[0] if len(gs)==1 else first_row(ctx)[0])



## @brief Translate one logical page subtree into its original sheet coordinates.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param n Current tree node or local record under examination.
# @param offset X and Y coordinates of the logical viewport on the physical sheet.
# @return None; effects are applied to the explicitly provided state or destination.
def translate_page_node(n,offset):
    """Translate semantic geometry from a logical viewport to physical XY."""
    dx,dy=offset if isinstance(offset,(tuple,list)) else (offset,0)
    if 'bbox' in n:
        b=n['bbox'];n['bbox']=[b[0]+dx,b[1]+dy,b[2]+dx,b[3]+dy]
    if 'typography' in n and n['typography']['bbox'] is not None:
        b=n['typography']['bbox']
        n['typography']['bbox']=[b[0]+dx,b[1]+dy,b[2]+dx,b[3]+dy]
    for child in n['children']:
        translate_page_node(child,(dx,dy))


## @brief Extract the requested metadata subfield as a sequence.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param value Input value to inspect, normalize, serialize or store.
# @param key Stable field or record identifier.
# @return Sequence of values for the requested metadata key.
def metadata_values(value,key):
    items=value.get(key,[])
    return items if isinstance(items,builtins.list) else [items] if items else []


## @brief Compare typography evidence for possible figure labels or captions.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param a First input object, bounding box or scalar for the comparison.
# @param q Other local physical object or candidate profile.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return Boolean result of the stated condition.
def figure_same_style(a,q,params):
    return (row_font(a)==row_font(q) and geo.relative_difference(geo.size(a),geo.size(q))
            <params['paragraph']['minimum_relative_font_size_difference'])


## @brief Test whether the supplied bounds fall inside a recognized maths subtree.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param n Current tree node or local record under examination.
# @param b Second input object, bounding box or scalar for the comparison.
# @return Boolean result of the stated condition.
def inside_maths(n,b):
    return ('bbox' in n and geo.contains(n['bbox'],b) and
            (n['type']=='mathml_expression' or any(inside_maths(c,b) for c in n['children'])))

## @brief Index committed physical proposals, not URL syntax.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Complete physical URI candidates contained in this grammar scope.
def url_candidates(ctx):
    """Index committed physical proposals, not URL syntax."""
    if not hasattr(ctx,'_url_index'):
        ctx._url_index={}
        for q in ctx.page.get('recognition_candidates',{}).get('url',[]):
            if q.get('glyph_ids'):
                ctx._url_index.setdefault(q['glyph_ids'][0],[]).append(q)
    return ctx._url_index


## @brief Emit scoped line content; a complete URL may absorb internal line breaks.
# @details Keep non-production utilities separate from the grammar and preserve inherited physical
#   scopes.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param paths Eligible drawing paths or physical source paths for the operation.
# @param parse_plain Callback recognizing ordinary text in the local line scope.
# @param parse_url Callback consuming a complete physical URI candidate.
# @return Recognized semantic nodes for the physical row.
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
