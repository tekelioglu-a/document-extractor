"""Reconstruct complete delimiters in the existing mathematical scope."""
from geometry import size, baseline, bounds, overlap
from parser_context import NoMatch
from emitter import node


def assembled(ctx, gs, first):
    """A side-effect-free proposal; also used for pairs."""
    ext=ctx.params['_delimiter_extenders']
    geom=ctx.params['geometry']
    winners=[]
    for symbol,parts in ctx.params['maths']['delimiter_components'].items():
        if first.get('unicode') not in ext and first.get('unicode') not in parts:
            continue
        left=symbol in ctx.params['maths']['delimiter_pairs']
        middle=parts[1] if len(parts)==3 else None
        def stem(g):
            x,_,X,_=g['bbox']
            if g['unicode'] in ext:
                return x,X
            edge=x if left != (g['unicode']==middle) else X
            return edge,edge
        for top in gs:
            if top['unicode']!=parts[0]:
                continue
            anchor=stem(top)[0]
            tol=geom['baseline_tolerance']*size([top])
            chain=[top]; seen_middle=False
            while True:
                prev=chain[-1]; _,y,_,Y=prev['bbox']
                candidates=[]
                for g in gs:
                    c=g.get('unicode')
                    if c is None or c not in ext and c not in (parts[-1],middle):
                        continue
                    lo,hi=stem(g); _,a,_,A=g['bbox']
                    overlap=geom['delimiter_overlap_ratio']*min(Y-y,A-a)
                    if a>y and lo-tol<=anchor<=hi+tol and -overlap<=a-Y<=tol:
                        candidates.append(g)
                if len(candidates)!=1:
                    break
                g=candidates[0]; c=g['unicode']; chain.append(g)
                if c==parts[-1]:
                    if (middle is None or seen_middle) and first in chain:
                        winners.append((symbol,chain))
                    break
                if c==middle:
                    if seen_middle:
                        break
                    seen_middle=True
    if len(winners)!=1:
        raise NoMatch()
    return winners[0]


def is_delimiter(ctx,g):
    symbol=g.get('unicode')
    pairs=ctx.params['maths']['delimiter_pairs']
    return (symbol in pairs or symbol in pairs.values() or symbol in ctx.params['_delimiter_extenders']
            or any(symbol in parts for parts in ctx.params['maths']['delimiter_components'].values()))


def delimiter(ctx,gs,first):
    symbol=first.get('unicode')
    pairs=ctx.params['maths']['delimiter_pairs']
    if symbol in pairs or symbol in pairs.values():
        return symbol,[first]
    if not is_delimiter(ctx,first):
        raise NoMatch()
    return assembled(ctx,gs,first)


def emit_delimiter(ctx,plan):
    symbol,chain=plan
    ctx.consume(chain)
    return node('mo',items=chain,value=symbol,attributes={'stretchy':'true','fence':'true'})


def extensible_delimiter(ctx):
    gs=ctx.available('glyphs')
    if not gs:
        raise NoMatch()
    first=min(gs,key=lambda g:(g['bbox'][0],baseline(g),g['id']))
    return emit_delimiter(ctx,assembled(ctx,gs,first))


def fence_bounds(chain):
    """Horizontal advances and the visible vertical span of a fence."""
    b=bounds(chain)
    ink=bounds([{'bbox':g.get('ink_bbox') or g['bbox']} for g in chain])
    return [b[0],min(b[1],ink[1]),b[2],max(b[3],ink[3])]


def paired(ctx,gs):
    """Recognise the first complete fence, with a stack for nested pairs."""
    pairs=ctx.params['maths']['delimiter_pairs']
    if not gs:
        raise NoMatch()
    opening=delimiter(ctx,gs,gs[0])
    if opening[0] not in pairs:
        raise NoMatch()
    lb=fence_bounds(opening[1]); stack=[(opening[0],lb)]; used={g['id'] for g in opening[1]}
    for g in gs:
        if g['id'] in used or g['bbox'][0]<lb[2]:
            continue
        try:
            right=delimiter(ctx,gs,g)
        except NoMatch:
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

