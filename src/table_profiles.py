"""Non-owning table geometry. No grammatical nodes or consumption here."""
from collections import defaultdict
import builtins
import re
import unicodedata
from statistics import median
import geometry as geo


def center(g, axis):
    b=g.get('ink_bbox') or g['bbox']
    return (b[axis]+b[axis+2])/2


def inside(g,b):
    return b[0]<=center(g,0)<=b[2] and b[1]<=center(g,1)<=b[3]


def rows_of(ctx,gs):
    # Tables tolerate small baseline variation; don't alter maths/prose tests.
    return geo.baseline_rows(gs,ctx.params['table']['baseline_cluster_em'])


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


def overlap(a,b):
    return geo.overlap(a,b,0)*geo.overlap(a,b,1)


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


def glossary(ctx,rows,strong=False):
    """Find recurring alternating compact-key / wider-definition anchors.

    The candidate uses several supporting rows, not a single exact run pair.
    A definition may wrap or contain several separate text runs.
    """
    from physical_profiles import row_baseline, horizontal
    cfg=ctx.params['table']; result=[]
    runs=[physical_runs(ctx,r) for r in rows]
    boxes=[[geo.bounds(q) for q in rr] for rr in runs]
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


def aligned(ctx,a,b):
    from physical_profiles import glyph_value
    A,B=geo.bounds(a),geo.bounds(b)
    tol=ctx.params['table']['relative_alignment_tolerance']*max(geo.size(a),geo.size(b))
    anchors=lambda B:(B[0],B[2],(B[0]+B[2])/2)
    da=next((g['bbox'][0] for g in a if glyph_value(g)=='.'),None)
    db=next((g['bbox'][0] for g in b if glyph_value(g)=='.'),None)
    return any(abs(x-y)<=tol for x,y in zip(anchors(A),anchors(B))) or (da is not None and db is not None and abs(da-db)<=tol)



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



def mathematical_array_grid(ctx,gs):
    """Offer a bracketed table/grid using the shared table alignment test.

    Accept matching, spanning or one-sided delimiters; return evidence only.
    This makes no grammatical decision and consumes no physical object.
    """
    from importlib import import_module
    from physical_profiles import glyph_value,row_runs
    from parser_context import NoMatch
    brackets=import_module('parser-bracket')
    pairs=ctx.params['maths']['delimiter_pairs']
    scale=geo.size(gs)
    fences=[]
    for g in gs:
        if not brackets.is_delimiter(ctx,g):
            continue
        try:
            token=brackets.delimiter(ctx,gs,g)
        except NoMatch:
            continue
        if token[1][0] is not g:
            continue
        box=brackets.fence_bounds(token[1])
        if box[3]-box[1]>=scale*1.8:
            fences.append((token,box))
    for left,lb in sorted((pair for pair in fences if pair[0][0] in pairs),key=lambda p:p[1][0]):
        if any(g['bbox'][2]<lb[0] and g not in left[1] and not glyph_value(g).isspace() for g in gs):
            continue
        # Prefer a real matching closure; a single left brace may legally
        # delimit cases or simultaneous equations without any closing glyph.
        rights=[pair for pair in fences if pair[0][0]==pairs[left[0]] and
                pair[1][0]>lb[2] and geo.overlap(lb,pair[1],1)>0]
        for candidate in sorted(rights,key=lambda v:v[1][0])+[None]:
            right,rb=candidate if candidate else (None,None)
            if not candidate and rights:
                continue
            used=left[1]+(right[1] if right else [])
            edge=rb[0] if rb else float('inf')
            vertical=[min(lb[1],rb[1]),max(lb[3],rb[3])] if rb else [lb[1],lb[3]]
            inside=[g for g in gs if g not in used and lb[2]<=g['bbox'][0] and g['bbox'][2]<=edge
                    and g['bbox'][1]>=vertical[0]-scale*.3 and g['bbox'][3]<=vertical[1]+scale*.3]
            rows=geo.baseline_rows(inside,ctx.params['geometry']['baseline_tolerance']) if inside else []
            if len(rows)<2 or (min(lb[3]-lb[1],rb[3]-rb[1]) if rb else lb[3]-lb[1])<geo.size(inside)*2:
                continue
            cells=[row_runs(ctx,r) for r in rows]
            if not cells[0] or not all(len(r)==len(cells[0]) and all(aligned(ctx,a,b) for a,b in zip(cells[0],r)) for r in cells[1:]):
                continue
            # A single-column, two-row stacked fraction enclosed by a fence
            # is not a mathematical table. Its fraction rule owns the split.
            if len(cells[0])==1:
                from physical_profiles import fraction_operands,maths_rules
                if any(all(fraction_operands(ctx,bar,inside,geo.size(inside)))
                       for bar in maths_rules(ctx) if geo.contains(geo.bounds(inside),bar['bbox'],geo.size(inside))):
                    continue
            if min(g['bbox'][1] for g in gs)<vertical[0]-geo.size(inside):
                continue
            return left,right,cells
    return None


def truth_table_evidence(rows):
    """Content evidence only: header labels followed by Boolean assignments."""
    from physical_profiles import glyph_value
    if len(rows)<3 or len(rows[0])<2 or any(len(row)!=len(rows[0]) for row in rows):
        return False
    values=[[''.join(glyph_value(g) for g in cell).strip() for cell in row] for row in rows]
    booleans={'0','1','T','F','True','False','true','false','⊤','⊥'}
    return (any(v not in booleans and any(ch.isalpha() for ch in v) for v in values[0])
            and all(v in booleans for row in values[1:] for v in row))
