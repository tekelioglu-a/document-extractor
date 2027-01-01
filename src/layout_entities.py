"""Reconcile detector proposals before physical profiles are constructed.

Native PDF objects, scene and raw detector results remain immutable. Entity
membership is evidence, not grammatical ownership. Distinct adjacent figures,
tables, formulae and captions are not merged just because their boxes touch.
"""
from geometry import gap, overlap, transform_box


def area(b):
    return max(0,b[2]-b[0])*max(0,b[3]-b[1])


def intersection(a,b):
    return overlap(a,b,0)*overlap(a,b,1)


def coverage(a,b):
    return intersection(a,b)/max(area(a),1e-9)


def envelope(boxes):
    return [min(b[0] for b in boxes),min(b[1] for b in boxes),
            max(b[2] for b in boxes),max(b[3] for b in boxes)]


def centre_in(b,region):
    return region[0]<=(b[0]+b[2])/2<=region[2] and region[1]<=(b[1]+b[3])/2<=region[3]


def family(label):
    return 'formula' if label in ('inline_formula','display_formula') else 'figure' if label in ('image','chart') else label


def join_captioned_panels(proposals,graphics,page,params):
    """Recover a composite whose shorter panel is above the caption gap.

    A shared external caption, a close side-by-side relationship and
    independent native ink are required. An independently captioned panel,
    an intervening text/table region or an ambiguous caption blocks joining.
    """
    p=params['layout_detector']
    w,h=page['width'],page['height']
    visuals=[q for q in proposals if family(q['label'])=='figure' and q.get('native_ids')]
    caps=[q for q in proposals if q['label']=='figure_title'
          and q['bbox'][2]-q['bbox'][0]>=p['caption_min_page_width']*w
          and max((coverage(q['bbox'],v['bbox']) for v in visuals),default=0)<p['caption_max_internal_overlap']]
    obstacles=[q['bbox'] for q in proposals if q['label'] in
               ('table','text','paragraph_title','doc_title','header','footer','footnote','reference_content')]
    def under(b,c):
        return (b[3]<=c[1]+p['caption_above_tolerance']*h and
                overlap(b,c,0)>=p['caption_horizontal_overlap']*(b[2]-b[0]))
    def anchor(b):
        found=[c for c in caps if under(b,c['bbox']) and
               c['bbox'][1]-b[3]<=p['caption_max_gap']*h]
        return min(found,key=lambda c:abs(c['bbox'][1]-b[3])) if found else None
    anchors=[anchor(q['bbox']) for q in visuals]
    groups={}
    for i,q in enumerate(visuals):
        if anchors[i] is not None:
            continue
        b=q['bbox']
        matches=[]
        for j,a in enumerate(visuals):
            cap=anchors[j]
            if cap is None:
                continue
            x,c=a['bbox'],cap['bbox']
            box=envelope([x,b])
            # A caption spanning both panels is stronger than vertical
            # distance from the bottom of the shorter panel.
            if (gap(x,b,0)>p['panel_max_horizontal_gap']*w or
                overlap(x,b,1)<p['panel_overlap']*min(x[3]-x[1],b[3]-b[1]) or
                overlap(box,c,0)<p['panel_caption_span']*(box[2]-box[0]) or
                not under(b,c) or area(box)>=p['figure_max_page_area']*w*h or
                any(coverage(o,box)>=p['native_graphic_coverage'] for o in obstacles)):
                continue
            matches.append(j)
        if matches and len({id(anchors[j]) for j in matches})==1:
            j=min(matches,key=lambda j:gap(visuals[j]['bbox'],b,0))
            groups.setdefault(j,[]).append(i)
    removed=set(); entities=[]
    for j,indices in groups.items():
        anchor_q=visuals[j]; members=[anchor_q]+[visuals[i] for i in indices]
        b=envelope([q['bbox'] for q in members]); c=anchors[j]['bbox']
        # Vision-footnote regions can be a legend or a rotated label.
        # Retain raw detections; extend only within the supported figure band.
        labels=[q['bbox'] for q in proposals if q['label']=='vision_footnote'
                and q['bbox'][1]>=b[1] and q['bbox'][3]<=b[3]
                and overlap(q['bbox'],c,0)>=p['panel_caption_span']*(q['bbox'][2]-q['bbox'][0])
                and gap(q['bbox'],b,0)<=p['panel_max_horizontal_gap']*w]
        b=envelope([b,*labels])
        native={k for q in members for k in q['native_ids']}
        # The union also contains native components missed by the detector
        # (e.g. a key below the short panel). Include crossing edge strokes,
        # but not page backgrounds or the caption itself.
        supported=[(k,a) for k,a in graphics if a[3]<=c[1]+p['caption_above_tolerance']*h
                   and (coverage(a,b)>=p['native_graphic_coverage'] or area(a)==0 and centre_in(a,b))
                   and overlap(a,c,0)>=p['panel_caption_span']*(a[2]-a[0])]
        native.update(k for k,_ in supported)
        box=envelope([b,*[a for _,a in supported]])
        if area(box)>=p['figure_max_page_area']*w*h or any(coverage(o,box)>=p['native_graphic_coverage'] for o in obstacles):
            continue
        anchor_q.update(bbox=box,native_ids=sorted(native),
                        source_proposal_indices=sorted(i for q in members for i in q['source_proposal_indices']))
        removed.update(id(q) for q in members[1:])
        entities.append(dict(bbox=box,native_ids=sorted(native)))
    return [q for q in proposals if id(q) not in removed],entities


def consolidate(page,params):
    raw=page['layout_proposals']
    transform=page['rotation_matrix']
    glyphs=[(g['id'],g.get('ink_bbox') or transform_box(g['bbox'],transform))
            for g in page['glyphs'] if g.get('type')!=3 and not g.get('empty_ink')]
    graphics=[(g['id'],transform_box(g.get('bbox',g.get('rect')),transform))
              for k in ('images','paths') for g in page[k]
              if g.get('bbox',g.get('rect')) is not None and g.get('type') not in ('clip','group')]
    groups=[]
    for i,q in enumerate(raw):
        b=q['bbox']; kind=family(q['label'])
        if area(b)<=0:
            continue
        support={k for k,a in (glyphs if kind=='formula' else graphics if kind=='figure' else ())
                 if centre_in(a,b) and (kind=='formula' or coverage(a,b)>=.5)}
        groups.append(dict(indices=[i],bbox=b,kind=kind,support=support))
    # Containment or partial overlap with shared native ink is strong evidence.
    # A table/figure class disagreement is not a same-entity merge.
    for a in groups[:]:
        if a not in groups or a['kind'] not in ('figure','formula'):
            continue
        for b in groups[:]:
            if a is b or b not in groups or a['kind']!=b['kind']:
                continue
            x,y=a['bbox'],b['bbox']; overlap_ratio=max(coverage(x,y),coverage(y,x))
            shared=a['support'] & b['support']
            if overlap_ratio>=.95 or overlap_ratio>=.30 and shared:
                a['indices']+=b['indices']; a['support']|=b['support']
                a['bbox']=envelope([x,y]); groups.remove(b)
    proposals=[]
    for g in groups:
        source=[raw[i] for i in g['indices']]
        best=max(source,key=lambda q:q['score'])
        label='display_formula' if g['kind']=='formula' and any(q['label']=='display_formula' for q in source) else best['label']
        q=dict(best,label=label,bbox=g['bbox'],source_proposal_indices=sorted(g['indices']))
        if g['kind'] in ('formula','figure'):
            q['native_ids']=sorted(g['support'])
        proposals.append(q)
    proposals,composites=join_captioned_panels(proposals,graphics,page,params)
    # Native image containment: group physical IDs under the largest envelope
    # without dropping embedded images, masks, or source scene data.
    native=[]
    images=[(g['id'],transform_box(g['bbox'],transform)) for g in page['images'] if area(g['bbox'])>0]
    for ident,b in sorted(images,key=lambda q:area(q[1]),reverse=True):
        parent=next((q for q in native if coverage(b,q['bbox'])>=.99),None)
        if parent:
            parent['native_ids'].append(ident)
        else:
            native.append(dict(bbox=b,native_ids=[ident]))
    # Some PDFs draw a large filled panel behind a vector figure. The
    # background and enclosed strokes belong to one physical entity even if
    # the detector sees only the interior. Require a unique detected visual,
    # an actual rectangle, substantial overlap and no table disagreement.
    for path in page['paths']:
        items=path.get('items',[])
        if path.get('type') not in ('f','fs') or len(items)!=1 or items[0][0]!='re':
            continue
        box=transform_box(path['rect'],transform)
        if area(box)>params['layout_detector']['figure_max_page_area']*page['width']*page['height']:
            continue
        enclosed=[q for q in proposals if q['label'] in ('image','chart') and coverage(q['bbox'],box)>=.99
                  and coverage(box,q['bbox'])>=.25 and len(q.get('native_ids',[]))>=2]
        if len(enclosed)!=1 or any(q['label']=='table' and coverage(q['bbox'],box)>=.65 for q in proposals):
            continue
        q=enclosed[0]
        members=[ident for ident,b in graphics if centre_in(b,box) and (coverage(b,box)>=.95 or area(b)==0)]
        if path['id'] in members and len(members)>1:
            native.append(dict(bbox=box,native_ids=members))
    return proposals,composites+[q for q in native if len(q['native_ids'])>1 and
            not any(set(q['native_ids'])<=set(c['native_ids']) for c in composites)]


def figure_proposals(ctx):
    """Join overlapping panels or panels sharing one external V4 caption."""
    from physical_profiles import layout_boxes, list_flat, profiles_current
    if 'figure_candidates' in ctx.page and profiles_current(ctx):
        return ctx.page['figure_candidates']
    if hasattr(ctx,'_figure_proposals'):
        return ctx._figure_proposals
    raw=layout_boxes(ctx,'image','chart')
    p=ctx.params['layout_detector']
    w,h=ctx.page['width'],ctx.page['height']
    caps=[c for c in layout_boxes(ctx,'figure_title') if c[2]-c[0]>=p['caption_min_page_width']*w
          and max((coverage(c,b) for b in raw),default=0)<p['caption_max_internal_overlap']]
    def anchor(b):
        found=[(max(0,c[1]-b[3]),i) for i,c in enumerate(caps)
               if -p['caption_above_tolerance']*h<=c[1]-b[3]<=p['caption_max_gap']*h and
               overlap(b,c,0)>=p['caption_horizontal_overlap']*min(b[2]-b[0],c[2]-c[0])]
        return min(found)[1] if found else None
    groups=[]
    for b in raw:
        cap=anchor(b)
        joined=[q for q in groups if any(max(coverage(a,b),coverage(b,a))>=p['panel_overlap']
                or cap is not None and anchor(a)==cap for a in q)]
        for q in joined:
            groups.remove(q)
        groups.append([b]+list_flat(joined))
    out=[]
    for g in groups:
        b=[min(a[0] for a in g),min(a[1] for a in g),max(a[2] for a in g),max(a[3] for a in g)]
        area=(b[2]-b[0])*(b[3]-b[1])/(w*h)
        if area<p['figure_max_page_area'] and (anchor(b) is not None or area>=p['figure_min_page_area']) and not any(
                coverage(b,t)>p['table_formula_veto_coverage'] for t in layout_boxes(ctx,'table')):
            out.append(b)
    ctx._figure_proposals=out
    return out

