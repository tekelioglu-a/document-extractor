"""Local read-only review pane for dex-physical JSON, never the original PDF.
Navigate one page at a time, reconstruct the ordered SVG scene, zoom, and inspect
native glyph boxes or individual scene nodes. Generate offline HTML files
from the authoritative page records; no server or browser fetch is required.
index.html lists all pages; page-NNNNN.html contains each individual page.
Only the current page is embedded and parsed, never the entire document.
"""
from pathlib import Path
import json
from html import escape

HTML = '''<!doctype html><html><head><meta charset="utf-8"><title>DEX JSON browser</title>
<style>body{margin:0;font:15px Arial;background:#ddd}header{padding:10px;background:#fff;display:flex;gap:8px;align-items:center}main{display:flex;height:calc(100vh - 55px)}#view{flex:1;overflow:auto;padding:16px}#paper{background:white;width:max-content}#paper svg{display:block}aside{width:32%;overflow:auto;background:white;padding:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere}button,select,input{font:inherit}#doc{max-width:40%}</style></head>
<body><header><strong id="doc"></strong><a id="prev">Previous</a><a id="index" href="index.html">Index</a><input id="page" type="number" min="1" value="1" style="width:65px"><span id="total"></span><a id="next">Next</a><label>Zoom <input id="zoom" type="range" min="25" max="250" value="100"></label><label><input id="boxes" type="checkbox">Glyph boxes</label></header><main><div id="view"><div id="paper"></div></div><aside><b>Physical properties</b><pre id="info"></pre></aside></main>
<script type="application/json" id="payload">__PAYLOAD__</script>
<script>
const $=id=>document.getElementById(id), ns='http://www.w3.org/2000/svg';let data,p;
let glyphById, useById;
function show(v){$('info').textContent=JSON.stringify(v,null,2)}
// These links inspect the extractor's evidence; the SVG renderer is unchanged.
function inspectGlyph(g){show({glyph:g,visual:useById.get(g.visual_id)||null})}
function inspectNode(n){const u=useById.get(n.id);if(u){show({visual:u,glyph:glyphById.get(u.glyph_id_ref)||null})}else show({id:n.id,tag:n.tag,attributes:n.attributes})}
// Recreate only passive SVG nodes; never execute embedded document content.
const allowed=new Set('svg defs g path use image clipPath mask rect circle ellipse line polyline polygon linearGradient radialGradient stop pattern symbol text tspan'.split(' '));
function build(n){let tag=n.tag.split('}').pop();if(!allowed.has(tag))return document.createElementNS(ns,'g');let e=document.createElementNS(ns,tag);for(let [k,v] of Object.entries(n.attributes)){let name=k.split('}').pop();if(/^on/i.test(name)||name==='style')continue;if(name==='href'&&!/^#|^data:image\\/(png|jpeg|gif|webp);base64,/i.test(v))continue;if(/url\\(/i.test(v)&&!/^(url\\(#[\\w.-]+\\))$/.test(v))continue;if(k.startsWith('{http://www.w3.org/1999/xlink}'))e.setAttributeNS('http://www.w3.org/1999/xlink','xlink:'+name,v);else if(!k.startsWith('{'))e.setAttribute(k,v)}if(n.text)e.textContent=n.text;for(let c of n.children)e.append(build(c));e.addEventListener('click',ev=>{ev.stopPropagation();inspectNode(n)});return e}
function render(){if(!data)return;let i=p.number;$('page').value=i;let svg=build(p.scene);svg.setAttribute('width',p.width*$('zoom').value/100);svg.setAttribute('height',p.height*$('zoom').value/100);if($('boxes').checked){let g=document.createElementNS(ns,'g');g.setAttribute('transform','matrix('+p.rotation_matrix.join(' ')+')');for(let x of p.glyphs){let r=document.createElementNS(ns,'rect'),b=x.bbox;for(let [k,v] of Object.entries({x:b[0],y:b[1],width:b[2]-b[0],height:b[3]-b[1],fill:'transparent',stroke:'#1683d8','stroke-width':0.3}))r.setAttribute(k,v);r.onclick=ev=>{ev.stopPropagation();inspectGlyph(x)};g.append(r)}svg.append(g)}$('paper').replaceChildren(svg);show({source:data.source,page:i,rotation:p.rotation,glyphs:p.glyphs.length,operations:p.operations.length,associated:p.glyphs.filter(g=>g.association==='matched').length,identified:p.glyphs.filter(g=>g.unicode_source==='Document').length})}
// Navigate by ordinary local HTML links, avoiding file:// fetch restrictions.
// Carry view settings in the URL, so only the selected page is loaded.
function pageURL(n){return 'page-'+String(n).padStart(5,'0')+'.html?zoom='+$('zoom').value+'&boxes='+Number($('boxes').checked)}
function links(){for(const [id,n] of [['prev',p.number-1],['next',p.number+1]]){if(n>=1&&n<=data.count)$(id).href=pageURL(n);else $(id).removeAttribute('href')}}
function navigate(n){location.href=pageURL(Math.max(1,Math.min(data.count,Math.trunc(Number(n)||p.number))))}
$('page').onchange=()=>navigate($('page').value);$('zoom').oninput=$('boxes').onchange=()=>{render();links()};
try{data=JSON.parse($('payload').textContent);p=data.page;glyphById=new Map(p.glyphs.map(g=>[g.id,g]));useById=new Map((p.glyph_uses||[]).map(u=>[u.scene_id,u]));const q=new URLSearchParams(location.search);if(q.has('zoom'))$('zoom').value=q.get('zoom');$('boxes').checked=q.get('boxes')==='1';$('doc').textContent=data.source;$('total').textContent='/ '+data.count;$('page').max=data.count;links();render()}catch(e){show(String(e))}
</script></body></html>'''


def document_directory(output, source):
    """Preserve relative source directories and remove the PDF extension."""
    return Path(output) / Path(source).with_suffix('')


def write_review(path, source, page, count, encoder=None):
    """Write one offline review page from its authoritative physical record.

    path is the document JSON path; source is its relative PDF name.
    page is the physical page record, count the document page count, and
    encoder the optional MuPDF serializer used by the physical JSON writer.
    Every page uses its one-based number; index.html lists all pages.
    """
    payload = json.dumps(dict(source=source, page=page, count=count),
                         ensure_ascii=False, default=encoder, allow_nan=False)
    # Escape markup delimiters to prevent embedded JSON closing the script tag.
    payload = payload.replace('<', r'\u003c')
    # Write the lightweight page index once per document, with ordinary links.
    if page['number'] == 1:
        title = escape(source)
        links = ''.join(f'<li><a href="page-{n:05d}.html">Page {n}</a></li>'
                        for n in range(1, count + 1))
        path.with_name('index.html').write_text(
            f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>'
            f'</head><body><h1>{title}</h1><ol style="list-style:none;padding:0">{links}</ol></body></html>',
            encoding='utf-8')
    name = f"page-{page['number']:05d}.html"
    # Directly overwrite the requested page, without temporary files or renames.
    path.with_name(name).write_text(HTML.replace('__PAYLOAD__', payload), encoding='utf-8')


def browse(output):
    """Refresh individual reviews, migrating older output without overwriting JSON."""
    root = Path(output).resolve()
    if not root.is_dir():
        raise ValueError('Output directory does not exist')
    paths = sorted(set(root.rglob('*.physical.json')) | set(root.rglob('physical.json')))
    for path in paths:
        if root not in path.resolve().parents:
            continue
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('format') != 'dex-physical':
            raise ValueError(f'Not physical JSON: {path}')
        target = document_directory(root, data['source']) / 'physical.json'
        if root not in target.resolve().parents:
            raise ValueError(f'Unsafe source path: {data["source"]}')
        if path != target:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ValueError(f'Cannot move {path}: {target} already exists')
            path.rename(target)
        for page in data['pages']:
            write_review(target, data['source'], page, len(data['pages']))
    return 0
