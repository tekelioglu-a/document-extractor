// The same passive SVG reconstruction is used by both review modes. Prefix local definition IDs when several scenes share one page;
// this prevents a thumbnail from accidentally referring to another glyph.
const allowed = new Set('svg defs g path use image clipPath mask rect circle ellipse line polyline polygon linearGradient radialGradient stop pattern symbol text tspan'.split(' '));
function buildScene(n, inspect = null, prefix = "") {
    const tag = n.tag.split('}').pop();
    if (!allowed.has(tag)) return document.createElementNS(ns, 'g');
    const e = document.createElementNS(ns, tag);
    for (let [k, v] of Object.entries(n.attributes)) {
        const name = k.split('}').pop();
        // Do not execute event handlers, styles or external resource URLs.
        if (/^on/i.test(name) || name === 'style') continue;
        if (name === 'href' && !/^#|^data:image\/(png|jpeg|gif|webp);base64,/i.test(v)) continue;
        if (/url\(/i.test(v) && !/^(url\(#[\w.-]+\))$/.test(v)) continue;
        if (prefix) {
            if (name === 'id') v = prefix + v;
            else if (name === 'href' && v.startsWith('#')) v = '#' + prefix + v.slice(1);
            else if (v.startsWith('url(#')) v = 'url(#' + prefix + v.slice(5);
        }
        if (k.startsWith('{http://www.w3.org/1999/xlink}'))
            e.setAttributeNS('http://www.w3.org/1999/xlink', 'xlink:' + name, v);
        else if (!k.startsWith('{')) e.setAttribute(k, v);
    }
    e.setAttribute('data-scene-id', n.id);
    if (n.text) e.textContent = n.text;
    for (const c of n.children) e.append(buildScene(c, inspect, prefix));
    if (inspect) e.addEventListener('click', ev => {
        ev.stopPropagation();
        inspect(n, e);
    });
    return e;
}


// Both review modes build a page from the same authoritative scene.
let sceneSerial = 0;
function renderPage(host, page, inspect = null, recognition = null) {
    const prefix='page'+(++sceneSerial)+'-';
    const svg = buildScene(page.scene, inspect, prefix);
    host.replaceChildren(svg);
    if (recognition) recognisedScene(svg,page,recognition);
    return svg;
}
function svgNode(tag, attrs = {}) {
    const e = document.createElementNS(ns, tag);
    for (const [k,v] of Object.entries(attrs)) e.setAttribute(k,v);
    return e;
}
// Convert the selected glyph's visible bounds into displayed coordinates.
// Fall back to its native trace bounds only when a graphical link is absent.
function glyphBounds(svg, page, glyph) {
    svg.sceneNodes ||= new Map([...svg.querySelectorAll('[data-scene-id]')].map(e=>[e.getAttribute('data-scene-id'),e]));
    const el = glyph.visual_id && svg.sceneNodes.get(glyph.visual_id);
    const box = (b,m) => {
        const [x,y,X,Y] = b, points = [[x,y],[X,y],[x,Y],[X,Y]].map(([a,c])=>new DOMPoint(a,c).matrixTransform(m));
        return [Math.min(...points.map(p=>p.x)),Math.min(...points.map(p=>p.y)),
                Math.max(...points.map(p=>p.x)),Math.max(...points.map(p=>p.y))];
    };
    if (el) {
        try {
            const b=el.getBBox(), m=svg.getScreenCTM().inverse().multiply(el.getScreenCTM());
            if (b.width>0 && b.height>0) return box([b.x,b.y,b.x+b.width,b.y+b.height],m);
        } catch (_) { /* The native trace is still available. */ }
    }
    return box(glyph.bbox,new DOMMatrix(page.rotation_matrix));
}
function markBounds(svg, bounds, colour='#ce2424') {
    const [x,y,X,Y]=bounds;
    const r=svgNode('rect',{x:x-1,y:y-1,width:Math.max(X-x+2,2),height:Math.max(Y-y+2,2),
        fill:'none',stroke:colour,'stroke-width':.8,'pointer-events':'none'});
    svg.append(r);
    return r;
}

// A live decision is an explicit preview of the dictionary; otherwise read
// the saved Unicode from physical JSON. Never read SVG data-text as identity.
function effectiveGlyph(g, label) {
    return {char: label ? label.char : g.unicode,
        bold: label?.bold ?? g.label?.bold ?? Boolean(g.flags & 16),
        italic: label?.italic ?? g.label?.italic ?? Boolean(g.flags & 2)};
}
function unicodeInk(g, value, size=1) {
    const family = g.flags & 8 ? 'monospace' : g.flags & 4 ? 'serif' : 'sans-serif';
    const name=(g.font||'').replace(/^[A-Z]{6}\+/,'').replace(/[^\p{L}\p{N} ._-]/gu,'');
    const e=svgNode('text',{'font-family':name?'\"'+name+'\",'+family:family,'font-size':size,
        'font-weight':value.bold?'bold':'normal','font-style':value.italic?'italic':'normal',
        'xml:space':'preserve',stroke:'none'});
    e.textContent=value.char??'?';
    if(value.char==null)e.setAttribute('fill','#c00000');
    return e;
}

// Replace only text glyph uses; the original scene tree is the single
// renderer. Measure the original ink first, in one read phase, then replace
// its DOM nodes in place (no original glyph is shown in recognition mode).
// Type 3 fonts can have arbitrary design units and y-down transforms, so
// nominal trace size and baseline alone are insufficient for their ink.
function recognisedScene(svg,page,{value,select,ambiguous}) {
    const glyphs=new Map(page.glyphs.map(g=>[g.id,g]));
    const nodes=new Map([...svg.querySelectorAll('[data-scene-id]')].map(e=>[e.getAttribute('data-scene-id'),e]));
    const type3=new Set((page.fonts||[]).filter(f=>f[2]==='Type3').map(f=>f[0]));
    const covered=new Set(), items=[];
    svg.glyphInkBounds=new Map();
    for(const u of page.glyph_uses||[]){
        const original=nodes.get(u.scene_id);if(!original)continue;
        const candidates=(u.glyph_id_ref?[u.glyph_id_ref]:u.candidates||[]).map(id=>glyphs.get(id)).filter(Boolean);
        candidates.forEach(g=>covered.add(g.id));
        let b;try{b=original.getBBox()}catch{b=null}
        const x=Number(original.getAttribute('x')||0),y=Number(original.getAttribute('y')||0);
        if(b&&b.width>0&&b.height>0&&u.transform){
            // The recorded cumulative matrix already includes use x/y.
            const m=new DOMMatrix(u.transform), pts=[[b.x-x,b.y-y],[b.x+b.width-x,b.y-y],[b.x-x,b.y+b.height-y],[b.x+b.width-x,b.y+b.height-y]].map(([a,c])=>new DOMPoint(a,c).matrixTransform(m));
            const bounds=[Math.min(...pts.map(p=>p.x)),Math.min(...pts.map(p=>p.y)),Math.max(...pts.map(p=>p.x)),Math.max(...pts.map(p=>p.y))];
            candidates.forEach(g=>svg.glyphInkBounds.set(g.id,bounds));
        }
        items.push({u,original,candidates,b,x,y});
    }
    for(const {u,original,candidates,b,x,y} of items){
        const g=candidates[0]||{flags:0};
        const values=candidates.map(value);
        // Coincident traces can display consensus only, not a guessed ID.
        const v=values.length&&values.every(x=>JSON.stringify(x)===JSON.stringify(values[0]))?values[0]:{char:null,bold:false,italic:false};
        const group=svgNode('g',{'data-scene-id':u.scene_id});
        // Copy already-sanitised DOM attributes (including prefixed clipping),
        // except use-only attributes. Do not copy an outline reference.
        for(const a of original.attributes)if(['transform','fill','fill-opacity','opacity','clip-path','mask'].includes(a.name))group.setAttribute(a.name,a.value);
        const [a,c,d,f]=u.transform||[1,0,0,-1], flip=a*f-c*d<0?-1:1;
        const arbitrary=type3.has(g.font_xref)||!candidates.length;
        const verticalScale=Math.hypot(d,f)||1;
        const ink=unicodeInk(g,v,arbitrary?Math.max((b?.height||0)/.75,v.char==null?5/verticalScale:0,1):1);
        // For bitmap glyphs align the replacement with visible ink, not the
        // unreliable trace baseline. Standard outlines use their true origin.
        const px=arbitrary&&b?b.x:x, py=arbitrary&&b?(flip<0?b.y:b.y+b.height):y;
        if(arbitrary&&b?.width>0&&v.char!=null&&v.char.trim()){ink.setAttribute('textLength',b.width);ink.setAttribute('lengthAdjust','spacingAndGlyphs')}
        const placement=svgNode('g',{transform:'translate('+px+' '+py+') scale(1 '+flip+')'});
        placement.append(ink);group.append(placement);
        if(b&&b.width>0&&b.height>0)group.append(svgNode('rect',{x:b.x,y:b.y,width:b.width,height:b.height,fill:'transparent',stroke:'none'}));
        group.addEventListener('click',ev=>{ev.stopPropagation();if(candidates.length===1)select(g);else ambiguous(u,candidates)});
        original.replaceWith(group);
    }
    // Trace-only visible glyphs use native placement; invisible OCR layers
    // and negative-ID continuation records must not be painted twice.
    const group=svgNode('g',{transform:'matrix('+page.rotation_matrix.join(' ')+')'});
    for(const g of page.glyphs){
        if(covered.has(g.id)||g.type===3||g.glyph_id<0)continue;
        const [x,y]=g.origin,[a,b]=g.dir||[1,0],v=value(g);
        const e=unicodeInk(g,v,Math.max(g.size||1,v.char==null?5:0));
        e.setAttribute('transform','matrix('+[a,b,-b,a,x,y].join(' ')+')');
        if(v.char!=null&&Array.isArray(g.color)&&g.color.length===3)e.setAttribute('fill','rgb('+g.color.map(x=>Math.round(x*255)).join(',')+')');
        e.addEventListener('click',ev=>{ev.stopPropagation();select(g)});group.append(e);
    }
    svg.append(group);
}

// Draw an opaque pastel hierarchy in one transparent multiply layer. Child
// rectangles replace parent colours instead of accumulating alpha. White
// PDF fills cannot hide the backgrounds, and black original ink stays black.
// The visual layer never participates in glyph hit-testing.
function renderLayoutBackgrounds(svg, layout, preferences) {
    svg.querySelector('[data-layout-backgrounds]')?.remove();
    if (!layout) return;
    const layer=svgNode('g',{'data-layout-backgrounds':'true','pointer-events':'none'});
    layer.style.mixBlendMode='multiply';
    function visit(n) {
        const pref=preferences[n.type];
        if(pref?.enabled && n.bbox) {
            const [x,y,X,Y]=n.bbox;
            if(X>x&&Y>y) layer.append(svgNode('rect',{x,y,width:X-x,height:Y-y,fill:pref.color,'pointer-events':'none'}));
        }
        for(const c of n.children||[]) visit(c);
    }
    visit(layout);
    const selection=svg.querySelector('#selectedGlyph');
    if(selection)svg.insertBefore(layer,selection);else svg.append(layer);
}
