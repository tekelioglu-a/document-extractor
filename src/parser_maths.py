"""Mathematical recognition evidence and non-production utilities."""
import unicodedata

import geometry as geo
from parser_context import NoMatch
from emitter import node, mathml
from physical_profiles import glyph_value, glyph_style
from xml.etree.ElementTree import tostring
from geometry import script_baseline
from physical_profiles import plain, maths_rules, script_size, centre, layout_boxes, box_contains_center, operator_prefix, formula_atoms

import physical_brackets as brackets
## @brief Evaluate positive mathematical evidence without consuming the glyphs.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param token Current lexical candidate or expected source token.
# @return Boolean result of the stated condition.
def math_evidence(ctx,token):
    value=plain(ctx,token)
    if not value:
        return False
    operators=any(operator_prefix(ctx,token[i:])[0] for i in range(len(token)) if glyph_value(token[i])[0] in ctx.params['_operator_index'])
    return (any(c in ctx.params['_delimiter_extenders'] or any(c in v for v in ctx.params['maths']['delimiter_components'].values()) for c in value)
            or any(c in '=≠≤≥≈≡∼∝√∛∜∂∇±∓×÷∞∈∉⊂⊆→↔' for c in value)
            or operators and (not value.isalpha() or len(geo.baseline_rows(token,ctx.params['geometry']['baseline_tolerance']))>1)
            or any(c in '+−*/' for c in value) and any(c.isdigit() for c in value))



## @brief Map visual formula proposals to whole native glyphs in this scope.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @return List of physical ID sets in scoped mathematical proposals.
def neural_math(ctx,gs):
    """Map visual formula proposals to whole native glyphs in this scope."""
    groups=[]
    available={g['id'] for g in gs}
    for q in ctx.page.get('recognition_candidates',{}).get('mathematical_array',[]):
        ids=set(q.get('glyph_ids',[]))
        if ids and ids<=available:
            groups.append(ids)
    for b in layout_boxes(ctx,'inline_formula','display_formula'):
        from physical_profiles import formula_members
        group=formula_members(ctx,gs,b)
        if not group:
            continue
        value=plain(ctx,group).strip()
        if not value:
            continue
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



## @brief Order available mathematical glyphs for left-to-right operand selection.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Available glyph records ordered by horizontal position and baseline.
def maths_order(ctx):
    return sorted(ctx.available('glyphs'),key=lambda g:(g['bbox'][0],geo.baseline(g),g['id']))



## @brief Test whether the glyph represents an eligible combining or accent symbol.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param g Physical glyph or object to inspect.
# @return Boolean indicating whether the glyph is a combining mark or configured accent.
def accent_symbol(ctx,g):
    return all(unicodedata.category(c).startswith('M') or c in ctx.params['maths']['accent_symbols']
               for c in glyph_value(g))



## @brief Find the local base glyph physically overlapped by the proposed accent.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param accent Candidate combining mark or accent glyph whose base is sought.
# @param items Physical records in the current inherited scope.
# @return Best neighbouring base glyph or None if no candidate overlaps.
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



## @brief Calculate the effective baseline displacement between a script and its proposed base.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param g Physical glyph or object to inspect.
# @param root Root or anchor record within the current scope.
# @return Signed effective-baseline displacement in page units.
def script_delta(ctx,g,root):
    return script_baseline(ctx,g)-script_baseline(ctx,root)



## @brief Find nonoverlapping local script or accent slots without crossing a sibling operand.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param base Candidate base glyphs or base semantic node.
# @param others Other eligible local glyphs or objects, excluding the anchor.
# @return Mapping of script positions to nonoverlapping physical glyph groups.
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



## @brief Resolve the leading base and its attachments to a specific MathML decoration production.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Tuple of the computed values in the order established by the implementation.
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



## @brief Consume the requested glyphs and construct a MathML token with appropriate operator or style
#   attributes.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @param op Registered mathematical operator evidence, if any.
# @return MathML token node with the effective Unicode content and applicable attributes.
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



## @brief Serialize a semantic maths subtree as a namespaced MathML document.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param result Output record or subtree to inspect or serialize.
# @return Serialized namespaced MathML markup.
def ElementMath(result):
    return '<math xmlns="http://www.w3.org/1998/Math/MathML">'+tostring(mathml(result),encoding='unicode')+'</math>'



## @brief Locate the leading radical, its bar, radicand and optional index without consuming them.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Tuple of the computed values in the order established by the implementation.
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



## @brief Use complete scoped physical array candidates; no cross-sibling ownership.
# @details This is local evidence for the maths grammar; retain the original physical glyph identities.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Scoped delimiter and cell plan, or None when no candidate fits.
def matrix_parts(ctx):
    """Use complete scoped physical array candidates; no cross-sibling ownership."""
    from table_profiles import mathematical_array_grid, ArrayGrid
    available={g['id']:g for g in ctx.available('glyphs')}
    for candidate in ctx.page.get('recognition_candidates',{}).get('mathematical_array',[]):
        ids=candidate.get('glyph_ids',[])
        if not ids or not set(ids)<=available.keys():
            continue
        box=geo.bounds([available[k] for k in ids])
        if any(g['bbox'][2]<box[0]-.1*geo.size([g]) and not glyph_value(g).isspace() for g in available.values() if g['id'] not in ids):
            continue
        left=(candidate['left_symbol'],[available[k] for k in candidate['left_ids']]) if candidate['left_symbol'] else None
        right=(candidate['right_symbol'],[available[k] for k in candidate['right_ids']]) if candidate['right_symbol'] else None
        return left,right,ArrayGrid([[[available[k] for k in cell] for cell in row] for row in candidate['cells']],candidate.get('spans',[]))
    # Limited native fallback for synthetic or older physical scopes.
    if len(available)>250:
        return None
    return mathematical_array_grid(ctx,list(available.values()))
