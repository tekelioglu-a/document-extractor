"""Recursive Presentation MathML recognition using physical evidence."""

import geometry as geo
from parser_context import NoMatch, attempt, alternative, optional
from emitter import node
from physical_profiles import glyph_value, row_baseline
from geometry import maths_baseline
from physical_profiles import word_gap, rule_candidate, maths_rules, formula_atoms, fraction_operands

import parser_bracket as brackets
from parser_helpers import scoped, optional_probe
extensible_delimiter=brackets.extensible_delimiter
from parser_maths import math_evidence, maths_order, accent_symbol, script_candidates, decoration, math_leaf, radical_parts, matrix_parts, ElementMath
## @brief Recursively parse the assigned mathematical operands and relevant rules within their local
#   scope.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param items Physical records in the current inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def maths_subtree(ctx,items):
    if not items:
        return node('none')
    b=geo.bounds(items); tol=geo.size(items)*ctx.params['geometry']['fraction_margin_em']
    paths=[g for g in maths_rules(ctx) if geo.contains(b,g['bbox'],tol) or
           geo.overlap(b,g['bbox'],0)>0 and b[1]<=g['bbox'][1]<=g['bbox'][3]<=b[3]
           and all(fraction_operands(ctx,g,items,geo.size(items)))]
    with ctx.scope(items+paths):
        return mrow(ctx)



## @brief Recognize a script or accent decoration only when it matches the requested MathML production.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param expected Expected production, token or type used to validate the match.
# @return Semantic MathML decoration node, or raises NoMatch.
def decorated(ctx,expected):
    kind,base,groups,op=decoration(ctx)
    if kind!=expected:
        raise NoMatch()
    return decorate_base(ctx,math_leaf(ctx,base,op),kind,groups)



## @brief Build the exact MathML decoration children in their required order, recursively parsing
#   scripts.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param base Candidate base glyphs or base semantic node.
# @param kind Requested record, object or grammatical node type.
# @param groups Grouped physical operand, script or content records.
# @return MathML subtree with the base and correctly ordered recursive attachments.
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



## @brief Recognize a base with a lower-right subscript.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def msub(ctx):
    return decorated(ctx,'msub')



## @brief Recognize a base with an upper-right superscript.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def msup(ctx):
    return decorated(ctx,'msup')



## @brief Recognize a base with both lower and upper right scripts.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def msubsup(ctx):
    return decorated(ctx,'msubsup')



## @brief Recognize left and right script positions using MathML prescripts.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def mmultiscripts(ctx):
    return decorated(ctx,'mmultiscripts')



## @brief Recognize a base with an over-accent or upper limit.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def mover(ctx):
    return decorated(ctx,'mover')



## @brief Recognize a base with an under-accent or lower limit.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def munder(ctx):
    return decorated(ctx,'munder')



## @brief Recognize a base with both lower and upper attachments.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def munderover(ctx):
    return decorated(ctx,'munderover')



## @brief Choose the appropriate script production once from verified physical evidence.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return First recognized script or accent production.
def decorated_expression(ctx):
    # Select once; each actual production still owns recognition and emission.
    kind,_,_,_=decoration(ctx)
    return attempt(ctx,globals()[kind])



## @brief Convert an owned physical blank into a positive MathML advance.
# @details MathML defaults an unspecified mspace width to zero. Use its actual
#   PDF advance relative to the local font, without adding a second glyph.
# @param ctx Current parser context.
# @param g Physical whitespace glyph.
# @return Semantic mspace owning exactly the supplied glyph.
def math_space(ctx,g):
    width=max(.05,(g['bbox'][2]-g['bbox'][0])/max(geo.size([g]),.01))
    ctx.consume([g])
    return node('mspace',items=[g],attributes={'width':f'{width:.3g}em'})


## @brief Recognize a sequence of mathematical elements while consuming each physical occurrence once.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return MathML subtree representing the scoped sequence.
def mrow(ctx):
    glyphs=ctx.available('glyphs')
    # Physical duplicate advances are non-emitting only when their visible
    # counterpart belongs to this grammatical scope.
    ids={g['id'] for g in glyphs}
    advances=[g for g in glyphs if ids.intersection(g.get('redundant_advance_of',()))]
    ctx.consume(advances)
    children=[]
    while ctx.available('glyphs'):
        # Whitespace must not become the base of an inferred script. A
        # Roman connective embedded in a mathematical cell remains text.
        ordered=maths_order(ctx)
        if glyph_value(ordered[0]).isspace():
            children.append(math_space(ctx,ordered[0]))
            continue
        from physical_profiles import roman_connective
        words=roman_connective(ctx,ordered)
        if words:
            ctx.consume(words)
            children.append(node('mtext',items=words,value=''.join(glyph_value(g) for g in words)))
            continue
        n=optional(ctx,mathml_element)
        if n is None:
            items=[g for _,group,_,_,_ in formula_atoms(ctx,ctx.available('glyphs')) for g in group]
            if glyph_value(items[0]).isspace():
                children.append(math_space(ctx,items[0]))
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
        # A geometric gap after a complete array is meaningful even if the
        # PDF does not encode a space glyph. Add a non-owning advance only
        # between siblings; never invent physical IDs or widen a cell.
        if children and any(c['type']=='mtable' for c in children[-1].get('children',[])):
            a,b=children[-1].get('bbox'),n.get('bbox')
            if a and b:
                gap=(b[0]-a[2])/max(geo.size(glyphs),.01)
                if gap>.25:
                    children.append(node('mspace',attributes={'width':f'{min(gap,2):.3g}em'}))
        children.append(n)
    if not children and not advances:
        raise NoMatch()
    return children[0] if len(children)==1 and not advances else node('mrow',children,items=advances)



## @brief Recognize a named mathematical function as a logical expression rather than unrelated letters.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def maths_function(ctx):
    gs=maths_order(ctx)
    if not gs:
        raise NoMatch()
    for name in ctx.params['maths']['function_names']:
        base=gs[:len(name)]
        if ''.join(glyph_value(g) for g in base)==name and len(geo.baseline_rows(base,ctx.params['geometry']['baseline_tolerance']))==1:
            return math_leaf(ctx,base)
    raise NoMatch()



## @brief Dispatch the mathematical alternatives in the approved precedence order.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized individual MathML element.
def mathml_element(ctx):
    return alternative(ctx,mathematical_array,mfrac,mroot,msqrt,bar_decoration,fenced_expression,extensible_delimiter,maths_function,decorated_expression,protected_operator)



## @brief Recognize an ordinary matched-delimiter mathematical group within its scope.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return MathML fenced group or ordinary grammatical rejection.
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



## @brief Recognize a registered mathematical operator without stealing sibling scripts.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def protected_operator(ctx):
    _,_,base,op,groups=formula_atoms(ctx,ctx.available('glyphs'))[0]
    if not op or groups:
        raise NoMatch()
    return math_leaf(ctx,base,op)



## @brief Wrap the recursively recognized Presentation MathML root in its document semantic node.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param structural Whether only structural maths recognizers should be tried.
# @return Document semantic wrapper with the MathML subtree and serialized markup.
def mathml_expression(ctx,structural=False):
    result=alternative(ctx,mfrac,mroot,msqrt,bar_decoration) if structural else mrow(ctx)
    wrapper=ElementMath(result)
    return node('mathml_expression',[result],mathml=wrapper)



## @brief Recognize a fraction from a physical bar and its two local operand groups.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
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



## @brief Exclude positive formula rules from margin/footnote boundary evidence.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param path File path or physical path record for the current operation.
# @param gs Physical glyph records belonging to this candidate scope.
# @param s Local font or geometric scale in page units.
# @return Boolean result of the stated condition.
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



## @brief A tight drawn over/underbar on a mathematical operand, not a divider.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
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



## @brief Recognize a radical and its radicand when no explicit root index is present.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def msqrt(ctx):
    radical,path,radicand,index=radical_parts(ctx)
    if index:
        raise NoMatch()
    ctx.consume([radical,path])
    return node('msqrt',[maths_subtree(ctx,radicand)],items=[radical,path])



## @brief Recognize an indexed radical with the radicand and index as distinct children.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def mroot(ctx):
    radical,path,radicand,index=radical_parts(ctx)
    if not index:
        raise NoMatch()
    ctx.consume([radical,path])
    return node('mroot',[maths_subtree(ctx,radicand),maths_subtree(ctx,index)],items=[radical,path])



## @brief Consume a complete array candidate and emit its optional fences and recursively parsed grid.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Recognized semantic node; a failed production may raise NoMatch.
def mathematical_array(ctx):
    parts=matrix_parts(ctx)
    if parts is None:
        raise NoMatch()
    left,right,cells=parts
    # The physical grid owns the cell partition. This production owns
    # the semantic shape and the optional delimiters, not their geometry.
    opening=brackets.emit_delimiter(ctx,left) if left else None
    grid=mtable(ctx,cells)
    closing=brackets.emit_delimiter(ctx,right) if right else None
    return node('mrow',[opening,grid,closing])



## @brief Emit the physical grid as MathML rows, preserving actual rules and spanning positions.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return Semantic mtable node with MathML row and column rule attributes.
def mtable(ctx,rows):
    from table_profiles import array_grid_rules
    plans=array_grid_rules(ctx,rows)
    rules=list({g['id']:g for g,_ in plans}.values())
    ctx.consume(rules)
    attrs={}
    for orientation,n in [('row',len(rows)),('column',len(rows[0]))]:
        after={r['after'] for _,r in plans if r['orientation']==orientation}
        if after:
            attrs[orientation+'lines']=' '.join('solid' if i in after else 'none' for i in range(1,n))
    # A full-height side annotation is expressed with an ordinary nested
    # table instead of depending on renderer support for rowspan.
    # The outer row vertically centres the annotation on the complete grid.
    spans_list=list(getattr(rows,'spans',()))
    side_count=len(spans_list)
    if (spans_list and not plans and side_count<len(rows[0])
            and all(s['row']==0 and s['rowspan']==len(rows) and s['colspan']==1 for s in spans_list)):
        cols=sorted(s['column'] for s in spans_list)
        left=cols==list(range(side_count))
        right=cols==list(range(len(rows[0])-side_count,len(rows[0])))
        if left or right:
            annotations=[]
            for col in cols:
                cell=rows[0][col]
                # A vertical arrow is explicitly stretched relative to the
                # local font rather than accidentally rendered as a script.
                if len(cell)==1 and glyph_value(cell[0]) in ('↓','↑','↕','⇓','⇑','⇕'):
                    arrow=math_leaf(ctx,cell)
                    arrow.setdefault('attributes',{}).update(stretchy='true',minsize=f'{len(rows)}em')
                    annotations.append(arrow)
                else:
                    annotations.append(maths_subtree(ctx,cell))
            data=[r[side_count:] if left else r[:-side_count] for r in rows]
            inner=node('mtable',[mtr(ctx,r) for r in data])
            # Stretchy operators and the grid share a math row, so the
            # operator's natural stretch target is the complete data table.
            group=node('mrow',annotations+[inner] if left else [inner]+annotations)
            return node('mtable',[node('mtr',[node('mtd',[group])])])
    # Physical grid coordinates are stable; covered slots emit no duplicate cell.
    # Index each anchor using physical zero-based cell coordinates;
    # MathML itself encodes positions implicitly through the row order.
    spans = {(s['row'], s['column']): s for s in getattr(rows, 'spans', ())}
    # Mark every covered slot without including the top-left anchor.
    # Emitting an empty mtd for a covered slot would shift later columns.
    covered = {(i, j) for (r, c), s in spans.items()
               for i in range(r, r+s['rowspan']) for j in range(c, c+s['colspan'])
               if (i, j) != (r, c)}
    return node('mtable',[mtr(ctx, r, i, spans, covered) for i,r in enumerate(rows)],
                items=rules,**({'attributes':attrs} if attrs else {}))



## @brief Emit one MathML row, excluding any slot covered by a spanning cell.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param cells Physical glyph groups for each cell in the current row.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @param spans Explicit physical grid span descriptors.
# @param covered Grid positions covered by a different spanning cell.
# @return Semantic mtr node containing uncovered cells in column order.
def mtr(ctx,cells,row=0,spans=None,covered=()):
    return node('mtr',[mtd(ctx,cell,(spans or {}).get((row,j)))
                       for j,cell in enumerate(cells) if (row,j) not in covered])



## @brief Emit one logical maths cell and its explicit span attributes, recursively parsing the owned
#   glyphs.
# @details Use the same recursive Presentation MathML productions for operands, never reparse unrelated
#   siblings.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param cell One cell's content or its local plan.
# @param span Span descriptor identifying the owned anchor and extent.
# @return Semantic mtd node, with positive span attributes when applicable.
def mtd(ctx,cell=None,span=None):
    if cell is None:
        cell=ctx.available('glyphs')
    # The physical grid uses the same names as semantic table metadata,
    # while Presentation MathML uses columnspan rather than colspan.
    attrs = {('columnspan' if key == 'colspan' else key):str(span[key]) for key in ('rowspan','colspan')
             if span and span[key] > 1}
    return node('mtd',[maths_subtree(ctx,cell)] if cell else [],
                **({'attributes':attrs} if attrs else {}))

