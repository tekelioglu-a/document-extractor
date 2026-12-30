"""Geometry only: displayed page coordinates, alignment and gap measurements."""
from statistics import median
from math import hypot


def transform_point(p, m):
    x, y = p
    a, b, c, d, e, f = m
    return a*x+c*y+e, b*x+d*y+f


def transform_box(b, m):
    x, y, X, Y = b
    points = [transform_point(p, m) for p in ((x,y),(X,y),(x,Y),(X,Y))]
    return [min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points)]


def bounds(items):
    boxes = [i['bbox'] for i in items if i.get('bbox') is not None]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def overlap(a, b, axis):
    return max(0, min(a[axis+2], b[axis+2])-max(a[axis], b[axis]))


def gap(a, b, axis):
    return max(0, b[axis]-a[axis+2], a[axis]-b[axis+2])


def size(items):
    return median([i['size'] for i in items if i.get('size',0)>0] or [1])


def relative_difference(a,b):
    return abs(a-b)/max(a,b) if max(a,b)>0 else 0


def baseline(g):
    return g['origin'][1]


def baseline_rows(glyphs, tolerance):
    """Candidate baseline bands, not committed logical lines."""
    rows = []
    # Maintain running baseline means and sizes rather than recalculating a
    # median on every glyph in a long row.
    centers=[]
    for g in sorted(glyphs, key=lambda g:(baseline(g),g['bbox'][0],g['id'])):
        y=baseline(g); s=g.get('size',1)
        if rows and abs(y-centers[-1][0]) <= tolerance*max(centers[-1][1],s):
            n=len(rows[-1])
            old,old_size=centers[-1]
            centers[-1]=((old*n+y)/(n+1),(old_size*n+s)/(n+1))
            rows[-1].append(g)
        else:
            rows.append([g]);centers.append((y,s))
    return [sorted(r,key=lambda g:(g['bbox'][0],g['id'])) for r in rows]


def split_runs(row, factor):
    """Split an aligned band at unusually wide gaps between glyphs."""
    if not row:
        return []
    out=[[row[0]]]; scale=size(row); blanks=0
    for g in row[1:]:
        t=g.get('unicode') or ''
        if (not t.isspace() and blanks>=2) or gap(out[-1][-1]['bbox'],g['bbox'],0)>factor*scale:
            out.append([])
        out[-1].append(g)
        blanks=blanks+1 if t.isspace() else 0
    return out


def gap_boundary(previous, following, multiplier):
    """Compare consecutive positive gaps; zero/overlap is not a reference gap."""
    return previous is not None and previous>0 and following>=multiplier*previous


def expand(seed, candidates, multiplier):
    """Grow in four directions, comparing each new positive gap with the last
    internal positive gap in that direction. Caller supplies sibling scope."""
    selected=[seed]
    available=[i for i in candidates if i['id']!=seed['id']]
    previous=[None]*4
    stopped=set()
    while available:
        box=bounds(selected)
        choices=[]
        for i in available:
            b=i['bbox']
            for d,(axis,side) in enumerate(((0,-1),(0,1),(1,-1),(1,1))):
                if d in stopped or not overlap(box,b,1-axis):
                    continue
                if (side<0 and b[axis]<box[axis]) or (side>0 and b[axis+2]>box[axis+2]):
                    choices.append((gap(box,b,axis),d,i['id'],i))
            if all(overlap(box,b,a)>0 for a in (0,1)):
                choices.append((0,4,i['id'],i))
        if not choices:
            break
        distance,d,_,i=min(choices,key=lambda x:x[:3])
        if d!=4 and gap_boundary(previous[d],distance,multiplier):
            stopped.add(d)
            continue
        selected.append(i); available.remove(i)
        if d!=4 and distance>0:
            previous[d]=distance
    return selected


def corridors(boxes, axis):
    """Empty intervals in the projection of a set of boxes."""
    spans=sorted((b[axis],b[axis+2]) for b in boxes)
    if not spans:
        return []
    end=spans[0][1]; out=[]
    for a,b in spans[1:]:
        if a>end:
            out.append((end,a))
        end=max(end,b)
    return out


def expand_rectangles(boxes, envelope):
    """Partition an envelope at whitespace midpoints without cutting ink.

    Prefer whole-band corridors, tiling regular and staggered panel grids.
    In an inseparable arrangement constrain each pair on a separating axis;
    pre-existing overlapping/outside seeds cannot safely be expanded.
    """
    if not boxes:
        return []
    if all(contains(envelope,b) for b in boxes):
        if len(boxes)==1:
            return [list(envelope)]
        cuts=[((end-start)/(envelope[axis+2]-envelope[axis]),axis,(start+end)/2)
              for axis in (0,1) if envelope[axis+2]>envelope[axis]
              for start,end in corridors(boxes,axis)]
        if cuts:
            _,axis,mid=max(cuts)
            left=[i for i,b in enumerate(boxes) if b[axis+2]<=mid]
            right=[i for i,b in enumerate(boxes) if b[axis]>=mid]
            result=[None]*len(boxes)
            for indices,edge in ((left,axis+2),(right,axis)):
                scope=list(envelope);scope[edge]=mid
                for i,b in zip(indices,expand_rectangles([boxes[i] for i in indices],scope)):
                    result[i]=b
            return result
    result=[list(envelope) if contains(envelope,b) else list(b) for b in boxes]
    for i,a in enumerate(boxes):
        for j in range(i+1,len(boxes)):
            b=boxes[j]
            axes=[k for k in (0,1) if a[k+2]<=b[k] or b[k+2]<=a[k]]
            if not axes:
                result[i]=list(a);result[j]=list(b)
                continue
            axis=max(axes,key=lambda k:(gap(a,b,k)/(max(a[k+2],b[k+2])-min(a[k],b[k]) or 1),k))
            left,right=(i,j) if a[axis+2]<=b[axis] else (j,i)
            mid=(boxes[left][axis+2]+boxes[right][axis])/2
            result[left][axis+2]=min(result[left][axis+2],mid)
            result[right][axis]=max(result[right][axis],mid)
    return result


def contains(outer, inner, tolerance=0):
    return all(outer[a]-tolerance<=inner[a] and inner[a+2]<=outer[a+2]+tolerance for a in (0,1))


def ruled_cells(segments, tolerance):
    """Snap, join and reconstruct the smallest closed rectangles.

    Segments are (axis, position, start, end), axis 0 for vertical.
    Adapted from pdfplumber's edge/intersection and cell algorithms.
    """
    edges=[{},{}]
    for axis,pos,a,b in sorted(segments):
        group=edges[axis]
        key=next((k for k in group if abs(k-pos)<=tolerance),pos)
        group.setdefault(key,[]).append((a,b))
    for group in edges:
        for key,spans in group.items():
            joined=[]
            for a,b in sorted(spans):
                if joined and a<=joined[-1][1]+tolerance:
                    joined[-1][1]=max(joined[-1][1],b)
                else:
                    joined.append([a,b])
            group[key]=joined
    def connects(axis,pos,a,b):
        return any(x-tolerance<=a<=b<=y+tolerance for x,y in edges[axis][pos])
    # Enumerate actual joints first, not the Cartesian product of all
    # coordinates in a complex drawing.
    joints=set()
    for x,vs in edges[0].items():
        for y,hs in edges[1].items():
            if any(a-tolerance<=y<=b+tolerance for a,b in vs) and any(a-tolerance<=x<=b+tolerance for a,b in hs):
                joints.add((x,y))
    columns={}; rows={}
    for x,y in sorted(joints):
        columns.setdefault(x,[]).append(y)
        rows.setdefault(y,[]).append(x)
    cells=[]
    for x,y in sorted(joints):
        found=next(([x,y,X,Y] for Y in columns[x] if Y>y and connects(0,x,y,Y)
                    for X in rows[y] if X>x and connects(1,y,x,X)
                    and (X,Y) in joints and connects(0,X,y,Y) and connects(1,Y,x,X)),None)
        if found:
            cells.append(found)
    return cells


def region_proposal(seed, graphics, obstacles, distance, multiplier):
    """Grow a graphic envelope inside the caller's scope, not through prose.
    Inspired by PDFFigures 2.0's obstacle-bounded region proposals.
    """
    candidates=[g for g in graphics if gap(seed['bbox'],g['bbox'],1)<=distance
                and not any(o[1]<g['bbox'][1] and seed['bbox'][3]<=o[1]
                            and o[3]<=g['bbox'][1] and overlap(o,g['bbox'],0)>0
                            for o in obstacles)]
    return expand(seed,candidates,multiplier)


def measure_glyphs(page):
    """Displayed ink bounds from uniquely associated glyph uses.

    MuPDF represents bitmap glyphs as SVG groups containing a mask/image
    definition and a painted rectangle. Their native text trace can have a
    zero advance and a nominal size unrelated to visible ink. Use the
    existing scene transforms, not a guessed expansion of the nominal font.
    Store measured outlines and bitmap rectangles once, during extraction.
    Unsupported or ambiguous definitions retain native geometry.
    """
    from fontTools.misc.transform import Transform
    from fontTools.pens.boundsPen import BoundsPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.svgLib.path import parse_path
    import re

    if not page.get('scene') or not page.get('glyph_uses'):
        return
    def walk(n):
        yield n
        for child in n.get('children',()):
            yield from walk(child)
    nodes={n['id']:n for n in walk(page['scene'])}
    def tag(n):
        return n['tag'].rsplit('}',1)[-1]
    def measured(n):
        boxes=[]
        def visit(n,parent):
            kind=tag(n)
            if kind in ('defs','mask','clipPath','pattern'):
                return
            a=n['attributes']
            transform=a.get('transform')
            if transform:
                match=re.fullmatch(r'matrix\(([^)]+)\)',transform)
                if not match:
                    raise ValueError('Unsupported glyph transform')
                parent=parent.transform(Transform(*map(float,re.split(r'[\s,]+',match[1].strip()))))
            if kind in ('rect','image'):
                x,y=float(a.get('x',0)),float(a.get('y',0))
                w,h=float(a['width']),float(a['height'])
                if w>0 and h>0:
                    boxes.append({'bbox':transform_box([x,y,x+w,y+h],parent)})
            elif kind=='path':
                pen=BoundsPen(None)
                parse_path(a['d'],TransformPen(pen,parent))
                if pen.bounds:
                    boxes.append({'bbox':pen.bounds})
            elif kind not in ('g','symbol','svg'):
                raise ValueError('Unsupported glyph element')
            for child in n.get('children',()):
                visit(child,parent)
        try:
            visit(n,Transform())
        except (ValueError,KeyError,TypeError):
            return None
        return bounds(boxes)
    cache={}; heights={}; members={}; glyphs={g['id']:g for g in page['glyphs']}
    for u in page['glyph_uses']:
        oid=u.get('glyph_id_ref')
        did=u.get('definition_id')
        if not oid or not did or not u.get('transform') or did not in nodes:
            continue
        if did not in cache:
            n=nodes[did]
            cache[did]=(measured(n),any(tag(c) in ('mask','image') for c in walk(n)))
        local,bitmap=cache[did]
        g=glyphs[oid]
        members.setdefault(u['svg_font'],[]).append(g)
        if not local:
            n=nodes[did]
            if tag(n)=='g' and not n.get('children'):
                g['empty_ink']=True
            continue
        visual=transform_box(local,u['transform'])
        u['ink_bbox_local']=local
        g['ink_bbox']=visual
        if bitmap:
            native=transform_box(g['bbox'],page.get('rotation_matrix',[1,0,0,1,0,0]))
            g['layout_bbox']=bounds([{'bbox':native},{'bbox':visual}])
            height=visual[3]-visual[1]
            if height>0:
                heights.setdefault(u['svg_font'],[]).append(height)
    for font,group in heights.items():
        scale=median(group)
        for g in members[font]:
            g['layout_size']=scale


def raster_halves(page,image,white_fraction):
    """Measure a single axis-aligned scanned sheet's two ink envelopes.

    Use the original embedded raster, not its enclosing image rectangle.
    Reject ambiguous scene associations or transforms conservatively.
    """
    import base64
    from io import BytesIO
    from PIL import Image

    def images(n):
        if n['tag'].rsplit('}',1)[-1]=='image':
            yield n['attributes']
        for c in n.get('children',()):
            yield from images(c)
    if len(page.get('images',[]))!=1 or not page.get('scene') or not image.get('transform'):
        return None
    candidates=[a for a in images(page['scene']) if a.get('width')==str(image['width'])
                and a.get('height')==str(image['height'])]
    if len(candidates)!=1:
        return None
    href=next((v for k,v in candidates[0].items() if k.endswith('href')), '')
    if not href.startswith('data:image/'):
        return None
    m=page.get('rotation_matrix',[1,0,0,1,0,0])
    a,b,c,d,e,f=image['transform']
    x,y=transform_point((e,f),m)
    X,Y=transform_point((e+a+c,f+b+d),m)
    if X<=x or Y<=y or abs(m[0]*c+m[2]*d)>1e-3 or abs(m[1]*a+m[3]*b)>1e-3:
        return None
    try:
        with Image.open(BytesIO(base64.b64decode(href.split(',',1)[1]))) as im:
            ink=im.convert('L').point(lambda v:255 if v<255*white_fraction else 0)
    except (OSError,ValueError):
        return None
    w,h=ink.size
    mid=round((page['width']/2-x)/(X-x)*w)
    if not 0<mid<w:
        return None
    boxes=[]
    for lo,hi in ((0,mid),(mid,w)):
        box=ink.crop((lo,0,hi,h)).getbbox()
        boxes.append([x+(lo+box[0])*(X-x)/w,y+box[1]*(Y-y)/h,
                      x+(lo+box[2])*(X-x)/w,y+box[3]*(Y-y)/h] if box else None)
    return boxes
