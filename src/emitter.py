"""Represent committed grammar nodes without doing recognition."""
import json
import hashlib
from math import ceil
import os
import tempfile
from pathlib import Path
from xml.etree.ElementTree import Element, tostring
from geometry import bounds


def node(kind, children=(), items=(), **attrs):
    children=list(c for c in children if c is not None)
    items=list(items)
    box=bounds(items+children)
    result=dict(type=kind,children=children,**attrs)
    if box is not None and 'bbox' not in result:
        result['bbox']=box
    if items:
        result['objects']=[i['id'] for i in items]
    return result


def mathml(tree):
    """Presentation MathML from grammar nodes (not a second parser)."""
    e=Element(tree['type'],tree.get('attributes',{}))
    if 'value' in tree:
        e.text=tree['value']
    for child in tree['children']:
        e.append(mathml(child))
    return e


def atomic_json(path,value):
    path=Path(path)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.'+path.name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(value,f,ensure_ascii=False,allow_nan=False,indent=2)
            f.write('\n')
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def elapsed(seconds):
    minutes, seconds = divmod(ceil(seconds), 60)
    return f'{minutes} min {seconds} sec'


def migrate_regions(tree):
    if tree.get('type')=='layout_region':
        tree['type']='region'
    for child in tree.get('children',[]):
        migrate_regions(child)
    return tree


def revision_matches(data,record):
    if data.get('physical_sha256'):
        from output_revision import physical_revision
        return data['physical_sha256']==physical_revision(record)
    return data.get('physical_stamp')==record['stamp']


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


def layout_digest(layout):
    return hashlib.sha256(json.dumps(layout,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
