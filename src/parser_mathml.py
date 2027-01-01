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
    glyphs=ctx.available('glyphs')
    # Physical duplicate advances are non-emitting only when their visible
    # counterpart belongs to this grammatical scope.
    ids={g['id'] for g in glyphs}
    advances=[g for g in glyphs if ids.intersection(g.get('redundant_advance_of',()))]
    ctx.consume(advances)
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
    if not children and not advances:
        raise NoMatch()
    return children[0] if len(children)==1 and not advances else node('mrow',children,items=advances)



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



def mathematical_array(ctx):
    parts=matrix_parts(ctx)
    if parts is None:
        raise NoMatch()
    left,right,cells=parts
    opening=brackets.emit_delimiter(ctx,left) if left else None
    grid=mtable(ctx,cells)
    closing=brackets.emit_delimiter(ctx,right) if right else None
    return node('mrow',[opening,grid,closing])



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
    return node('mtable',[mtr(ctx,r) for r in rows],items=rules,**({'attributes':attrs} if attrs else {}))



def mtr(ctx,cells):
    return node('mtr',[mtd(ctx,cell) for cell in cells])



def mtd(ctx,cell=None):
    if cell is None:
        cell=ctx.available('glyphs')
    return node('mtd',[maths_subtree(ctx,cell)] if cell else [])

