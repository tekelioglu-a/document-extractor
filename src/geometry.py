"""Geometry only: displayed page coordinates, alignment and gap measurements."""
from statistics import median
from pathlib import Path
import json
from math import hypot


## @brief Apply the PDF affine transformation to a point in source coordinates.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param p Point, parameters or local profile supplied by the caller.
# @param m Six-parameter affine transformation.
# @return Tuple of the computed values in the order established by the implementation.
def transform_point(p, m):
    x, y = p
    a, b, c, d, e, f = m
    return a*x+c*y+e, b*x+d*y+f


## @brief Transform every rectangle corner before taking bounds, preserving rotated boxes.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param b Second input object, bounding box or scalar for the comparison.
# @param m Six-parameter affine transformation.
# @return List of resulting values in the order established by the implementation.
def transform_box(b, m):
    x, y, X, Y = b
    points = [transform_point(p, m) for p in ((x,y),(X,y),(x,Y),(X,Y))]
    return [min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points)]


## @brief Compute the tight union of available bounding boxes.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param items Physical records in the current inherited scope.
# @return List of resulting values in the order established by the implementation.
def bounds(items):
    boxes = [i['bbox'] for i in items if i.get('bbox') is not None]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


## @brief Measure intersection length along the selected coordinate axis.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param a First input object, bounding box or scalar for the comparison.
# @param b Second input object, bounding box or scalar for the comparison.
# @param axis Coordinate index: zero for horizontal, one for vertical.
# @return Nonnegative intersection length in page units.
def overlap(a, b, axis):
    return max(0, min(a[axis+2], b[axis+2])-max(a[axis], b[axis]))


## @brief Measure positive separation along the selected axis; overlapping boxes have zero gap.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param a First input object, bounding box or scalar for the comparison.
# @param b Second input object, bounding box or scalar for the comparison.
# @param axis Coordinate index: zero for horizontal, one for vertical.
# @return Nonnegative separation in page units.
def gap(a, b, axis):
    return max(0, b[axis]-a[axis+2], a[axis]-b[axis+2])


## @brief Use the median positive glyph size as a robust local geometric scale.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param items Physical records in the current inherited scope.
# @return Median positive glyph size; one when no positive size exists.
def size(items):
    return median([i['size'] for i in items if i.get('size',0)>0] or [1])


## @brief Measure the scale-independent difference between two nonnegative magnitudes.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param a First input object, bounding box or scalar for the comparison.
# @param b Second input object, bounding box or scalar for the comparison.
# @return Absolute relative difference, or zero when both inputs are zero.
def relative_difference(a,b):
    return abs(a-b)/max(a,b) if max(a,b)>0 else 0


## @brief Read the displayed vertical origin for baseline grouping.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param g Physical glyph or object to inspect.
# @return Vertical origin coordinate of the displayed glyph.
def baseline(g):
    return g['origin'][1]


## @brief Candidate baseline bands, not committed logical lines.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param glyphs Physical glyph records or reference glyphs to inspect.
# @param tolerance Maximum allowed difference in the units defined by the function.
# @param reference Callable that returns the baseline or other alignment reference for each glyph.
# @return List of resulting values in the order established by the implementation.
def baseline_rows(glyphs, tolerance, reference=baseline):
    """Candidate baseline bands, not committed logical lines."""
    rows = []
    # Maintain running baseline means and sizes rather than recalculating a
    # median on every glyph in a long row.
    centers=[]
    for g in sorted(glyphs, key=lambda g:(reference(g),g['bbox'][0],g['id'])):
        y=reference(g); s=g.get('size',1)
        if rows and abs(y-centers[-1][0]) <= tolerance*max(centers[-1][1],s):
            n=len(rows[-1])
            old,old_size=centers[-1]
            centers[-1]=((old*n+y)/(n+1),(old_size*n+s)/(n+1))
            rows[-1].append(g)
        else:
            rows.append([g]);centers.append((y,s))
    return [sorted(r,key=lambda g:(g['bbox'][0],g['id'])) for r in rows]


## @brief Split an aligned band at unusually wide gaps between glyphs.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @param factor Relative font-size multiplier for the horizontal run-gap threshold.
# @return Physical runs in horizontal reading order.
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


## @brief Compare consecutive positive gaps; zero/overlap is not a reference gap.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param previous Previously accepted sibling semantic nodes, used as context.
# @param following Next positive physical gap used to evaluate a boundary.
# @param multiplier Dimensionless relative-gap or size threshold.
# @return Boolean result of the stated condition.
def gap_boundary(previous, following, multiplier):
    """Compare consecutive positive gaps; zero/overlap is not a reference gap."""
    return previous is not None and previous>0 and following>=multiplier*previous


## @brief Grow in four directions, comparing each new positive gap with the last internal positive gap in
#   that direction. Caller supplies sibling scope.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param seed Initial physical object from which candidate expansion begins.
# @param candidates Eligible candidate objects from the caller's inherited physical scope.
# @param multiplier Dimensionless relative-gap or size threshold.
# @return Objects connected to the seed by the relative-gap expansion rule.
def expand(seed, candidates, multiplier):
    """Grow in four directions, comparing each new positive gap with the last
    internal positive gap in that direction. Caller supplies sibling scope."""
    selected=[seed]
    available={i['id']:i for i in candidates if i['id']!=seed['id']}
    box=seed['bbox'][:]
    previous=[None]*4
    stopped=set()
    while available:
        # Contained positive-area objects are zero-gap choices in direction
        # four and never grow the envelope or change directional gap history.
        # Absorb them as a batch; this is essential for dense vector charts.
        enclosed=[i for i in available.values() if contains(box,i['bbox'])
                  and all(overlap(box,i['bbox'],a)>0 for a in (0,1))]
        for i in enclosed:
            selected.append(i)
            del available[i['id']]
        choices=[]
        for i in available.values():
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
        selected.append(i); del available[i['id']]
        box=bounds([{'bbox':box},i])
        if d!=4 and distance>0:
            previous[d]=distance
    return selected


## @brief Empty intervals in the projection of a set of boxes.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param boxes Rectangles in the displayed coordinates for the geometric operation.
# @param axis Coordinate index: zero for horizontal, one for vertical.
# @return Candidate empty intervals spanning the requested axis.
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


## @brief Test whether an outer rectangle encloses the inner one within an explicit tolerance.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param outer Outer bounds or enclosing candidate.
# @param inner Inner bounds or candidate to test against the enclosing object.
# @param tolerance Maximum allowed difference in the units defined by the function.
# @return True if the inner box lies inside the outer box with the supplied tolerance.
def contains(outer, inner, tolerance=0):
    return all(outer[a]-tolerance<=inner[a] and inner[a+2]<=outer[a+2]+tolerance for a in (0,1))


## @brief Snap, join and reconstruct the smallest closed rectangles.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param segments Candidate physical rule segments for the grid.
# @param tolerance Maximum allowed difference in the units defined by the function.
# @return Candidate grid cells bounded by recognized physical rules.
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
    ## @brief Test whether rule segments meet at an inferred grid intersection.
    # @details Measurements are in the displayed page coordinate system unless a transformation is
    #   explicitly requested.
    # @param axis Coordinate index: zero for horizontal, one for vertical.
    # @param pos Coordinate of the candidate rule intersection.
    # @param a First input object, bounding box or scalar for the comparison.
    # @param b Second input object, bounding box or scalar for the comparison.
    # @return Boolean indicating whether the proposed segments meet.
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


## @brief Grow a graphic envelope inside the caller's scope, not through prose. Inspired by PDFFigures
#   2.0's obstacle-bounded region proposals.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param seed Initial physical object from which candidate expansion begins.
# @param graphics Available drawing paths and image objects.
# @param obstacles Physical objects that must not be swallowed by the candidate.
# @param distance Maximum permitted distance from the candidate geometry.
# @param multiplier Dimensionless relative-gap or size threshold.
# @return Geometry proposal for the current candidate region.
def region_proposal(seed, graphics, obstacles, distance, multiplier):
    """Grow a graphic envelope inside the caller's scope, not through prose.
    Inspired by PDFFigures 2.0's obstacle-bounded region proposals.
    """
    candidates=[g for g in graphics if gap(seed['bbox'],g['bbox'],1)<=distance
                and not any(o[1]<g['bbox'][1] and seed['bbox'][3]<=o[1]
                            and o[3]<=g['bbox'][1] and overlap(o,g['bbox'],0)>0
                            for o in obstacles)]
    return expand(seed,candidates,multiplier)


## @brief Displayed ink bounds from uniquely associated glyph uses.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param page Physical page record containing original objects and displayed geometry.
# @return None; effects are applied to the explicitly provided state or destination.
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
    ## @brief Traverse the current tree recursively while preserving traversal order.
    # @details Measurements are in the displayed page coordinate system unless a transformation is
    #   explicitly requested.
    # @param n Current tree node or local record under examination.
    # @return Yields the matching records in traversal order; does not return a materialized collection.
    def walk(n):
        yield n
        for child in n.get('children',()):
            yield from walk(child)
    nodes={n['id']:n for n in walk(page['scene'])}
    ## @brief Extract the local element name from the parsed XML.
    # @details Measurements are in the displayed page coordinate system unless a transformation is
    #   explicitly requested.
    # @param n Current tree node or local record under examination.
    # @return Local XML tag name.
    def tag(n):
        return n['tag'].rsplit('}',1)[-1]
    ## @brief Obtain the measured SVG geometry for the current scene element.
    # @details Measurements are in the displayed page coordinate system unless a transformation is
    #   explicitly requested.
    # @param n Current tree node or local record under examination.
    # @return Measured element bounds or no usable geometry.
    def measured(n):
        boxes=[]
        ## @brief Visit an SVG scene element and propagate inherited coordinate transforms.
        # @details Measurements are in the displayed page coordinate system unless a transformation is
        #   explicitly requested.
        # @param n Current tree node or local record under examination.
        # @param parent Parent element or context used for inherited constraints.
        # @return None; effects are applied to the explicitly provided state or destination.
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


## @brief Measure independent ink envelopes in scanned single/pair/quad viewports.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param page Physical page record containing original objects and displayed geometry.
# @param image Image evidence to inspect or process.
# @param white_fraction Required fraction of a candidate gap that is blank.
# @return Evidence of the two raster halves of a spread, or no match.
def raster_grid(page,image,white_fraction,arrangement=(1,2)):
    """Ink envelopes within a 1x2, 2x1 or 2x2 scanned-sheet grid.

    Analyse the single embedded raster without attributing its physical image
    occurrence to multiple logical pages. Cross-gutter ink remains detectable
    because adjacent cropped envelopes touch the grid boundary.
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
    rows,columns=arrangement
    xs=[round((page['width']*c/columns-x)/(X-x)*w) for c in range(columns+1)]
    ys=[round((page['height']*r/rows-y)/(Y-y)*h) for r in range(rows+1)]
    xs[0],xs[-1]=max(0,xs[0]),min(w,xs[-1])
    ys[0],ys[-1]=max(0,ys[0]),min(h,ys[-1])
    if not all(0<=a<b<=limit for values,limit in ((xs,w),(ys,h))
               for a,b in zip(values,values[1:])):
        return None
    boxes=[]
    for r in range(rows):
        for c in range(columns):
            left,top,right,bottom=xs[c],ys[r],xs[c+1],ys[r+1]
            box=ink.crop((left,top,right,bottom)).getbbox()
            boxes.append([x+(left+box[0])*(X-x)/w,y+(top+box[1])*(Y-y)/h,
                          x+(left+box[2])*(X-x)/w,y+(top+box[3])*(Y-y)/h] if box else None)
    return boxes


def raster_halves(page,image,white_fraction):
    """Compatibility wrapper for existing horizontal scanned spreads."""
    return raster_grid(page,image,white_fraction,(1,2))


## @brief Read the central recognition parameters and prepare derived lookup indexes.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param path File path or physical path record for the current operation.
# @return Dictionary of parameters and derived lookup indexes.
def load_parameters(path=Path(__file__).resolve().with_name('params.json')):
    p=json.loads(Path(path).read_text(encoding='utf-8'))
    for section in ('paragraph','scripts','table','grouping','geometry','layout_detector'):
        for key,value in p[section].items():
            if isinstance(value,bool) or not isinstance(value,(float,int)) or not 0<value<100:
                raise ValueError(f'Invalid recognition parameter {section}.{key}')
    seen=set(); index={}
    for op in p['maths']['protected_operators']:
        if op['id'] in seen:
            raise ValueError('Duplicate protected operator')
        seen.add(op['id'])
        representations=[''.join(chr(int(c.removeprefix('U+'),16)) for c in u.split()) for u in op['unicode']]
        if op['symbol'] not in representations or any(not r for r in representations):
            raise ValueError('Malformed operator Unicode list')
        for representation in representations:
            entries=index.setdefault(representation[0],[])
            if any(r==representation for r,_ in entries):
                raise ValueError('Ambiguous operator Unicode: '+representation)
            entries.append((representation,op))
    p['_delimiter_extenders']={chr(int(u.removeprefix('U+'),16)) for u in p['maths']['delimiter_extenders']}
    p['_operator_index']={c:sorted(entries,key=lambda item:len(item[0]),reverse=True) for c,entries in index.items()}
    return p



## @brief Read the precomputed displayed geometry; legacy records keep their native fallback.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param original Original source record prior to the displayed-coordinate transformation.
# @param kind Requested record, object or grammatical node type.
# @param m Six-parameter affine transformation.
# @return Displayed physical object with stable ID, or None if unusable.
def layout_object(original,kind,m):
    """Read the precomputed displayed geometry; legacy records keep their native fallback."""
    g=dict(original,kind=kind)
    b=g.get('bbox',g.get('rect'))
    if b is None:
        return None
    g['bbox']=g.get('layout_bbox') or transform_box(b,m)
    if 'layout_size' in g:
        g['size']=g['layout_size']
    if 'origin' in g:
        g['origin']=g.get('layout_origin') or transform_point(g['origin'],m)
        d=g.get('dir',[1,0])
        g['dir']=g.get('layout_direction') or [m[0]*d[0]+m[2]*d[1],m[1]*d[0]+m[3]*d[1]]
    return g


## @brief Normalise physical measurements once, after the effective glyph labels are known.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param page Physical page record containing original objects and displayed geometry.
# @param params Central recognition parameters shared by physical and grammatical stages.
# @return None; effects are applied to the explicitly provided state or destination.
def prepare_glyph_layout(page,params):
    """Normalise physical measurements once, after the effective glyph labels are known."""
    import unicodedata
    m=page.get('rotation_matrix',[1,0,0,1,0,0])
    maths=params['maths']
    delimiters=set(maths['delimiter_pairs'])|set(maths['delimiter_pairs'].values())|params['_delimiter_extenders']
    delimiters.update(c for parts in maths['delimiter_components'].values() for c in parts)
    origins={}
    rotated=tuple(m)!=(1,0,0,1,0,0)
    for kind in ('glyphs','paths','images'):
        for raw in page.get(kind,[]):
            g=layout_object(raw,kind,m)
            if g is None:
                continue
            # Only persist alternative coordinates where the native record differs.
            if rotated:
                raw['layout_bbox']=g['bbox']
                if 'origin' in g:
                    raw.update(layout_origin=list(g['origin']),layout_direction=g['dir'])
            if kind!='glyphs':
                continue
            y=baseline(g); s=size([g]); ink=g.get('ink_bbox')
            value=g.get('unicode') or '�'
            bitmap='layout_size' in g
            estimate=y; method='native'
            if bitmap and ink and abs(g.get('dir',[1,0])[0])>.9:
                if len(value)==1 and (value.isdecimal() or value.isalpha() and 'LATIN' in unicodedata.name(value,'') or value==','):
                    estimate=ink[3]-(s*params['scripts']['bitmap_descender_em'] if value in 'gjpqy,' else 0)
                    method='bitmap_ink_descender' if value in 'gjpqy,' else 'bitmap_ink'
            raw.update(layout_baseline=estimate,layout_baseline_method=method)
            raw.pop('layout_math_axis',None)
            if ink:
                tall=ink[3]-ink[1]>s
                operator=any(rep==value for rep,_ in params['_operator_index'].get(value[0],[]))
                if (bitmap and tall and operator or not bitmap and y<(ink[1]+ink[3])/2 and (operator or value in delimiters and tall)):
                    raw['layout_math_axis']=(ink[1]+ink[3])/2+s*params['geometry']['math_axis_offset_em']
                if not g.get('empty_ink'):
                    origins.setdefault(tuple(g['origin']),[]).append(g['id'])
    for g in page.get('glyphs',[]):
        g.pop('redundant_advance_of',None)
        if g.get('empty_ink') and 'layout_size' in g and (g.get('unicode') is None or (g.get('unicode') or '�').isspace()):
            ids=origins.get(tuple(g.get('layout_origin') or transform_point(g['origin'],m)))
            if ids:
                g['redundant_advance_of']=ids


## @brief Read the prepared script anchor without repairing glyph geometry.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param g Physical glyph or object to inspect.
# @return Effective baseline for script recognition.
def script_baseline(ctx,g):
    """Read the prepared script anchor without repairing glyph geometry."""
    return g.get('layout_baseline',baseline(g))


## @brief Large operator/delimiter anchor, otherwise the native writing origin.
# @details Measurements are in the displayed page coordinate system unless a transformation is explicitly
#   requested.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param g Physical glyph or object to inspect.
# @return Effective displayed mathematical baseline.
def maths_baseline(ctx,g):
    """Large operator/delimiter anchor, otherwise the native writing origin."""
    return g.get('layout_math_axis',baseline(g))
