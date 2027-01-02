// The same passive SVG reconstruction is used by both review modes. Prefix local definition IDs when several scenes share one page;
// this prevents a thumbnail from accidentally referring to another glyph.
const allowed = new Set('svg defs g path use image clipPath mask rect circle ellipse line polyline polygon linearGradient radialGradient stop pattern symbol text tspan'.split(' '));
/**
 * @brief Reconstruct the authoritative SVG page scene, preserving physical object associations.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param n Current scene or semantic JSON node.
 * @param inspect Callback inspecting scene elements.
 * @param prefix Inherited tree or SVG identifier prefix.
 * @return SVG element reconstructed from the scene tree.
 */
function buildScene(n, inspect = null, prefix = "") {
    const targets=inspect?new WeakMap():null;
    const svg=reconstructScene(n,prefix,targets,null);
    if(inspect)bindSceneClicks(svg,targets,inspect,null);
    return svg;
}
// Register original object identity while creating nodes, rather than scanning
// the completed DOM or attaching one event listener per physical object.
function reconstructScene(n,prefix,targets,nodes) {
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
    if(targets)targets.set(e,n);
    if(nodes)nodes.set(String(n.id),e);
    for (const c of n.children) e.append(reconstructScene(c,prefix,targets,nodes));
    return e;
}


// One listener follows the nearest registered ancestor (including SVG use
// retargeting). Original graphics and corrected glyphs share this dispatch.
function bindSceneClicks(svg,targets,inspect,recognition){
    svg.addEventListener('click',ev=>{
        for(let e=ev.target;e;e=e.parentNode){
            const hit=targets.get(e);
            if(hit){
                ev.stopPropagation();
                if(hit.tag)inspect(hit,e);
                else if(hit.glyph)recognition.select(hit.glyph);
                else if(hit.candidates.length===1)recognition.select(hit.candidates[0]);
                else recognition.ambiguous(hit.use,hit.candidates);
                return;
            }
            if(e===svg)break;
        }
    });
}

// Both review modes build a page from the same authoritative scene.
let sceneSerial = 0;
/**
 * @brief Replace the host contents with the rendered scene and optional recognition overlay.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param host DOM container in which the result is displayed.
 * @param page Physical sheet number or page data for this operation.
 * @param inspect Callback inspecting scene elements.
 * @param recognition Optional effective glyph recognition information.
 * @return No semantic result; updates the applicable UI or rendering state.
 */
function renderPage(host, page, inspect = null, recognition = null) {
    const prefix='page'+(++sceneSerial)+'-';
    const targets=inspect||recognition?new WeakMap():null;
    const nodes=recognition?new Map():null;
    const svg=reconstructScene(page.scene,prefix,inspect?targets:null,nodes);
    host.replaceChildren(svg);
    if(recognition)recognisedScene(svg,page,recognition,nodes,targets);
    if(targets)bindSceneClicks(svg,targets,inspect,recognition);
    return svg;
}
/**
 * @brief Create a namespaced SVG node with the supplied attributes.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param tag DOM element tag name.
 * @param attrs Element attributes.
 * @return Created namespaced SVG element.
 */
function svgNode(tag, attrs = {}) {
    const e = document.createElementNS(ns, tag);
    for (const [k,v] of Object.entries(attrs)) e.setAttribute(k,v);
    return e;
}
// Extraction owns original ink measurements. Old or unmeasured glyphs
// retain native trace geometry in displayed coordinates.
/**
 * @brief Obtain displayed glyph bounds in the scene coordinate system.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param svg Active SVG scene.
 * @param page Physical sheet number or page data for this operation.
 * @param glyph Whether to enter Glyph Review, or the physical glyph record where applicable.
 * @return Physical bounding rectangle in SVG coordinates.
 */
function glyphBounds(svg, page, glyph) {
    if (glyph.ink_bbox) return glyph.ink_bbox;
    const [x,y,X,Y]=glyph.bbox,m=new DOMMatrix(page.rotation_matrix);
    const pts=[[x,y],[X,y],[x,Y],[X,Y]].map(([a,b])=>new DOMPoint(a,b).matrixTransform(m));
    return [Math.min(...pts.map(p=>p.x)),Math.min(...pts.map(p=>p.y)),
            Math.max(...pts.map(p=>p.x)),Math.max(...pts.map(p=>p.y))];
}
/**
 * @brief Draw a bounding rectangle highlighting an original physical region.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param svg Active SVG scene.
 * @param bounds Displayed physical bounding rectangle.
 * @param colour Highlight stroke colour.
 * @return No semantic result; updates the applicable UI or rendering state.
 */
function markBounds(svg, bounds, colour='#ce2424') {
    const [x,y,X,Y]=bounds;
    const r=svgNode('rect',{x:x-1,y:y-1,width:Math.max(X-x+2,2),height:Math.max(Y-y+2,2),
        fill:'none',stroke:colour,'stroke-width':.8,'pointer-events':'none'});
    svg.append(r);
    return r;
}

// A live decision is an explicit preview of the dictionary; otherwise read
// the saved Unicode from physical JSON. Never read SVG data-text as identity.
/**
 * @brief Determine the effective Unicode label without changing the original glyph geometry.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param g Physical glyph record.
 * @param label Displayed label or effective glyph label.
 * @return Effective glyph label.
 */
function effectiveGlyph(g, label) {
    return {char: label ? label.char : g.unicode,
        bold: label?.bold ?? g.label?.bold ?? Boolean(g.flags & 16),
        italic: label?.italic ?? g.label?.italic ?? Boolean(g.flags & 2)};
}
/**
 * @brief Draw a corrected character at the intended physical glyph location.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param g Physical glyph record.
 * @param value Input Unicode, semantic value or preference.
 * @param size Font or rendering scale.
 * @return No semantic result; updates the applicable UI or rendering state.
 */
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
// renderer. Read stored original ink, then replace identified DOM nodes.
// Legacy JSON without measurements falls back to SVG bounds.
// Type 3 fonts can have arbitrary design units and y-down transforms, so
// nominal trace size and baseline alone are insufficient for their ink.
/**
 * @brief Overlay effective glyph corrections while keeping original scene objects available.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param svg Active SVG scene.
 * @param page Physical sheet number or page data for this operation.
 * @param recognition Effective glyph value callback.
 * @param nodes Original scene IDs indexed during reconstruction.
 * @param targets Weakly held delegated click targets.
 * @return No semantic result; updates the applicable UI or rendering state.
 */
function recognisedScene(svg,page,{value},nodes,targets) {
    const glyphs=new Map(page.glyphs.map(g=>[g.id,g]));
    const type3=new Set((page.fonts||[]).filter(f=>f[2]==='Type3').map(f=>f[0]));
    const covered=new Set(), items=[], bitmapDefinitions=new Map();
    function bitmapDefinition(id){
        if(!bitmapDefinitions.has(id))bitmapDefinitions.set(id,Boolean(nodes.get(id)?.querySelector('mask,image')));
        return bitmapDefinitions.get(id);
    }
    for(const u of page.glyph_uses||[]){
        const original=nodes.get(u.scene_id);if(!original)continue;
        const candidates=(u.glyph_id_ref?[u.glyph_id_ref]:u.candidates||[]).map(id=>glyphs.get(id)).filter(Boolean);
        candidates.forEach(g=>covered.add(g.id));
        const x=Number(original.getAttribute('x')||0),y=Number(original.getAttribute('y')||0);
        let b=null;
        if(u.ink_bbox_local){
            const [a,c,A,C]=u.ink_bbox_local;
            b={x:a+x,y:c+y,width:A-a,height:C-c};
        }else{
            try{b=original.getBBox()}catch{}
        }
        items.push({u,original,candidates,b,x,y});
    }
    for(const {u,original,candidates,b,x,y} of items){
        const g=candidates[0]||{flags:0};
        const values=candidates.map(value);
        // Coincident traces can display consensus only, not a guessed ID.
        const v=values.length&&values.every(x=>x.char===values[0].char&&x.bold===values[0].bold&&x.italic===values[0].italic)?values[0]:{char:null,bold:false,italic:false};
        if(v.char==null && (g.empty_ink || !candidates.length && b && !(b.width>0 && b.height>0)))continue;
        const group=svgNode('g',{'data-scene-id':u.scene_id});
        // Copy already-sanitised DOM attributes (including prefixed clipping),
        // except use-only attributes. Do not copy an outline reference.
        for(const a of original.attributes)if(['transform','fill','fill-opacity','opacity','clip-path','mask'].includes(a.name))group.setAttribute(a.name,a.value);
        const [a,c,d,f]=u.transform||[1,0,0,-1], flip=a*f-c*d<0?-1:1;
        const arbitrary=type3.has(g.font_xref)||!candidates.length||bitmapDefinition(u.definition_id);
        const verticalScale=Math.hypot(d,f)||1;
        const ink=unicodeInk(g,v,arbitrary?Math.max((b?.height||0)/.75,v.char==null?5/verticalScale:0,1):1);
        // For bitmap glyphs align the replacement with visible ink, not the
        // unreliable trace baseline. Standard outlines use their true origin.
        const px=arbitrary&&b?b.x:x, py=arbitrary&&b?(flip<0?b.y:b.y+b.height):y;
        if(arbitrary&&b?.width>0&&v.char!=null&&v.char.trim()){ink.setAttribute('textLength',b.width);ink.setAttribute('lengthAdjust','spacingAndGlyphs')}
        const placement=svgNode('g',{transform:'translate('+px+' '+py+') scale(1 '+flip+')'});
        placement.append(ink);group.append(placement);
        if(b&&b.width>0&&b.height>0)group.append(svgNode('rect',{x:b.x,y:b.y,width:b.width,height:b.height,fill:'transparent',stroke:'none'}));
        targets.set(group,{use:u,candidates});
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
        targets.set(e,{glyph:g});group.append(e);
    }
    svg.append(group);
}

// Draw an opaque pastel hierarchy in one transparent multiply layer. Child
// rectangles replace parent colours instead of accumulating alpha. White
// PDF fills cannot hide the backgrounds, and black original ink stays black.
// The visual layer never participates in glyph hit-testing.
// One definition for both the page and the colour-selector samples.
const layoutPatterns={
    dots:['M2 2h.01 M8 8h.01','round'],
    circles:['M1 4a3 3 0 1 0 6 0a3 3 0 1 0 -6 0','round'],
    herringbone:['M0 0l6 6 6 -6 M0 6l6 6 6 -6'],
    pinstripe:['M3 0v12'],
    diagonal:['M-3 3l6 -6 M0 12L12 0 M9 15l6 -6'],
    'broken-diagonal':['M1 5l4 -4 M7 11l4 -4'],
    crosses:['M2 2l5 5 M7 2L2 7']
};
let layoutPatternSerial=0;
/**
 * @brief Build a reusable SVG fill for the selected layout pattern and colour.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param defs SVG definitions container for reusable fills.
 * @param pref Selected overlay preference.
 * @return SVG fill reference for the requested style.
 */
function layoutFill(defs,pref){
    const opacity=(pref.opacity??35)/100;
    // Blend against white, keeping the hierarchy opaque so children replace
    // their parent's tint rather than accumulating it.
    const color='#'+[1,3,5].map(i=>Math.round(255-(255-parseInt(pref.color.slice(i,i+2),16))*opacity).toString(16).padStart(2,'0')).join('');
    if(!layoutPatterns[pref.pattern])return color;
    const id='dex-layout-pattern-'+(++layoutPatternSerial);
    const tile=svgNode('pattern',{id,patternUnits:'userSpaceOnUse',width:12,height:12});
    tile.append(svgNode('rect',{width:12,height:12,fill:color}));
    const [d,cap]=layoutPatterns[pref.pattern];
    tile.append(svgNode('path',{d,fill:'none',stroke:'#000','stroke-width':pref.pattern==='dots'?1.8:.65,
        'stroke-linecap':cap||'butt','stroke-opacity':1}));
    defs.append(tile);
    return 'url(#'+id+')';
}
/**
 * @brief Render a visual example of the overlay preference.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param pref Selected overlay preference.
 * @return No semantic result; updates the applicable UI or rendering state.
 */
function layoutSwatch(pref){
    const svg=svgNode('svg',{viewBox:'0 0 48 30',width:48,height:30,'aria-hidden':'true'});
    const defs=svgNode('defs');
    svg.append(defs,svgNode('rect',{width:48,height:30,fill:layoutFill(defs,pref)}));
    return svg;
}
/**
 * @brief Draw semantic layout overlays in the current page coordinates.
 * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
 * @param svg Active SVG scene.
 * @param layout Semantic document layout used for overlay rendering.
 * @param preferences Map of class-specific layout styles.
 * @return No semantic result; updates the applicable UI or rendering state.
 */
function renderLayoutBackgrounds(svg, layout, preferences) {
    svg.querySelector('[data-layout-backgrounds]')?.remove();
    if (!layout) return;
    const layer=svgNode('g',{'data-layout-backgrounds':'true','pointer-events':'none'});
    layer.style.mixBlendMode='multiply';
    const defs=svgNode('defs'),fills=new Map();
    layer.append(defs);
    /**
     * @brief Traverse semantic layout nodes and add only the enabled region overlays.
     * @details Keep rendered objects tied to the original physical IDs and displayed coordinates.
     * @param n Current scene or semantic JSON node.
     * @return No semantic result; updates the applicable UI or rendering state.
     */
    function visit(n) {
        const pref=preferences[n.type];
        if(pref?.enabled && n.bbox) {
            const [x,y,X,Y]=n.bbox;
            if(!fills.has(n.type))fills.set(n.type,layoutFill(defs,pref));
            if(X>x&&Y>y) layer.append(svgNode('rect',{x,y,width:X-x,height:Y-y,fill:fills.get(n.type),'pointer-events':'none'}));
        }
        for(const c of n.children||[]) visit(c);
    }
    visit(layout);
    const selection=svg.querySelector('#selectedGlyph');
    if(selection)svg.insertBefore(layer,selection);else svg.append(layer);
}
