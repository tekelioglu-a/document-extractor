"""Apply explicit line corrections after parsing; never recognise physical ink.

A journal and the uncorrected tree of each edited sheet live in the existing
document-local corrections.json. The published layout contains effective semantic content.
"""
from copy import deepcopy
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET


from emitter import atomic_json, mathml, migrate_regions, revision_matches
from geometry import bounds

import glyph_catalogue as catalogue
MATH_NS = 'http://www.w3.org/1998/Math/MathML'
MATH_LEAVES = {'mi', 'mn', 'mo', 'mtext', 'mspace', 'none', 'mprescripts'}
MATH_ARITY = {'msub': 2, 'msup': 2, 'msubsup': 3, 'mover': 2, 'munder': 2,
              'munderover': 3, 'mfrac': 2, 'mroot': 2}
MATH_GROUPS = {'mrow', 'msqrt', 'mmultiscripts', 'mtable', 'mtr', 'mtd'}
MATH_ATTRIBUTES = {'stretchy', 'largeop', 'movablelimits', 'fence', 'separator', 'mathvariant','columnalign','rowalign','columnlines','rowlines'}


def ids(nodes):
    return sorted(k for n in nodes for c in catalogue.walk(n) for k in c.get('objects', []))


def lines(paragraph):
    """LINE is a review unit, not a new grammar production."""
    result = [[]]
    for child in paragraph['children']:
        if child['type'] == 'line_break':
            result.append([])
        else:
            result[-1].append(child)
    return [r for r in result if r]


def candidates(sheet):
    for p in catalogue.walk(sheet):
        if p['type'] in ('paragraph', 'heading'):
            for line in lines(p):
                if ids(line):
                    yield p, line


def line_key(line):
    return catalogue.digest(ids(line))


def editor_value(line):
    return ''.join((' ' if i and not n.get('join_previous') else '') +
                   (n['mathml'] if n['type'] == 'mathml_expression' else n.get('value', '')) for i,n in enumerate(line))


def math_node(e):
    """Read explicitly supplied Presentation MathML; no geometric inference."""
    tag = e.tag.removeprefix('{'+MATH_NS+'}')
    if tag not in MATH_LEAVES | MATH_ARITY.keys() | MATH_GROUPS or set(e.attrib)-MATH_ATTRIBUTES:
        raise ValueError('Unsupported MathML element or attribute: '+tag)
    children = [math_node(c) for c in e]
    if ((tag in MATH_LEAVES and children) or
        (tag in MATH_ARITY and len(children)!=MATH_ARITY[tag]) or
        (tag in MATH_GROUPS-{'mtd'} and not children) or
        (children and ((e.text or '').strip() or any((c.tail or '').strip() for c in e)))):
        raise ValueError('Invalid MathML children: '+tag)
    types = [c['type'] for c in children]
    if (tag == 'mtable' and any(t!='mtr' for t in types) or
        tag == 'mtr' and any(t!='mtd' for t in types)):
        raise ValueError('Invalid mathematical table structure')
    if tag == 'mmultiscripts':
        slots=types[1:]
        groups=[slots]
        if 'mprescripts' in slots:
            split=slots.index('mprescripts')
            groups=[slots[:split],slots[split+1:]]
        if slots.count('mprescripts')>1 or any(len(group)%2 for group in groups):
            raise ValueError('Invalid multiscript slots')
    result = dict(type=tag, children=children)
    if e.attrib:
        result['attributes'] = dict(e.attrib)
    if tag in MATH_LEAVES and e.text:
        result['value'] = e.text
    return result


def replacement(line, value, heading=False):
    """Keep exact line provenance; unchanged formula subtrees retain their IDs."""
    if value is None:
        return []
    if not isinstance(value,str) or not value.strip() or any(c in value for c in '\r\n\x00'):
        raise ValueError('Enter one nonempty line, or use Delete')
    if value == editor_value(line):
        return deepcopy(line)
    parts = re.split(r'(<math(?:\s[^>]*)?>.*?</math\s*>)', value, flags=re.S)
    result = []
    reusable = list(line)
    for part in parts:
        if not part.strip():
            continue
        part = part.strip()
        if re.search(r'</?math(?:\s|>)',part):
            if heading:
                raise ValueError('Maths expressions are not allowed in headings')
            if '<!' in part or '<?' in part:
                raise ValueError('Only Presentation MathML elements are allowed')
            try:
                root = ET.fromstring(part)
            except ET.ParseError as error:
                raise ValueError('Invalid MathML: '+str(error)) from error
            if root.tag not in ('math','{'+MATH_NS+'}math') or root.attrib or not len(root) or (root.text or '').strip() or any((c.tail or '').strip() for c in root):
                raise ValueError('MathML needs a math element containing a formula')
            try:
                children = [math_node(c) for c in root]
            except RecursionError as error:
                raise ValueError('MathML nesting exceeds the supported recursion depth') from error
            tree=children[0] if len(children)==1 else dict(type='mrow',children=children)
            n=dict(type='mathml_expression',children=[tree],
                   mathml='<math xmlns="'+MATH_NS+'">'+ET.tostring(mathml(tree),encoding='unicode')+'</math>')
        else:
            n=dict(type='text',children=[],value=part)
        existing=next((c for c in reusable if editor_value([c])==part),None)
        if existing is not None and (existing['type']!='heading_number' or not result):
            reusable.remove(existing)
            n=deepcopy(existing)
        result.append(n)
    if not result:
        raise ValueError('Enter one nonempty line, or use Delete')
    # Source IDs no longer imply a character-by-character match after editing.
    # Attach the remaining evidence once, to a changed line component.
    remaining=sorted(set(ids(line))-set(ids(result)))
    changed=[n for n in result if not ids([n])]
    if remaining:
        target=(changed or result)[0]
        target['objects']=target.get('objects',[])+remaining
        target['bbox']=bounds(line)
    for n in changed:
        n['bbox']=bounds(line)
    return result


def active_edits(corrections):
    return {(r['sheet'],r['anchor']):r for r in corrections.get('line_edits',[]) if not r['undone']}


def apply_sheet(base, edits):
    """Replay only exact source-line matches; prune empty optional productions."""
    if not edits:
        return base,set()
    result=deepcopy(base)
    matched=set()
    original={p['number']:set(ids([p])) for p in base['children']}
    def visit(n):
        if n['type'] in ('paragraph','heading'):
            children=[]
            changed=False
            for line in lines(n):
                key=line_key(line)
                if key in edits:
                    try:
                        line=replacement(line,json.loads(edits[key]['value']),n['type']=='heading')
                    except ValueError:
                        pass  # Recognition changed; keep the correction pending.
                    else:
                        matched.add(key)
                        changed=True
                if line:
                    if children:
                        children.append(dict(type='line_break',children=[]))
                    children.extend(line)
            if not changed:
                return True
            n['children']=children
        else:
            n['children']=[c for c in n['children'] if visit(c)]
        kind=n['type']
        if kind in ('paragraph','heading','caption','table_title','list','footnote_section') and not n['children']:
            return False
        if kind in ('list_item','footnote') and len(n['children'])<2:
            return False
        if kind in ('paragraph','heading') and bounds(n['children']):
            n['bbox']=bounds(n['children'])
        return True
    visit(result)
    removed=set()
    removed_glyphs=set()
    for p in result['children']:
        dropped=original[p['number']]-set(ids([p]))
        glyphs={k for k in dropped if re.fullmatch(r'p\d+-g\d+',k)}
        p['unassigned']+=sorted(dropped)
        p['unassigned_glyphs']+=sorted(glyphs)
        removed.update(dropped);removed_glyphs.update(glyphs)
    result['unassigned']+=sorted(removed)
    result['unassigned_glyphs']+=sorted(removed_glyphs)
    return result, set(edits)-matched


def status(db, record, data):
    return dict(undo=bool(active_edits(catalogue.read_corrections(record))),
                conflicts=len(data.get('line_review_conflicts',[])))


def replay(db, record, data, refresh_base=False, only_sheet=None, corrections=None):
    """Apply to fresh parser output or the saved uncorrected sheet of an edit."""
    own=corrections is None
    if own:
        corrections=deepcopy(catalogue.read_corrections(record))
    edits=active_edits(corrections)
    known={r['sheet'] for r in corrections.get('line_edits',[])}
    if not known:
        return []
    bases=corrections.setdefault('line_bases',{})
    conflicts=[] if refresh_base else [c for c in data.get('line_review_conflicts',[]) if c['sheet']!=only_sheet]
    sheets=data['document']['children']
    for i,sheet in enumerate(sheets):
        if sheet['type']!='physical_page' or sheet['number'] not in known:
            continue
        number=sheet['number']
        if only_sheet is not None and number!=only_sheet:
            continue
        if refresh_base:
            base=sheet
            bases[str(number)]=dict(size=record['size'],stamp=record['stamp'],physical_sha256=data.get('physical_sha256'),tree=deepcopy(base))
        else:
            row=bases.get(str(number))
            if not row or row['size']!=record['size'] or (not revision_matches(dict(row,physical_stamp=row['stamp']),record)):
                raise ValueError('Missing current line-review base; run dex page-layout')
            base=migrate_regions(row['tree'])
        group={key:r for (page,key),r in edits.items() if page==number}
        sheets[i],missing=apply_sheet(base,group)
        conflicts.extend(dict(sheet=number,edit=group[k]['id']) for k in sorted(missing))
    present={s.get('number') for s in sheets if s['type']=='physical_page'}
    conflicts.extend(dict(sheet=number,edit=r['id']) for (number,key),r in edits.items()
                     if number not in present and (refresh_base or only_sheet==number))
    if conflicts:
        data['line_review_conflicts']=conflicts
    else:
        data.pop('line_review_conflicts',None)
    if own and refresh_base:
        catalogue.write_corrections(record,corrections)
    return conflicts


def save(db, record, data, body):
    """Single transaction in the caller; publish only validated semantic data."""
    from parser import validate
    from pdf2json import check_document
    corrections=deepcopy(catalogue.read_corrections(record))
    edits=corrections.setdefault('line_edits',[])
    bases=corrections.setdefault('line_bases',{})
    if body.get('action')=='undo':
        edit=next((r for r in reversed(edits) if not r['undone']),None)
        if not edit:
            raise ValueError('No line correction to undo')
        number=edit['sheet']
        edit['undone']=True
    elif body.get('action') in ('edit','delete'):
        number=body['sheet']
        expected=body['line']
        if not isinstance(expected,list) or not expected or not all(isinstance(n,dict) for n in expected):
            raise ValueError('Invalid line selection')
        sheet=next((s for s in data['document']['children'] if s.get('number')==number and s['type']=='physical_page'),None)
        if sheet is None:
            raise ValueError('Physical sheet not found')
        match=next(((p,r) for p,r in candidates(sheet) if r==expected),None)
        if not match:
            raise ValueError('Line changed; reopen the page before editing')
        p,line=match
        value=body['value'] if body['action']=='edit' else None
        if body['action']=='edit' and value is None:
            raise ValueError('Use Delete to remove a line')
        replacement(line,value,p['type']=='heading')
        bases.setdefault(str(number),dict(size=record['size'],stamp=record['stamp'],physical_sha256=data.get('physical_sha256'),tree=deepcopy(sheet)))
        edits.append(dict(id=1+max((r['id'] for r in edits),default=0),sheet=number,
                          anchor=line_key(line),value=json.dumps(value,ensure_ascii=False),undone=False))
    else:
        raise ValueError('Unknown line review action')
    replay(db,record,data,only_sheet=number,corrections=corrections)
    validate(data['document'])
    if stamp:=catalogue.line_digest(corrections):
        data['line_corrections_sha256']=stamp
    else:
        data.pop('line_corrections_sha256',None)
    check_document(record)
    catalogue.write_corrections(record,corrections)
    atomic_json(Path(record['path']).with_name('page-layout.json'),data)
    return dict(sheet=number,**status(db,record,data))
