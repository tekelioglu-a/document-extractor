"""Non-owning table geometry. No grammatical nodes or consumption here."""
from collections import defaultdict
import builtins
import re
import unicodedata
from statistics import median
import geometry as geo


## @brief Return the centre of the object's effective ink bounds along an axis.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param g Physical glyph or object to inspect.
# @param axis Coordinate index: zero for horizontal, one for vertical.
# @return Centre coordinate along the requested axis.
def center(g, axis):
    b=g.get('ink_bbox') or g['bbox']
    return (b[axis]+b[axis+2])/2


## @brief Check whether a physical object's centre belongs to the candidate bounding box.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param g Physical glyph or object to inspect.
# @param b Second input object, bounding box or scalar for the comparison.
# @return Boolean result of the stated condition.
def inside(g,b):
    return b[0]<=center(g,0)<=b[2] and b[1]<=center(g,1)<=b[3]


## @brief Group table glyphs into provisional baseline rows using table tolerances.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @return Provisional physical baseline rows for table analysis.
def rows_of(ctx,gs):
    # Tables tolerate small baseline variation; don't alter maths/prose tests.
    return geo.baseline_rows(gs,ctx.params['table']['baseline_cluster_em'])


## @brief Column gaps are independent of recognised Unicode and blank runs.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @return Physical cell-run candidates in the current row.
def physical_runs(ctx,row):
    """Column gaps are independent of recognised Unicode and blank runs."""
    limit=ctx.params['geometry']['run_gap_em']*geo.size(row)
    runs=[]; right=None
    for g in sorted(row,key=lambda g:g['bbox'][0]):
        x,_,X,_=g['bbox']
        if right is None or x-right>limit:
            runs.append([]); right=X
        runs[-1].append(g)
        right=max(right,X)
    return runs


## @brief Measure intersection length along the selected coordinate axis.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param a First input object, bounding box or scalar for the comparison.
# @param b Second input object, bounding box or scalar for the comparison.
# @return Geometric overlap of the two candidate rectangles.
def overlap(a,b):
    return geo.overlap(a,b,0)*geo.overlap(a,b,1)


## @brief A thin filled strip or monochrome mask, not the outline of its fill.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param g Physical glyph or object to inspect.
# @param scale Local font-size or geometric normalization scale.
# @param cfg Applicable geometry or table configuration.
# @return Tuple of the computed values in the order established by the implementation.
def stroke(g,scale,cfg):
    """A thin filled strip or monochrome mask, not the outline of its fill."""
    from physical_profiles import rule_candidate
    x,y,X,Y=g['bbox']; w,h=X-x,Y-y
    if not rule_candidate(g) or min(w,h)>cfg['stroke_width_em']*scale:
        return None
    if g['kind']=='paths' and not (len(g.get('items',[]))==1 and g['items'][0][0] in ('re','l')):
        return None
    if max(w,h)<min(w,h)*3 or max(w,h)<scale:
        return None
    return ((0,(x+X)/2,y,Y) if w<h else (1,(y+Y)/2,x,X)),min(w,h)


## @brief Recover closed cells from physical stroke centrelines, with exact coverage.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @param graphics Available drawing paths and image objects.
# @return Tuple of the computed values in the order established by the implementation.
def strip_grid(ctx,gs,graphics):
    """Recover closed cells from physical stroke centrelines, with exact coverage."""
    scale=geo.size(gs); cfg=ctx.params['table']
    strokes=[(g,s) for g in graphics if (s:=stroke(g,scale,cfg))]
    if len(strokes)<4:
        return None
    seg=[s[0] for _,s in strokes]
    tol=max(scale*cfg['relative_alignment_tolerance'],max(s[1] for _,s in strokes)*cfg['stroke_join_factor'])
    cells=geo.ruled_cells(seg,tol)
    if len(cells)<4 or any(min(b[2]-b[0],b[3]-b[1])<scale*cfg['minimum_cell_em'] for b in cells):
        return None
    if any(overlap(a,b)>1e-7 for i,a in enumerate(cells) for b in cells[i+1:]):
        return None
    assigned=[[] for b in cells]
    for g in gs:
        hits=[i for i,b in enumerate(cells) if inside(g,b)]
        if len(hits)!=1:
            return None
        assigned[hits[0]].append(g)
    if sum(bool(a) for a in assigned)<4:
        return None
    b=geo.bounds([dict(bbox=q) for q in cells])
    # Junction squares are source rule ink too, not separate cells.
    rules=[g for g in graphics if geo.contains(b,g['bbox'],tol) and
           (stroke(g,scale,cfg) or (g['kind']=='paths' and len(g.get('items',[]))==1
            and g['items'][0][0]=='re' and max(g['bbox'][2]-g['bbox'][0],g['bbox'][3]-g['bbox'][1])<=scale*cfg['stroke_width_em']))]
    if any(overlap(b,g['bbox']) and g not in rules for g in graphics):
        return None
    groups=defaultdict(list)
    for gs,box in zip(assigned,cells):
        groups[box[1]].append((gs,box))
    plans=[sorted(v,key=lambda c:c[1][0]) for _,v in sorted(groups.items())]
    # Distinct sections can shift a boundary slightly. Merge logical positions
    # only if the two tracks never coexist at the same vertical coordinate.
    xs=sorted({x for b in cells for x in (b[0],b[2])})
    gaps=[b-a for a,b in zip(xs,xs[1:])]; pitch=median(gaps)
    tracks=[]
    for x in xs:
        intervals=[(b[1],b[3]) for b in cells if x in (b[0],b[2])]
        if tracks and x-tracks[-1][0][-1]<=pitch*cfg['logical_track_fraction'] and not any(
                max(a,c)<min(b,d) for a,b in intervals for c,d in tracks[-1][1]):
            tracks[-1][0].append(x);tracks[-1][1].extend(intervals)
        else:
            tracks.append(([x],intervals))
    columns={x:i for i,(xx,_) in enumerate(tracks) for x in xx}
    ys=sorted({y for b in cells for y in (b[1],b[3])})
    positions=[[dict(row=ys.index(b[1])+1,column=columns[b[0]]+1,
                     rowspan=ys.index(b[3])-ys.index(b[1]),colspan=columns[b[2]]-columns[b[0]]) for _,b in r] for r in plans]
    if any(q['colspan']<1 for r in positions for q in r):
        return None
    return plans,positions,rules,'stroke_grid'


## @brief Open two-column comparison panels supported by actual vertical rules.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @param graphics Available drawing paths and image objects.
# @return Tuple of the computed values in the order established by the implementation.
def split_mask_table(ctx,gs,graphics):
    """Open two-column comparison panels supported by actual vertical rules."""
    cfg=ctx.params['table']; scale=geo.size(gs)
    strokes=[(g,s[0]) for g in graphics if (s:=stroke(g,scale,cfg))]
    vertical=[(g,a) for g,a in strokes if a[0]==0 and g['kind']=='images']
    if len(vertical)<3 or any(g not in [v[0] for v in strokes] for g in graphics):
        return None
    # Multiple disjoint vertical segments delimit logical comparison rows.
    # A long continuous divider represents multiline cells.
    bands=sorted((a[2],a[3],a[1]) for _,a in vertical)
    if any(a[1]>b[0]+scale*cfg['stroke_width_em'] for a,b in zip(bands,bands[1:])):
        return None
    # Require support for both columns in several rule-delimited bands.
    assigned=[[[],[]] for _ in bands]
    for g in gs:
        y=center(g,1)
        index=min(range(len(bands)),key=lambda i:max(bands[i][0]-y,y-bands[i][1],0))
        a,b,x=bands[index]
        if max(a-y,y-b,0)>scale:
            return None
        assigned[index][int(center(g,0)>x)].append(g)
    if sum(all(r) for r in assigned)<3 or any(not any(r) for r in assigned):
        return None
    box=geo.bounds(gs+graphics); plans=[]; positions=[]
    for i,((a,b,x),r) in enumerate(zip(bands,assigned)):
        plans.append([(r[0],[box[0],a,x,b]),(r[1],[x,a,box[2],b])])
        positions.append([dict(row=i+1,column=j+1,rowspan=1,colspan=1) for j in range(2)])
    return plans,positions,graphics,'mask_comparison'


## @brief Find recurring alternating compact-key / wider-definition anchors.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param strong Whether independent positive table evidence supports weaker alignment.
# @return Candidate glossary or aligned definition-table evidence.
def glossary(ctx,rows,strong=False):
    """Find recurring alternating compact-key / wider-definition anchors.

    The candidate uses several supporting rows, not a single exact run pair.
    A definition may wrap or contain several separate text runs.
    """
    from physical_profiles import row_baseline, horizontal
    cfg=ctx.params['table']; result=[]
    runs=[physical_runs(ctx,r) for r in rows]
    boxes=[[geo.bounds(q) for q in rr] for rr in runs]
    ## @brief Generate the alignment signature of a candidate table cell rectangle.
    # @details The physical grid is evidence only; preserve original cell glyph IDs for later
    #   transactional recognition.
    # @param bb Bounding box used to derive its alignment signature.
    # @return Alignment signature for the current sequence of cell positions.
    def key_pattern(bb):
        if len(bb)!=4:
            return False
        widths=[a[2]-a[0] for a in bb]
        return all(widths[i]<cfg['key_definition_ratio']*widths[i+1] for i in (0,2))
    i=0
    while i<len(rows):
        if not key_pattern(boxes[i]):
            i+=1;continue
        scale=geo.size(rows[i]); initial=boxes[i]; anchors=[b[0] for b in initial]
        # Tolerance is local to this network, and small relative to the gap
        # between adjacent anchors, not the generic font/size comparison.
        tol=min(scale*cfg['anchor_jitter_em'],min(b-a for a,b in zip(anchors,anchors[1:]))*.12)
        end=i+1; supports=[i]
        while end<len(rows):
            if row_baseline(rows[end])-row_baseline(rows[end-1])>scale*cfg['candidate_gap_em']:
                break
            bb=boxes[end]
            if key_pattern(bb) and all(abs(b[0]-a)<=tol for a,b in zip(anchors,bb)):
                supports.append(end)
            # Stop when ordinary prose traverses the main inter-pair gutter.
            mid=(max(boxes[k][1][2] for k in supports)+min(boxes[k][2][0] for k in supports))/2
            if any(b[0]<mid<b[2] for b in bb) or any(b[0]<anchors[0]-tol for b in bb):
                break
            end+=1
        if len(supports)<(2 if strong else cfg['minimum_anchor_rows']):
            i+=1;continue
        anchors=[median(boxes[k][j][0] for k in supports) for j in range(4)]
        splits=[(max(boxes[k][j][2] for k in supports)+min(boxes[k][j+1][0] for k in supports))/2 for j in range(3)]
        if any(max(boxes[k][j][2] for k in supports)>=min(boxes[k][j+1][0] for k in supports) for j in range(3)):
            i+=1;continue
        selected=[]; logical=[]; active=None
        for k in range(i,end):
            r=rows[k]; bb=boxes[k]
            # A continuation must respect every corridor, not just the
            # central gutter. Individual scripts can have a displaced origin.
            if any(b[0]<x<b[2] for b in bb for x in splits):
                break
            slots=[[] for _ in range(4)]
            for g in r:
                slots[sum(center(g,0)>=x for x in splits)].append(g)
            opens=k in supports or (active is not None and row_baseline(r)-row_baseline(rows[k-1])>scale and
                    ((slots[0] and slots[1]) or (slots[2] and slots[3])))
            if active is None or opens:
                active=[[] for _ in range(4)];logical.append(active)
            for a,b in zip(active,slots):
                a.extend(b)
            selected.extend(r)
        if len(logical)<(2 if strong else cfg['minimum_anchor_rows']) or not selected or not all(horizontal(g) for g in selected):
            i+=1;continue
        box=geo.bounds(selected); edges=[box[0],*splits,box[2]]
        plans=[];pos=[]
        for k,row in enumerate(logical):
            y,Y=geo.bounds([g for c in row for g in c])[1::2]
            plans.append([(c,[edges[j],y,edges[j+1],Y]) for j,c in enumerate(row)])
            pos.append([dict(row=k+1,column=j+1,rowspan=1,colspan=1) for j in range(4)])
        result.append((plans,pos,[],'anchor_network'))
        i+=sum(1 for r in rows[i:end] if r[0] in selected)
    return result


## @brief Multi-row anchor consensus for V4-bounded unruled data tables.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @return Tuple of the computed values in the order established by the implementation.
def hinted_network(ctx,gs):
    """Multi-row anchor consensus for V4-bounded unruled data tables.

    The best supported seed supplies logical columns, not an exact row
    template. Missing slots and split runs are allowed after fitting.
    """
    from physical_profiles import row_baseline
    cfg=ctx.params['table']; rows=rows_of(ctx,gs); scale=geo.size(gs)
    runs=[physical_runs(ctx,r) for r in rows]
    boxes=[[geo.bounds(q) for q in rr] for rr in runs]
    if len(rows)<cfg['minimum_anchor_rows']:
        return None
    ## @brief Return the candidate left, centre and right alignment coordinates.
    # @details The physical grid is evidence only; preserve original cell glyph IDs for later
    #   transactional recognition.
    # @param b Second input object, bounding box or scalar for the comparison.
    # @return Tuple of the computed values in the order established by the implementation.
    def anchors(b):
        return b[0],b[2],(b[0]+b[2])/2
    best=None
    for seed in boxes:
        if len(seed)<2:
            continue
        tol=min(scale*cfg['anchor_jitter_em'],min(b[0]-a[0] for a,b in zip(seed,seed[1:]))*.12)
        assigned=[[] for _ in seed]; supporting=0
        for row in boxes:
            matches=[]
            for b in row:
                hits=[i for i,a in enumerate(seed) if any(abs(x-y)<=tol for x,y in zip(anchors(a),anchors(b)))]
                if len(hits)==1:
                    matches.append((hits[0],b))
            if len({i for i,_ in matches})>=2:
                supporting+=1
                for j in {i for i,_ in matches}:
                    assigned[j].append(geo.bounds([dict(bbox=b) for i,b in matches if i==j]))
        if supporting<cfg['minimum_anchor_rows'] or min(map(len,assigned))<2:
            continue
        envelopes=[geo.bounds([dict(bbox=b) for b in group]) for group in assigned]
        if any(a[2]>=b[0] for a,b in zip(envelopes,envelopes[1:])):
            continue
        score=(sum(map(len,assigned)),supporting,len(seed))
        if best is None or score>best[0]:
            best=score,envelopes
    if best is None:
        return None
    _,bounds=best
    splits=[(a[2]+b[0])/2 for a,b in zip(bounds,bounds[1:])]
    box=geo.bounds(gs); edges=[box[0],*splits,box[2]]
    plans=[]; positions=[]
    for i,(row,rr) in enumerate(zip(rows,runs)):
        slots={}; occupied=set()
        for run in rr:
            b=geo.bounds(run); a=sum(b[0]>=x for x in splits); z=sum(b[2]>x for x in splits)
            if (a,z) in slots:
                slots[a,z].extend(run)
            elif occupied.intersection(range(a,z+1)):
                return None
            else:
                slots[a,z]=run[:]; occupied.update(range(a,z+1))
        # Subscript-sized or tightly spaced continuation bands can be merged
        # only if exactly the same slots remain unambiguous.
        gap=row_baseline(row)-row_baseline(rows[i-1]) if i else 0
        if plans and gap<scale*cfg['baseline_cluster_em'] and all((a,z) in plans[-1] for a,z in slots):
            for k,v in slots.items():
                plans[-1][k].extend(v)
        else:
            plans.append(slots)
    if sum(len(r)>1 for r in plans)<cfg['minimum_anchor_rows']:
        return None
    cells=[]
    for i,row in enumerate(plans):
        y,Y=geo.bounds([g for c in row.values() for g in c])[1::2]
        occupied={k for a,z in row for k in range(a,z+1)}
        row.update({(j,j):[] for j in range(len(edges)-1) if j not in occupied})
        cells.append([(g,[edges[a],y,edges[z+1],Y]) for (a,z),g in sorted(row.items())])
        positions.append([dict(row=i+1,column=a+1,rowspan=1,colspan=z-a+1) for a,z in sorted(row)])
    return cells,positions,[],'hinted_anchor_network'



## @brief Create a non-owning physical table profile from a validated grid plan.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param plan Candidate recognition plan; it is not ownership until committed.
# @param evidence Physical or recognition observations used to justify the candidate.
# @return Physical table profile from the grid, including evidence and original IDs.
def profile(ctx,plan,evidence):
    plans,positions,rules,method=plan
    glyphs=[g for row in plans for gs,_ in row for g in gs]
    if not glyphs or len({g['id'] for g in glyphs})!=len(glyphs):
        return None
    # A physical candidate must be a disjoint logical grid.
    occupied=set()
    for row in positions:
        for q in row:
            slots={(r,c) for r in range(q['row'],q['row']+q['rowspan']) for c in range(q['column'],q['column']+q['colspan'])}
            if not slots or occupied&slots:
                return None
            occupied.update(slots)
    bounds=geo.bounds(glyphs+rules)
    captions=[q for q in ctx.page.get('layout_proposals',[]) if q['label'] in ('table_title','figure_title') and
              geo.gap(bounds,q['bbox'],1)<=5*geo.size(glyphs) and geo.overlap(bounds,q['bbox'],0)>0]
    columns=defaultdict(list)
    for row,pos in zip(plans,positions):
        for (_,b),p in zip(row,pos):
            columns[p['column']].append(b[0])
    axes=[(g['id'],s[0][0]) for g in rules if (s:=stroke(g,geo.size(glyphs),ctx.params['table']))]
    return dict(id='table:'+glyphs[0]['id'],bbox=bounds,method=method,evidence=evidence,
                column_anchors=[dict(column=k,x=median(v)) for k,v in sorted(columns.items())],
                horizontal_rule_ids=[k for k,a in axes if a==1],vertical_rule_ids=[k for k,a in axes if a==0],
                glyph_ids=[g['id'] for g in glyphs],rule_ids=[g['id'] for g in rules],
                rows=[[dict(bbox=b,glyph_ids=[g['id'] for g in gs],**p) for (gs,b),p in zip(row,pos)] for row,pos in zip(plans,positions)],
                caption_candidates=captions,diagnostics=[])


## @brief Compute candidate regions before line/paragraph profiling.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @return Physical table profiles for the current page scope.
def table_profiles(ctx):
    """Compute candidate regions before line/paragraph profiling."""
    from physical_profiles import horizontal, block_rows
    gs=[g for g in ctx.available('glyphs') if horizontal(g)]
    if not gs:
        return []
    graphics=ctx.available('images')+ctx.available('paths')
    result=[]; cfg=ctx.params['table']
    proposals=ctx.page.get('layout_proposals',[])
    for q in proposals:
        if q['label'] not in ('table','image','chart'):
            continue
        b=q['bbox']; glyphs=[g for g in gs if inside(g,b)]
        if len(glyphs)<cfg['minimum_glyphs']:
            continue
        scale=geo.size(glyphs)
        obstacles=[g for g in graphics if geo.contains(b,g['bbox'],scale)]
        if q['label']!='table':
            # A competing image needs strong *native* rule evidence; don't
            # reinterpret ordinary images and charts on text alignment alone.
            plan=split_mask_table(ctx,glyphs,obstacles)
        else:
            plan=strip_grid(ctx,glyphs,obstacles)
            if plan is None and not any(overlap(b,g['bbox']) for g in obstacles):
                candidates=glossary(ctx,rows_of(ctx,glyphs),True)
                plan=next((p for p in candidates if len({g['id'] for r in p[0] for a,_ in r for g in a})==len(glyphs)),None)
            if plan is None:
                # Reuse the established framed-table network in physical
                # extraction. The ordinary parser remains a fallback for old
                # physical files and candidates that cannot be fully certified.
                with ctx.scope(glyphs+obstacles):
                    rows=block_rows(ctx,glyphs)
                    cells,rules,band=table_rules(ctx,rows)
                    if not cells and rules and band:
                        cells,band=table_text_plan(ctx,band,None,True)
                        if cells and {g['id'] for r in band for g in r}=={g['id'] for g in glyphs} and not any(overlap(geo.bounds(glyphs),g['bbox']) for g in obstacles if g not in rules):
                            plan=cells,list(table_positions(cells,False)),rules,'framed_network'
            if plan is None and q['score']>=cfg['minimum_anchor_hint_score'] and not any(
                    overlap(b,g['bbox']) for g in obstacles) and not any(
                    x['label']=='display_formula' and overlap(b,x['bbox'])>=.5*(b[2]-b[0])*(b[3]-b[1]) for x in proposals):
                plan=hinted_network(ctx,glyphs)
        if plan and (record:=profile(ctx,plan,[q])):
            result.append(record)
        elif q['label']=='table':
            # Retain the raw model proposal; not a certified cell plan.
            result.append(dict(id='table-hint:'+str(len(result)),bbox=b,method='unresolved',evidence=[q],glyph_ids=[],rule_ids=[],rows=[],caption_candidates=[],diagnostics=['No certified physical cell plan; legacy grammar may still recognise it']))
    # Search for unruled notation/definition networks without requiring V4.
    claimed={k for p in result for k in p['glyph_ids']}
    raw=rows_of(ctx,[g for g in gs if g['id'] not in claimed])
    for plan in glossary(ctx,raw):
        if record:=profile(ctx,plan,[]):
            if not any(overlap(record['bbox'],g['bbox']) for g in graphics) and not any(overlap(record['bbox'],q['bbox'])>=.5*(record['bbox'][2]-record['bbox'][0])*(record['bbox'][3]-record['bbox'][1]) for q in proposals if q['label'] in ('image','chart','display_formula')):
                result.append(record)
    return result


## @brief Test the cell edges, centres or decimal anchors for agreement at the local scale.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param a First input object, bounding box or scalar for the comparison.
# @param b Second input object, bounding box or scalar for the comparison.
# @return Boolean result of the stated condition.
def aligned(ctx,a,b):
    from physical_profiles import glyph_value
    A,B=geo.bounds(a),geo.bounds(b)
    tol=ctx.params['table']['relative_alignment_tolerance']*max(geo.size(a),geo.size(b))
    anchors=lambda B:(B[0],B[2],(B[0]+B[2])/2)
    da=next((g['bbox'][0] for g in a if glyph_value(g)=='.'),None)
    db=next((g['bbox'][0] for g in b if glyph_value(g)=='.'),None)
    return any(abs(x-y)<=tol for x,y in zip(anchors(A),anchors(B))) or (da is not None and db is not None and abs(da-db)<=tol)



## @brief V4 plus TeX image-mask rules: recover native closed table cells.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return Tuple of the computed values in the order established by the implementation.
def masked_table_grid(ctx,rows):
    """V4 plus TeX image-mask rules: recover native closed table cells."""
    from physical_profiles import layout_boxes, rule_candidate, box_contains_center, list_flat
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



## @brief Return leading graphical grid evidence, preserving the source IDs.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return Tuple of the computed values in the order established by the implementation.
def table_rules(ctx,rows):
    """Return leading graphical grid evidence, preserving the source IDs."""
    from physical_profiles import list_flat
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



## @brief Propose a row/cell partition from repeated text alignment rather than detector label alone.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param normal Estimated normal line spacing of the surrounding text.
# @param strong Whether independent positive table evidence supports weaker alignment.
# @return Tuple of the computed values in the order established by the implementation.
def table_text_plan(ctx,rows,normal,strong):
    from physical_profiles import normal_spacing, row_runs, row_baseline, caption_start, plain, glyph_value, row_font, list_flat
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



## @brief Convert already recognised cell edges to one-based grid positions.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param plans Ordered candidate plans to examine or emit.
# @param ruled Whether physical rules rather than text gaps define the grid.
# @return Yields the matching records in traversal order; does not return a materialized collection.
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



class ArrayGrid(list):
    """Rectangular physical cells plus explicitly recognised spanning cells.

    Covered slots remain empty in the physical grid for coordinate addressing.
    They must not be emitted as additional MathML cells.
    """

    ## @brief Initialize a rectangular grid and its explicit spanning-anchor descriptors.
    # @details The physical grid is evidence only; preserve original cell glyph IDs for later
    #   transactional recognition.
    # @param self Current instance and its local state.
    # @param rows Ordered physical rows, preserving the caller's grouping and order.
    # @param spans Explicit physical grid span descriptors.
    # @return None; effects are applied to the explicitly provided state or destination.
    def __init__(self, rows, spans=()):
        super().__init__(rows)
        self.spans = list(spans)


## @brief Find complete compact equation baselines in physical reading order.
# @details A relation must have visible operands on both sides. The physical
#   rows, not a detector's bounding rectangle, delimit independent equations.
#   Ellipsis rows are permitted but cannot establish equation evidence alone.
#   Return actual relation glyphs so native discovery can additionally test alignment.
# @param ctx Current physical or parser context.
# @param rows Physical rows with already attached local scripts.
# @param complete Require visible operands to either side of the relation.
#   False preserves the original native aligned-equation evidence rule.
# @return Relation anchors in row order, or an empty list on ambiguous evidence.
def equation_row_anchors(ctx,rows,complete=True):
    from physical_profiles import glyph_value
    relations=set('=≠≤≥<>≈≡→←↔⇒⇐⇔')
    anchors=[]
    for row in rows:
        visible=[g for g in row if not glyph_value(g).isspace()]
        if complete:
            visible.sort(key=lambda g:g['bbox'][0])
        value=''.join(glyph_value(g) for g in visible)
        if value in ('…','⋯','⋮','...'):
            continue
        # Require an internal relation, not merely a relation at a row edge.
        # The conservative lexical limit discourages turning aligned prose
        # into mathematical arrays, while allowing short enumerated equations.
        operators=[g for g in (visible[1:-1] if complete else visible)
                   if glyph_value(g) in relations]
        if (len(visible)<3 or not operators or len(value)>32
                or any(len(w)>3 for w in re.findall(r'[^\W\d_]+',value))):
            return []
        anchors.append(operators[0])
    return anchors if len(anchors)>=2 else []


## @brief Accept compact repeated relations with a common alignment anchor.
# @details Native discovery without a detector requires stronger geometric
#   evidence than a scoped display-formula proposal.
# @param ctx Current physical or parser context.
# @param rows Ordered physical rows.
# @return True when two or more compact relation rows have aligned anchors.
def aligned_equation_rows(ctx, rows):
    anchors=equation_row_anchors(ctx,rows,complete=False)
    return bool(anchors) and all(aligned(ctx,[anchors[0]],[g]) for g in anchors[1:])


## @brief Identify short aligned equation rows within a single physical column.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return Yields physical glyph groups for consecutive compact equation rows.
def native_equation_windows(ctx, rows):
    """Identify short aligned equation rows within a single physical column.

    A local detector rectangle is useful but is not mandatory when consecutive
    physical baselines contain compact expressions with aligned relations.
    """
    from physical_profiles import glyph_value
    # Each window belongs to one physical column. Consecutive rows
    # are considered only while their relation alignment remains stable.
    start = 0
    while start < len(rows)-1:
        first = rows[start]
        end = start+1
        while end < len(rows):
            previous, following = rows[end-1], rows[end]
            # A much larger separation ends the local candidate;
            # never jump over body text to another formula.
            if geo.baseline(following[0])-geo.baseline(previous[0]) > 2*max(geo.size(previous), geo.size(following)):
                break
            if not aligned_equation_rows(ctx, [first, following]):
                break
            end += 1
        if end > start+1:
            # Emit once and continue at the next unused row, avoiding
            # overlapping native windows.
            yield [g for r in rows[start:end] for g in r]
            start = end
        else:
            start += 1


## @brief Use repeated neighbour rows to identify a side annotation, not a row.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return ArrayGrid with original glyphs and explicit spanning-anchor descriptors.
def spanning_annotations(rows):
    """Use repeated neighbour rows to identify a side annotation, not a row.

    A vertical arrow, optionally accompanied by a short side label, must
    occupy only columns outside the identical neighbour row patterns.
    This prevents ordinary sparse matrix entries becoming spans.
    """
    from physical_profiles import glyph_value
    spans = []
    # Copy the cell lists because a rejected candidate cannot mutate its caller.
    rows = [list(r) for r in rows]
    i = 1
    while i < len(rows) - 1:
        before, current, after = rows[i-1:i+2]
        occupied = [j for j, c in enumerate(current) if c]
        columns = [j for j, c in enumerate(before) if c]
        # Matching rows must have at least two genuine data columns. Every
        # annotation must be placed on one side of those columns, not inside.
        if (occupied and len(columns) >= 2
                and columns == [j for j, c in enumerate(after) if c]
                and (max(occupied)<min(columns) or min(occupied)>max(columns))):
            values = {j:''.join(glyph_value(g) for g in current[j]).strip() for j in occupied}
            arrows = [j for j,v in values.items() if v in ('↓', '↑', '↕', '⇓', '⇑', '⇕')]
            scale = geo.size([g for c in before+after for g in c])
            # A small, centrally placed arrow is the positive evidence. A
            # label may accompany it, but long prose or an unrelated entry
            # is not allowed to become part of the spanning annotation.
            if (len(arrows)==1 and geo.size(current[arrows[0]]) < .85*scale
                    and all(j in arrows or re.fullmatch(r'[A-Za-z]{1,3}:',v)
                            for j,v in values.items())):
                for j in occupied:
                    before[j] = current[j]
                    spans.append(dict(row=i-1, column=j, rowspan=2, colspan=1))
                # Delete only the synthetic annotation row. The original
                # physical glyphs are now owned by the spanning anchor cells.
                del rows[i]
                i += 1
                continue
        i += 1
    return ArrayGrid(rows, spans)


## @brief One physical cell partition, shared by all array/table classifications.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @param fenced Whether positive enclosing delimiter evidence is present.
# @param allow_sparse Whether missing cells may be inferred from repeated alignment.
# @param grouped_equations Whether one-sided grouping permits unequal equation lengths.
# @return ArrayGrid of physical glyph lists, or None if no consistent grid exists.
def array_cells(ctx, gs, fenced=False, allow_sparse=False, grouped_equations=False):
    """One physical cell partition, shared by all array/table classifications."""
    from physical_profiles import glyph_value, maths_rules, fraction_operands
    from statistics import median
    if not gs:
        return None
    scale=geo.size(gs)
    # Nested fences and fractions are indivisible cell evidence. Collapse
    # their geometry for the alignment test, then restore every original ID.
    original=list(gs); compact=list(gs); grouped={}
    inner=[]
    if fenced:
        for left,right,cells in array_candidates(ctx,compact):
            if not left or not right:
                continue
            members=left[1]+right[1]+[g for r in cells for c in r for g in c]
            if len(members)<len(original):
                inner.append(members)
        for bar in maths_rules(ctx):
            if not geo.contains(geo.bounds(original),bar['bbox'],scale*.2):
                continue
            a,b=fraction_operands(ctx,bar,original,scale)
            if a and b and len(a+b)<len(original):
                inner.append(a+b)
    for members in inner:
        ids={g['id'] for g in members}
        if not ids<={g['id'] for g in compact}:
            continue
        box=geo.bounds(members)
        others=[g for g in compact if g['id'] not in ids]
        y=(box[1]+box[3])/2+scale*.3
        nearby=[geo.baseline(g) for g in others if abs(geo.baseline(g)-y)<=scale*.65]
        if nearby:
            y=min(nearby,key=lambda q:abs(q-y))
        proxy=dict(members[0],bbox=box,origin=[box[0],y],size=scale,unicode='◇')
        grouped[proxy['id']]=members
        compact=others+[proxy]
    gs=compact
    ## @brief Replace temporary layout proxies with their original physical members after the grid test.
    # @details The physical grid is evidence only; preserve original cell glyph IDs for later
    #   transactional recognition.
    # @param rows Ordered physical rows, preserving the caller's grouping and order.
    # @return ArrayGrid of original physical cell glyphs, retaining explicit spans.
    def restore(rows):
        return ArrayGrid([[[g for q in c for g in grouped.get(q['id'],[q])] for c in r] for r in rows], getattr(rows, 'spans', ()))
    # Preserve a smaller displaced script as part of its nearest main row.
    rows=geo.baseline_rows(gs,max(.28,ctx.params['geometry']['baseline_tolerance']))
    if len(rows)<2:
        return None
    main=[r for r in rows if geo.size(r)>=.8*scale]
    if len(main)<2:
        return None
    for r in rows:
        if r in main:
            continue
        b=geo.bounds(r)
        neighbours=[(abs(geo.baseline(r[0])-geo.baseline(q[0])),q) for q in main
                    if geo.gap(b,geo.bounds(q),0)<=scale*.35 and
                    abs(geo.baseline(r[0])-geo.baseline(q[0]))<=scale*.65]
        if neighbours:
            min(neighbours,key=lambda t:t[0])[1].extend(r)
        else:
            main.append(r)
    main.sort(key=lambda r:median(geo.baseline(g) for g in r))
    runs=[geo.split_runs(sorted(r,key=lambda g:g['bbox'][0]),min(.65,ctx.params['geometry']['run_gap_em'])) for r in main]
    # Whitespace belongs to its physical cell; isolated trailing blanks are
    # not evidence of new columns. Merge with the nearest adjacent run.
    for row in runs:
        for i in range(len(row)-1,-1,-1):
            if len(row)>1 and all(glyph_value(g).isspace() for g in row[i]):
                part=row.pop(i)
                row[max(0,i-1)].extend(part)
    if not all(r for r in runs):
        return None
    if all(len(r)==len(runs[0]) and all(aligned(ctx,a,b) for a,b in zip(runs[0],r)) for r in runs[1:]):
        if fenced or len(runs[0])>=2:
            return restore(runs)
    # Close equations may have no inter-cell gaps at all. Each entire
    # baseline is still a legitimate cell in a one-column MathML array.
    if not fenced and (aligned_equation_rows(ctx,main) or equation_row_anchors(ctx,main)):
        return restore([[r] for r in main])
    # One-sided grouping of complete equations/cases: unequal row lengths
    # are legal, but at least the row starts or relational operators align.
    if grouped_equations and all(aligned(ctx,main[0],r) for r in main[1:]):
        return restore([[r] for r in main])
    if not allow_sparse:
        return None
    # Repeated column anchors support missing cells and a smaller standalone
    # annotation row (e.g. an arrow in a transformation diagram).
    clusters=[]
    for i,row in enumerate(runs):
        for cell in row:
            b=geo.bounds(cell)
            x=(b[0]+b[2])/2
            matched=[(abs(x-c[0]),c) for c in clusters if i not in c[1] and
                     (abs(x-c[0])<=scale*.55 or aligned(ctx,cell,next(iter(c[1].values()))))]
            if matched:
                c=min(matched,key=lambda t:t[0])[1]
                c[1][i]=cell
                c[0]=median((geo.bounds(q)[0]+geo.bounds(q)[2])/2 for q in c[1].values())
            else:
                clusters.append([x,{i:cell}])
    repeated=[c for c in clusters if len(c[1])>=2]
    if len(repeated)<2:
        return None
    if any(len(c[1])==1 and not (fenced or all(
            len(''.join(glyph_value(g) for g in q).strip())<=2 for q in c[1].values())) for c in clusters):
        return None
    clusters.sort(key=lambda c:c[0])
    if len(clusters)>max(len(r) for r in runs)+2:
        return None
    return restore(spanning_annotations([[c[1].get(i,[]) for c in clusters] for i in range(len(runs))]))


## @brief Return one disjoint, non-owning grid; one-sided braces are legal.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @param allow_unfenced Whether local evidence authorizes an unfenced mathematical grid.
# @param leading Whether the candidate must begin at the leading edge of the current scope.
# @return (left delimiter, right delimiter, ArrayGrid), or None when recognition fails.
def mathematical_array_grid(ctx,gs,allow_unfenced=False,leading=True):
    """Return one disjoint, non-owning grid; one-sided braces are legal."""
    from physical_profiles import glyph_value, fraction_operands, maths_rules
    import physical_brackets as brackets
    if len(gs)<3:
        return None
    pairs=ctx.params['maths']['delimiter_pairs']
    scale=geo.size(gs)
    fences=[]
    for g in gs:
        if not brackets.is_delimiter(ctx,g):
            continue
        token=brackets.delimiter(ctx,gs,g)
        if token is None or token[1][0] is not g:
            continue
        box=brackets.fence_bounds(token[1])
        if box[3]-box[1]>=scale*1.65:
            fences.append((token,box))
    fences.sort(key=lambda p:p[1][0])
    # A complete pair is preferred; one-sided curly braces may open or close.
    plans=[]
    for left,lb in fences:
        if left[0] not in pairs:
            continue
        rights=[(r,rb) for r,rb in fences if r[0]==pairs[left[0]] and rb[0]>=lb[2] and
                geo.overlap(lb,rb,1)>=.65*max(lb[3]-lb[1],rb[3]-rb[1])]
        # Match an outer pair to the correct equal-height closure.
        rights.sort(key=lambda p:(abs((p[1][3]-p[1][1])-(lb[3]-lb[1])),p[1][0]))
        plans.extend((left,r,lb,rb) for r,rb in rights)
        if left[0]=='{' and not rights:
            plans.append((left,None,lb,None))
    for right,rb in fences:
        if right[0]=='}' and not any(r is right for _,r,_,_ in plans):
            plans.append((None,right,None,rb))
    for left,right,lb,rb in plans:
        used=(left[1] if left else [])+(right[1] if right else [])
        vertical=[min(b[1] for b in (lb,rb) if b),max(b[3] for b in (lb,rb) if b)]
        a=lb[2] if lb else float('-inf')
        b=rb[0] if rb else float('inf')
        if left and not right:
            # A neighbouring parallel brace starts a different expression.
            next_fence=next((q for _,q in fences if q[0]>lb[2] and
                             geo.overlap(lb,q,1)>.6*(lb[3]-lb[1])),None)
            if next_fence:
                b=next_fence[0]-scale
        if right and not left:
            prev=[q for _,q in fences if q[2]<rb[0] and geo.overlap(rb,q,1)>.6*(rb[3]-rb[1])]
            if prev:
                a=max(q[2] for q in prev)
        inside=[g for g in gs if g not in used and a-.10*scale<=g['bbox'][0] and g['bbox'][2]<=b+.10*scale
                and g['bbox'][1]>=vertical[0]-.35*scale and g['bbox'][3]<=vertical[1]+.35*scale]
        if not inside:
            continue
        # For one-sided delimiters, take contiguous horizontal runs only:
        # do not swallow a distant sibling equation or the next prose block.
        if not (left and right):
            edge=lb[2] if left else rb[0]
            direction=1 if left else -1
            ordered=sorted(inside,key=lambda g:direction*(g['bbox'][0] if left else g['bbox'][2]))
            chosen=[]
            for g in ordered:
                near=g['bbox'][0] if left else g['bbox'][2]
                if direction*(near-edge)>7.0*scale:
                    break
                chosen.append(g)
                edge=max(edge,g['bbox'][2]) if left else min(edge,g['bbox'][0])
            inside=chosen
        if not inside:
            continue
        union=used+inside
        if leading and any(g not in union and g['bbox'][2]<geo.bounds(union)[0]-.1*scale
                           and not glyph_value(g).isspace() for g in gs):
            continue
        cells=array_cells(ctx,inside,True,True,not (left and right))
        if cells is None:
            continue
        if len(cells[0])==1 and any(all(fraction_operands(ctx,bar,inside,geo.size(inside)))
                for bar in maths_rules(ctx) if geo.contains(geo.bounds(inside),bar['bbox'],geo.size(inside))):
            continue
        return left,right,cells
    if not allow_unfenced:
        return None
    # Unfenced grids require an explicit scoped formula/table proposal and
    # compact symbolic cells. Never turn aligned prose into a matrix.
    cells=array_cells(ctx,gs,False,True)
    if cells is None:
        return None
    # Unfenced one-column data is admitted only with the repeated
    # relation evidence, not as an arbitrary prose or number column.
    if len(cells[0]) == 1:
        rows=[r[0] for r in cells]
        return (None,None,cells) if (aligned_equation_rows(ctx,rows) or equation_row_anchors(ctx,rows)) else None
    values=[''.join(glyph_value(g) for g in cell).strip() for row in cells for cell in row]
    if any(len(v)>8 or any(len(w)>3 and w.isalpha() for w in v.split()) for v in values):
        # Long cells can be complete equations, not invalid grid fragments.
        # Recover their original baseline membership from the physical
        # partition; do not sort the entire detector rectangle horizontally.
        # Real spans must retain their original row/column geometry.
        if getattr(cells,'spans',()):
            return None
        rows=[sorted([g for cell in row for g in cell],key=lambda g:g['bbox'][0])
              for row in cells]
        if equation_row_anchors(ctx,rows):
            return None,None,ArrayGrid([[row] for row in rows])
        return None
    return None,None,cells


## @brief Recognise two aligned data rows with one or more centred side arrows.
# @details An arrow between rows is an annotation, not a third data row or a
#   script. Repeated labelled arrows delimit independent horizontal diagrams.
#   Match the terminal glyph of each lower cell to the upper cell's anchor;
#   this also retains alternatives such as “B or D” in one cell.
# @param ctx Current physical context.
# @param gs Physical formula glyphs within one detector proposal.
# @return Disjoint complete array plans, or an empty list on ambiguous evidence.
def transformation_arrays(ctx,gs):
    from physical_profiles import glyph_value
    rows=geo.baseline_rows(gs,max(.28,ctx.params['geometry']['baseline_tolerance']))
    if len(rows)!=3:
        return []
    top,side,bottom=rows
    arrows=[g for g in side if glyph_value(g) in ('↓','↑','↕','⇓','⇑','⇕')]
    if not arrows:
        return []
    scale=geo.size(top+bottom)
    if not all(geo.size([g])<.85*scale for g in arrows):
        return []
    # A short label before each arrow is permitted; no other centre-row
    # material may be interpreted as an annotation.
    labels=[]; remaining=list(side)
    for arrow in arrows:
        prefix=[g for g in remaining if g['bbox'][0]<arrow['bbox'][0]]
        label=''.join(glyph_value(g) for g in prefix).strip()
        if label and not re.fullmatch(r'[A-Za-z]{1,3}:',label):
            return []
        labels.append((prefix,arrow))
        remaining=[g for g in remaining if g not in prefix and g is not arrow]
    if any(not glyph_value(g).isspace() for g in remaining):
        return []
    if remaining:
        return []  # Do not discard even physical blank IDs.
    plans=[]
    for i,(label,arrow) in enumerate(labels):
        start=(label or [arrow])[0]['bbox'][0]-.2*scale
        end=(labels[i+1][0] or [labels[i+1][1]])[0]['bbox'][0]-.2*scale if i+1<len(labels) else float('inf')
        a=[g for g in top if start<=g['bbox'][0]<end]
        b=[g for g in bottom if start<=g['bbox'][0]<end]
        if not a or not b or min(a[0]['bbox'][0],b[0]['bbox'][0])<=arrow['bbox'][2]:
            return []
        upper=geo.split_runs(a,min(.65,ctx.params['geometry']['run_gap_em']))
        if len(upper)<2:
            return []
        # Use the last visible glyph rather than the trailing advance.
        anchors=[next((g for g in reversed(c) if not glyph_value(g).isspace()),None) for c in upper]
        if any(g is None for g in anchors):
            return []
        lower=[]; pos=0
        for anchor in anchors:
            matches=[j for j in range(pos,len(b)) if not glyph_value(b[j]).isspace()
                     and abs(b[j]['bbox'][2]-anchor['bbox'][2])<=.55*scale]
            if not matches:
                return []
            j=min(matches,key=lambda j:abs(b[j]['bbox'][2]-anchor['bbox'][2]))
            stop=j+1
            while stop<len(b) and glyph_value(b[stop]).isspace():
                stop+=1
            lower.append(b[pos:stop]);pos=stop
        if pos!=len(b):
            return []
        sides=([label] if label else [])+[[arrow]]
        spans=[dict(row=0,column=j,rowspan=2,colspan=1) for j in range(len(sides))]
        plans.append((None,None,ArrayGrid([sides+upper,[[] for _ in sides]+lower],spans)))
    # The physical evidence is useful only when it accounts for every input.
    if {g['id'] for _,_,grid in plans for r in grid for c in r for g in c}!={g['id'] for g in gs}:
        return []
    return plans


## @brief Recognise compound drawing paths containing only rules of separate tables.
# @details PDF drawing operators can batch distant strokes into one path. Its
#   union rectangle is not a figure. Require every straight segment to fit
#   a positively profiled table, and at least two separate table bounds.
# @param ctx Current physical context.
# @param profiles Positively identified table profiles.
# @return Original path IDs reserved from figure recognition.
def shared_table_rules(ctx,profiles):
    result=[]
    boxes=[q['bbox'] for q in profiles if q.get('rows')]
    if len(boxes)<2:
        return result
    margin=geo.size(ctx.available('glyphs'))
    matrix=ctx.page.get('rotation_matrix',[1,0,0,1,0,0])
    for path in ctx.available('paths'):
        parts=path.get('items',[])
        if len(parts)<2 or any(p[0]!='l' for p in parts):
            continue
        owners=set()
        for _,a,b in parts:
            x,y=geo.transform_point(a,matrix); X,Y=geo.transform_point(b,matrix)
            if abs(x-X)>.1 and abs(y-Y)>.1:
                break
            box=[min(x,X),min(y,Y),max(x,X),max(y,Y)]
            matches=[i for i,t in enumerate(boxes) if geo.contains(t,box,margin)]
            if len(matches)!=1:
                break
            owners.add(matches[0])
        else:
            if len(owners)>1:
                result.append(path['id'])
    return result


## @brief Enumerate fenced sibling candidates, or a single qualified unfenced grid.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param gs Physical glyph records belonging to this candidate scope.
# @param allow_unfenced Whether local evidence authorizes an unfenced mathematical grid.
# @return Yields complete disjoint candidate grid plans.
def array_candidates(ctx,gs,allow_unfenced=False):
    """Enumerate fenced sibling candidates, or a single qualified unfenced grid."""
    if allow_unfenced:
        transformations=transformation_arrays(ctx,gs)
        if transformations:
            yield from transformations
            return
    remaining=list(gs)
    while remaining:
        plan=mathematical_array_grid(ctx,remaining,False,False)
        if plan is None:
            break
        left,right,cells=plan
        refs=(left[1] if left else [])+(right[1] if right else [])+[g for r in cells for c in r for g in c]
        ids={g['id'] for g in refs}
        if not ids:
            break
        yield plan
        remaining=[g for g in remaining if g['id'] not in ids]
    if len(remaining)==len(gs) and allow_unfenced:
        plan=mathematical_array_grid(ctx,gs,True,False)
        if plan:
            yield plan


## @brief Header labels followed exclusively by Boolean assignment cells.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @return Boolean result based on heading and Boolean-assignment cell evidence.
def truth_table_evidence(rows):
    """Header labels followed exclusively by Boolean assignment cells."""
    from physical_profiles import glyph_value
    if len(rows)<3 or len(rows[0])<2 or any(len(row)!=len(rows[0]) for row in rows):
        return False
    values=[[''.join(glyph_value(g) for g in cell).strip() for cell in row] for row in rows]
    booleans={'0','1','T','F','True','False','true','false','⊤','⊥'}
    return (any(v not in booleans and any(ch.isalpha() for ch in v) for v in values[0])
            and all(v in booleans for row in values[1:] for v in row))


## @brief Thin rules that actually separate rows/columns, not cell fractions.
# @details The physical grid is evidence only; preserve original cell glyph IDs for later transactional
#   recognition.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param grid Physical cell grid containing original glyph records.
# @param rules Eligible physical rules in the same local scope.
# @return Pairs of physical rules and row/column separator positions.
def array_grid_rules(ctx,grid,rules=None):
    """Thin rules that actually separate rows/columns, not cell fractions."""
    from physical_profiles import maths_rules
    gs=[g for row in grid for cell in row for g in cell]
    if not gs:
        return []
    b=geo.bounds(gs); scale=geo.size(gs); found=[]
    row_boxes=[geo.bounds([g for c in r for g in c]) for r in grid]
    col_boxes=[geo.bounds([g for r in grid for g in r[j]]) for j in range(len(grid[0]))]
    for path in maths_rules(ctx) if rules is None else rules:
        x,y,X,Y=path['bbox']
        for orientation,boxes,lo,hi,span,required in (
            ('row',row_boxes,y,Y,X-x,b[2]-b[0]),
            ('column',col_boxes,x,X,Y-y,b[3]-b[1])):
            axis=1 if orientation=='row' else 0
            orth=1-axis
            overlap=geo.overlap(b,path['bbox'],orth)
            if hi-lo>scale*.2 or span<required*.75 or overlap<required*.75 or lo<b[axis] or hi>b[axis+2]:
                continue
            for i,(a,c) in enumerate(zip(boxes,boxes[1:]),1):
                if a and c and a[axis+2]-scale*.2<=(lo+hi)/2<=c[axis]+scale*.2:
                    found.append((path,dict(orientation=orientation,after=i)))
                    break
    return found
