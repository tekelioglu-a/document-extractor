"""Represent committed grammar nodes without doing recognition."""
import json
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
