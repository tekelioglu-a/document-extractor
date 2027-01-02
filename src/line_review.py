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
MATH_ATTRIBUTES = {'stretchy', 'largeop', 'movablelimits', 'fence', 'separator', 'mathvariant','columnalign','rowalign','columnlines','rowlines','rowspan','columnspan','width','minsize'}


## @brief Collect leaf physical IDs for a semantic line or group of nodes.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param nodes Ordered collection of semantic or scene nodes.
# @return Sorted list of physical occurrence identifiers owned by the supplied nodes.
def ids(nodes):
    return sorted(k for n in nodes for c in catalogue.walk(n) for k in c.get('objects', []))


## @brief LINE is a review unit, not a new grammar production.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param paragraph Semantic paragraph containing text, line break and maths children.
# @return List of resulting values in the order established by the implementation.
def lines(paragraph):
    """LINE is a review unit, not a new grammar production."""
    result = [[]]
    for child in paragraph['children']:
        if child['type'] == 'line_break':
            result.append([])
        else:
            result[-1].append(child)
    return [r for r in result if r]


## @brief Yield editable semantic lines with traceable physical ownership.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param sheet Physical sheet or its semantic node for the current operation.
# @return Yields the matching records in traversal order; does not return a materialized collection.
def candidates(sheet):
    for p in catalogue.walk(sheet):
        if p['type'] in ('paragraph', 'heading'):
            for line in lines(p):
                if ids(line):
                    yield p, line


## @brief Derive a stable correction key from the line's physical identities.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param line Ordered semantic or physical line records for the operation.
# @return Stable digest of the physical occurrence IDs comprising this line.
def line_key(line):
    return catalogue.digest(ids(line))


## @brief Serialize the editable text and embedded MathML of a semantic line.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param line Ordered semantic or physical line records for the operation.
# @return Editable textual form including serialized MathML expressions.
def editor_value(line):
    return ''.join((' ' if i and not n.get('join_previous') else '') +
                   (n['mathml'] if n['type'] == 'mathml_expression' else n.get('value', '')) for i,n in enumerate(line))


## @brief Read explicitly supplied Presentation MathML; no geometric inference.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param e XML element whose local tag, attributes and children are inspected.
# @return Validated semantic MathML node.
def math_node(e):
    """Read explicitly supplied Presentation MathML; no geometric inference."""
    tag = e.tag.removeprefix('{'+MATH_NS+'}')
    if tag not in MATH_LEAVES | MATH_ARITY.keys() | MATH_GROUPS or set(e.attrib)-MATH_ATTRIBUTES:
        raise ValueError('Unsupported MathML element or attribute: '+tag)
    # Manual MathML corrections must follow the same positive-span contract.
    for key in ('rowspan','columnspan'):
        if key in e.attrib and (tag!='mtd' or not re.fullmatch(r'[1-9][0-9]*',e.attrib[key])):
            raise ValueError('Invalid MathML cell span: '+key)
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


## @brief Keep exact line provenance; unchanged formula subtrees retain their IDs.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param line Ordered semantic or physical line records for the operation.
# @param value Input value to inspect, normalize, serialize or store.
# @param heading Whether the edited semantic line belongs to a heading.
# @return Validated replacement semantic nodes for the proposed edit.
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


## @brief Select correction journal entries still applicable to the current review.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param corrections Effective document-local correction journal.
# @return Mapping of the resulting fields.
def active_edits(corrections):
    return {(r['sheet'],r['anchor']):r for r in corrections.get('line_edits',[]) if not r['undone']}


## @brief Replay only exact source-line matches; prune empty optional productions.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param base Candidate base glyphs or base semantic node.
# @param edits Explicit saved semantic correction entries.
# @return Tuple of the computed values in the order established by the implementation.
def apply_sheet(base, edits):
    """Replay only exact source-line matches; prune empty optional productions."""
    if not edits:
        return base,set()
    result=deepcopy(base)
    matched=set()
    original={p['number']:set(ids([p])) for p in base['children']}
    ## @brief Traverse the current structure, carrying the caller's inherited context.
    # @details Apply explicit semantic edits without changing original physical ownership.
    # @param n Current tree node or local record under examination.
    # @return Boolean result of the stated condition.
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


## @brief Report whether the stored line edits and layout revision are current.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param db Open SQLite connection for the current catalogue operation.
# @param record Registered document, glyph or dependency record for this operation.
# @param data Structured request, response or persistent record for the operation.
# @return Current layout or correction status information.
def status(db, record, data):
    return dict(undo=bool(active_edits(catalogue.read_corrections(record))),
                conflicts=len(data.get('line_review_conflicts',[])))


## @brief Apply to fresh parser output or the saved uncorrected sheet of an edit.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param db Open SQLite connection for the current catalogue operation.
# @param record Registered document, glyph or dependency record for this operation.
# @param data Structured request, response or persistent record for the operation.
# @param refresh_base Whether to reset the stored uncorrected semantic layout before replay.
# @param only_sheet Optional physical sheet number restricting replay.
# @param corrections Effective document-local correction journal.
# @return Semantic layout with applicable explicit corrections replayed.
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


## @brief Single transaction in the caller; publish only validated semantic data.
# @details Apply explicit semantic edits without changing original physical ownership.
# @param db Open SQLite connection for the current catalogue operation.
# @param record Registered document, glyph or dependency record for this operation.
# @param data Structured request, response or persistent record for the operation.
# @param body Body-region recognition context.
# @return Result describing the persisted line correction request.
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
