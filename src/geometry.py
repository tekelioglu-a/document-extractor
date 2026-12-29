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
