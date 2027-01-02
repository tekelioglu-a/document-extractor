"""Grammatical delimiter pairing and committed MathML emission."""
from geometry import baseline, overlap
from parser_context import NoMatch
from emitter import node
from physical_brackets import assembled, delimiter, fence_bounds


## @brief Consume a verified physical delimiter plan exactly once and emit a stretchy MathML operator.
# @details Do not emit a separate glyph for a component already owned by a complete delimiter.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param plan Candidate recognition plan; it is not ownership until committed.
# @return Recognized semantic node; a failed production may raise NoMatch.
def emit_delimiter(ctx,plan):
    symbol,chain=plan
    ctx.consume(chain)
    return node('mo',items=chain,value=symbol,attributes={'stretchy':'true','fence':'true'})


## @brief Recognize one complete extensible delimiter in the current maths scope.
# @details Do not emit a separate glyph for a component already owned by a complete delimiter.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return MathML operator representing the complete delimiter chain.
def extensible_delimiter(ctx):
    gs=ctx.available('glyphs')
    if not gs:
        raise NoMatch()
    first=min(gs,key=lambda g:(g['bbox'][0],baseline(g),g['id']))
    plan=assembled(ctx,gs,first)
    if plan is None:
        raise NoMatch()
    return emit_delimiter(ctx,plan)


## @brief Recognise the first complete fence, with a stack for nested pairs.
# @details Do not emit a separate glyph for a component already owned by a complete delimiter.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @return Tuple of the computed values in the order established by the implementation.
def paired(ctx,gs):
    """Recognise the first complete fence, with a stack for nested pairs."""
    pairs=ctx.params['maths']['delimiter_pairs']
    if not gs:
        raise NoMatch()
    opening=delimiter(ctx,gs,gs[0])
    if opening is None or opening[0] not in pairs:
        raise NoMatch()
    lb=fence_bounds(opening[1]); stack=[(opening[0],lb)]; used={g['id'] for g in opening[1]}
    for g in gs:
        if g['id'] in used or g['bbox'][0]<lb[2]:
            continue
        right=delimiter(ctx,gs,g)
        if right is None:
            continue
        symbol,chain=right; rb=fence_bounds(chain)
        if not overlap(lb,rb,1):
            continue
        used.update(q['id'] for q in chain)
        previous,box=stack[-1]
        # Match comparable vertical spans; a shorter nested symmetric fence
        # must not close its taller parent.
        height=max(box[3]-box[1],rb[3]-rb[1])
        aligned=overlap(box,rb,1)>=height*ctx.params['geometry']['delimiter_pair_min_vertical_overlap_ratio']
        if symbol==pairs[previous] and aligned:
            stack.pop()
            if not stack:
                inside=[q for q in gs if q not in opening[1]+chain and
                        lb[2]<=(q['bbox'][0]+q['bbox'][2])/2<=rb[0]]
                if not inside:
                    raise NoMatch()
                return opening,inside,right
        elif symbol in pairs:
            stack.append((symbol,rb))
        else:
            raise NoMatch()
    raise NoMatch()

