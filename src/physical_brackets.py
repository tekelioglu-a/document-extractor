"""Non-owning physical delimiter geometry and assembly proposals."""
from geometry import size, bounds


## @brief A side-effect-free proposal; also used for pairs.
# @details A proposal must preserve the complete original component chain for later grammatical
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @param first Leading glyph, object or candidate in the scoped sequence.
# @return Unique complete delimiter symbol and component chain, or None if ambiguous.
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
        ## @brief Calculate the alignment edge of a delimiter component for assembly.
        # @details A proposal must preserve the complete original component chain for later grammatical
        #   recognition.
        # @param g Physical glyph or object to inspect.
        # @return Tuple of the computed values in the order established by the implementation.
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
        return None
    return winners[0]


## @brief Test eligibility against configured delimiter pairs, components and extenders.
# @details A proposal must preserve the complete original component chain for later grammatical
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param g Physical glyph or object to inspect.
# @return Boolean result of the stated condition.
def is_delimiter(ctx,g):
    symbol=g.get('unicode')
    pairs=ctx.params['maths']['delimiter_pairs']
    return (symbol in pairs or symbol in pairs.values() or symbol in ctx.params['_delimiter_extenders']
            or any(symbol in parts for parts in ctx.params['maths']['delimiter_components'].values()))


## @brief Propose a complete physical delimiter from a single glyph or matching component chain.
# @details A proposal must preserve the complete original component chain for later grammatical
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @param first Leading glyph, object or candidate in the scoped sequence.
# @return Delimiter symbol and original physical chain, or None without a match.
def delimiter(ctx,gs,first):
    symbol=first.get('unicode')
    pairs=ctx.params['maths']['delimiter_pairs']
    if symbol=='|':
        b=fence_bounds([first]); h=b[3]-b[1]
        # A norm may be painted as two adjacent single bars. Use the
        # complete visible span, not Unicode alone, and never cross ink.
        neighbours=[]
        for g in gs:
            if g is first or g.get('unicode')!='|':
                continue
            q=fence_bounds([g]); z=q[3]-q[1]
            from geometry import overlap,gap
            if abs(h-z)<=.12*max(h,z) and overlap(b,q,1)>=.9*max(h,z) and gap(b,q,0)<=.12*max(h,z):
                lo,hi=sorted(((b[0]+b[2])/2,(q[0]+q[2])/2))
                if not any(t not in (g,first) and not (t.get('unicode') or '').isspace() and
                           lo<(t['bbox'][0]+t['bbox'][2])/2<hi and overlap(b,t['bbox'],1)>0 for t in gs):
                    neighbours.append(g)
        if len(neighbours)==1:
            return '‖',sorted([first,neighbours[0]],key=lambda g:g['bbox'][0])
    if symbol in pairs or symbol in pairs.values():
        return symbol,[first]
    if not is_delimiter(ctx,first):
        return None
    return assembled(ctx,gs,first)


## @brief Horizontal advances and the visible vertical span of a fence.
# @details A proposal must preserve the complete original component chain for later grammatical
#   recognition.
# @param chain Ordered physical components of one delimiter.
# @return List of resulting values in the order established by the implementation.
def fence_bounds(chain):
    """Horizontal advances and the visible vertical span of a fence."""
    b=bounds(chain)
    ink=bounds([{'bbox':g.get('ink_bbox') or g['bbox']} for g in chain])
    return [b[0],min(b[1],ink[1]),b[2],max(b[3],ink[3])]


