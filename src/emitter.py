"""Represent committed grammar nodes without doing recognition."""
import json
import hashlib
from math import ceil
import os
import tempfile
from pathlib import Path
from xml.etree.ElementTree import Element, tostring
from geometry import bounds


## @brief Construct a semantic node with its grammatical children and explicitly owned physical IDs.
# @details Serialize recognized data rather than performing recognition again.
# @param kind Requested record, object or grammatical node type.
# @param children Ordered child nodes or child elements.
# @param items Physical records in the current inherited scope.
# @param attrs Additional explicitly supplied node attributes.
# @return Semantic node dictionary with children, bounds and explicitly owned object IDs.
def node(kind, children=(), items=(), **attrs):
    children=list(c for c in children if c is not None)
    items=list(items)
    # Include both locally owned physical items and child semantic
    # geometry so reviewers can trace the complete grammatical object.
    box=bounds(items+children)
    result=dict(type=kind,children=children,**attrs)
    if box is not None and 'bbox' not in result:
        result['bbox']=box
    if items:
        result['objects']=[i['id'] for i in items]
    return result


## @brief Presentation MathML from grammar nodes (not a second parser).
# @details Serialize recognized data rather than performing recognition again.
# @param tree Root of the semantic or scene tree to traverse.
# @return XML element representing the semantic Presentation MathML subtree.
def mathml(tree):
    """Presentation MathML from grammar nodes (not a second parser)."""
    e=Element(tree['type'],tree.get('attributes',{}))
    if 'value' in tree:
        e.text=tree['value']
    for child in tree['children']:
        e.append(mathml(child))
    return e


## @brief Write JSON through a sibling temporary file so a reader cannot observe half a JSON value.
# @details Serialize recognized data rather than performing recognition again.
# @param path File path or physical path record for the current operation.
# @param value Input value to inspect, normalize, serialize or store.
# @return None; effects are applied to the explicitly provided state or destination.
def atomic_json(path,value):
    path=Path(path)
    # A sibling temporary file keeps the rename on the same filesystem
    # and prevents publishing half of a JSON document.
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.'+path.name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(value,f,ensure_ascii=False,allow_nan=False,indent=2)
            f.write('\n')
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


## @brief Format elapsed seconds for the command-line progress report.
# @details Serialize recognized data rather than performing recognition again.
# @param seconds Elapsed processing duration in seconds.
# @return Human-readable minutes and seconds string.
def elapsed(seconds):
    minutes, seconds = divmod(ceil(seconds), 60)
    return f'{minutes} min {seconds} sec'


## @brief Read legacy region representations without asking the parser to reinterpret their content.
# @details Serialize recognized data rather than performing recognition again.
# @param tree Root of the semantic or scene tree to traverse.
# @return Layout tree with legacy region representation migrated.
def migrate_regions(tree):
    if tree.get('type')=='layout_region':
        tree['type']='region'
    for child in tree.get('children',[]):
        migrate_regions(child)
    return tree


## @brief Check whether an exported layout describes the exact registered physical revision.
# @details Serialize recognized data rather than performing recognition again.
# @param data Structured request, response or persistent record for the operation.
# @param record Registered document, glyph or dependency record for this operation.
# @return Boolean result of the stated condition.
def revision_matches(data,record):
    if data.get('physical_sha256'):
        from output_revision import physical_revision
        return data['physical_sha256']==physical_revision(record)
    return data.get('physical_stamp')==record['stamp']


## @brief Only return the saved tree matching the registered physical revision.
# @details Serialize recognized data rather than performing recognition again.
# @param record Registered document, glyph or dependency record for this operation.
# @return Matching layout record, or no current layout if the revision is stale.
def read_layout(record):
    """Only return the saved tree matching the registered physical revision."""
    try:
        data=json.loads(Path(record['path']).with_name('page-layout.json').read_text(encoding='utf-8'))
        if (isinstance(data,dict) and data.get('format')=='dex-page-layout' and data.get('source')==record['source']
                and data.get('physical_size')==record['size']
                and revision_matches(data,record)
                and isinstance(data.get('document'),dict) and isinstance(data['document'].get('children'),list)):
            migrate_regions(data['document'])
            return data
    except (ValueError,KeyError,TypeError,OSError):
        pass
    return {}


## @brief Hash semantic layout content for RAG freshness comparisons.
# @details Serialize recognized data rather than performing recognition again.
# @param layout Semantic page-layout dictionary associated with the physical revision.
# @return Stable SHA-256 digest of the layout content.
def layout_digest(layout):
    return hashlib.sha256(json.dumps(layout,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
