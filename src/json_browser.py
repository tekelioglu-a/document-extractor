"""Local read-only review pane for dex-physical JSON, never the original PDF.
Select a document/page, reconstruct the ordered SVG scene, zoom, and inspect
native glyph boxes or individual scene nodes. Generate offline HTML files
from the authoritative JSON; no server or browser fetch is required.
"""
from pathlib import Path
import json

HTML = '''<!doctype html><html><head><meta charset="utf-8"><title>DEX JSON browser</title>
<style>body{margin:0;font:15px Arial;background:#ddd}header{padding:10px;background:#fff;display:flex;gap:8px;align-items:center}main{display:flex;height:calc(100vh - 55px)}#view{flex:1;overflow:auto;padding:16px}#paper{background:white;width:max-content}#paper svg{display:block}aside{width:32%;overflow:auto;background:white;padding:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere}button,select,input{font:inherit}#doc{max-width:40%}</style></head>
<body><header><strong id="doc"></strong><button id="prev">Previous</button><input id="page" type="number" min="1" value="1" style="width:65px"><span id="total"></span><button id="next">Next</button><label>Zoom <input id="zoom" type="range" min="25" max="250" value="100"></label><label><input id="boxes" type="checkbox">Glyph boxes</label></header><main><div id="view"><div id="paper"></div></div><aside><b>Physical properties</b><pre id="info"></pre></aside></main>
<script type="application/json" id="payload">__PAYLOAD__</script>
<script>
const $=id=>document.getElementById(id), ns='http://www.w3.org/2000/svg';let data,p;
function show(v){$('info').textContent=JSON.stringify(v,null,2)}
// Recreate only passive SVG nodes; never execute embedded document content.
const allowed=new Set('svg defs g path use image clipPath mask rect circle ellipse line polyline polygon linearGradient radialGradient stop pattern symbol text tspan'.split(' '));
function build(n){let tag=n.tag.split('}').pop();if(!allowed.has(tag))return document.createElementNS(ns,'g');let e=document.createElementNS(ns,tag);for(let [k,v] of Object.entries(n.attributes)){let name=k.split('}').pop();if(/^on/i.test(name)||name==='style')continue;if(name==='href'&&!/^#|^data:image\\/(png|jpeg|gif|webp);base64,/i.test(v))continue;if(/url\\(/i.test(v)&&!/^(url\\(#[\\w.-]+\\))$/.test(v))continue;if(k.startsWith('{http://www.w3.org/1999/xlink}'))e.setAttributeNS('http://www.w3.org/1999/xlink','xlink:'+name,v);else if(!k.startsWith('{'))e.setAttribute(k,v)}if(n.text)e.textContent=n.text;for(let c of n.children)e.append(build(c));e.addEventListener('click',ev=>{ev.stopPropagation();show({id:n.id,tag:n.tag,attributes:n.attributes})});return e}
function render(){if(!data)return;let i=Math.max(1,Math.min(data.pages.length,Number($('page').value)||1));$('page').value=i;p=data.pages[i-1];let svg=build(p.scene);svg.setAttribute('width',p.width*$('zoom').value/100);svg.setAttribute('height',p.height*$('zoom').value/100);if($('boxes').checked){let g=document.createElementNS(ns,'g');g.setAttribute('transform','matrix('+p.rotation_matrix.join(' ')+')');for(let x of p.glyphs){let r=document.createElementNS(ns,'rect'),b=x.bbox;for(let [k,v] of Object.entries({x:b[0],y:b[1],width:b[2]-b[0],height:b[3]-b[1],fill:'transparent',stroke:'#1683d8','stroke-width':0.3}))r.setAttribute(k,v);r.onclick=ev=>{ev.stopPropagation();show(x)};g.append(r)}svg.append(g)}$('paper').replaceChildren(svg);show({source:data.source,page:i,rotation:p.rotation,glyphs:p.glyphs.length,operations:p.operations.length})}
// Load the embedded copy of the physical JSON, avoiding file:// fetch restrictions.
$('page').onchange=render;$('zoom').oninput=render;$('boxes').onchange=render;$('prev').onclick=()=>{$('page').value=Number($('page').value)-1;render()};$('next').onclick=()=>{$('page').value=Number($('page').value)+1;render()};
try{data=JSON.parse($('payload').textContent);$('doc').textContent=data.source;$('total').textContent='/ '+data.pages.length;render()}catch(e){show(String(e))}
</script></body></html>'''


def document_directory(output, source):
    """Preserve relative source directories and remove the PDF extension."""
    return Path(output) / Path(source).with_suffix('')


def write_review(path):
    """Generate a self-contained review beside the authoritative physical JSON."""
    raw = path.read_text(encoding='utf-8')
    data = json.loads(raw)
    if data.get('format') != 'dex-physical':
        raise ValueError(f'Not physical JSON: {path}')
    # Escape markup delimiters to prevent embedded JSON closing the script tag.
    payload = raw.replace('<', r'\u003c')
    # Create or overwrite the final HTML without renaming temporary files.
    path.with_name('index.html').write_text(HTML.replace('__PAYLOAD__', payload), encoding='utf-8')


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
        write_review(target)
    return 0
