"""URI lexical recognition over physical glyph rows (RFC 3986 §§2–3, Appendix C).

No parser dependency. Candidates reference original occurrences; no glyph is
changed or removed. Printed URI boundaries require contextual evidence.
"""
import re
import unicodedata
from urllib.parse import urlsplit
from ipaddress import IPv6Address
from geometry import bounds, size

# RFC 3986 unreserved, sub-delims, pct-encoded and structural delimiters.
PCHAR = r"(?:[A-Za-z0-9._~!$&'()*+,;=:@-]|%[0-9A-Fa-f]{2})"
COMPONENT = re.compile(r'(?:' + PCHAR + r'|/)*\Z')
QUERY = re.compile(r'(?:' + PCHAR + r'|[/?])*\Z')
AUTHORITY = re.compile(r"(?:[A-Za-z0-9._~!$&'()*+,;=-]|%[0-9A-Fa-f]{2})+\Z")
USERINFO = re.compile(r"(?:[A-Za-z0-9._~!$&'()*+,;=:-]|%[0-9A-Fa-f]{2})*\Z")
START = re.compile(r"(?<![\w@./-])(?:https?://|ftp://|www\.|(?:doi:\s*)?10\.\d{4,9}(?:/|(?=$))|mailto:)", re.I)
DOI = re.compile(r'10\.\d{4,9}/.+\Z', re.I)
# Scan percent signs even if a physical wrap splits %HH.
CHAR = re.compile(r"[A-Za-z0-9._~!$&'()*+,;=:@%/?#\[\]–-]")
SCHEMES = {'http', 'https', 'ftp', 'mailto'}


## @brief Map only a printed URI’s typographical en dash to its ASCII hyphen.
# @details Preserve original physical glyphs and let the validated URI candidate carry corrected text and
#   destination.
# @param value Input value to inspect, normalize, serialize or store.
# @return Normalized candidate URL using the approved physical URI substitution.
def normalise_printed_url(value):
    """Map only a printed URI’s typographical en dash to its ASCII hyphen."""
    return value.replace("\u2013", "-")


## @brief Validate supported URI forms without DNS/network access or rewriting text.
# @details Preserve original physical glyphs and let the validated URI candidate carry corrected text and
#   destination.
# @param value Input value to inspect, normalize, serialize or store.
# @return Validated link destination or no valid destination.
def destination(value):
    """Validate supported URI forms without DNS/network access or rewriting text."""
    if not isinstance(value,str) or not value:
        return None
    if value.lower().startswith('doi:'):
        value = value[4:].lstrip()
    if DOI.fullmatch(value):
        value = 'https://doi.org/' + value
    elif value.lower().startswith('www.'):
        value = 'https://' + value
    try:
        u = urlsplit(value)
        if not value.isascii() or any(c.isspace() or ord(c)<32 or ord(c)==127 for c in value):
            return None
        if u.scheme.lower() not in SCHEMES or not COMPONENT.fullmatch(u.path) or not QUERY.fullmatch(u.query) or not QUERY.fullmatch(u.fragment):
            return None
        if u.scheme.lower()=='mailto':
            return value if not u.netloc and '@' in u.path else None
        if not u.netloc or not u.hostname:
            return None
        hostport=u.netloc.rsplit('@',1)[-1]
        if '@' in u.netloc and not USERINFO.fullmatch(u.netloc.rsplit('@',1)[0]):
            return None
        if hostport.startswith('['):
            host,sep,port=hostport[1:].partition(']')
            if not sep or (port and not re.fullmatch(r':\d*',port)):
                return None
            if not re.fullmatch(r"v[0-9a-f]+\.[A-Za-z0-9._~!$&'()*+,;=:-]+",host,re.I):
                IPv6Address(host)
        else:
            host,sep,port=hostport.partition(':')
            if not AUTHORITY.fullmatch(host) or (sep and not re.fullmatch(r'\d*',port)):
                return None
        return value
    except (ValueError, UnicodeError):
        return None


## @brief Create a character/physical-ID correspondence for URI recognition.
# @details Preserve original physical glyphs and let the validated URI candidate carry corrected text and
#   destination.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param row One row of physical glyphs or the zero-based row index where applicable.
# @param word_gap Callable that identifies inferred spaces between physical glyphs.
# @param glyph_value Callable that returns effective Unicode for each physical glyph.
# @return Tuple of the computed values in the order established by the implementation.
def row_chars(ctx,row,word_gap,glyph_value):
    chars=[]; refs=[]
    for i,g in enumerate(row):
        if i and word_gap(ctx,row[i-1],g):
            chars.append(' '); refs.append(None)
        for c in glyph_value(g):
            chars.append(c); refs.append(g['id'])
    return ''.join(chars),refs


## @brief Contextual punctuation, not a URI syntax restriction. Annotations win.
# @details Preserve original physical glyphs and let the validated URI candidate carry corrected text and
#   destination.
# @param value Input value to inspect, normalize, serialize or store.
# @return Candidate URI with trailing prose punctuation excluded where appropriate.
def trim_end(value):
    """Contextual punctuation, not a URI syntax restriction. Annotations win."""
    while value:
        if value[-1] in '.,;:!?':
            value=value[:-1]
        elif value.endswith(')') and value.count(')')>value.count('('):
            value=value[:-1]
        elif value.endswith(']') and value.count(']')>value.count('['):
            value=value[:-1]
        elif value.endswith("'") and value.count("'")%2:
            value=value[:-1]
        else:
            break
    return value


## @brief A line break alone is insufficient to annex the first prose word.
# @details Preserve original physical glyphs and let the validated URI candidate carry corrected text and
#   destination.
# @param value Input value to inspect, normalize, serialize or store.
# @param token Current lexical candidate or expected source token.
# @param at_edge Whether the printed URI fragment ends near the permitted column edge.
# @return Boolean result of the stated condition.
def continuation(value,token,at_edge):
    """A line break alone is insufficient to annex the first prose word."""
    if not token or START.match(token):
        return False
    if value.endswith(('/', '-', '%', '?', '#', '=', '&')) or token.startswith(('/', '?', '#', '&', '%')):
        return True
    if re.search(r'%[0-9A-Fa-f]$',value) and re.match(r'[0-9A-Fa-f]',token):
        return True
    # Mid-component wraps: require proximity to the column edge and a
    # URI-like continuation (or no syntactically complete destination yet).
    return at_edge and (not destination(value) or bool(re.search(r'[/._~%?=#&-]',token.rstrip('.,;:!?'))))


## @brief Build complete URI candidates within provisional physical paragraphs.
# @details Preserve original physical glyphs and let the validated URI candidate carry corrected text and
#   destination.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param columns Provisional physical columns with line and paragraph membership.
# @param lines Ordered line profiles or semantic lines.
# @param word_gap Callable that identifies inferred spaces between physical glyphs.
# @param glyph_value Callable that returns effective Unicode for each physical glyph.
# @return List of complete physical URI candidates with corrected destination and original glyph IDs.
def recognise(ctx,columns,lines,word_gap,glyph_value):
    """Build complete URI candidates within provisional physical paragraphs.

    Each candidate is a contiguous sequence of glyph IDs in reading order.
    Annotation destinations take precedence over ambiguous printed punctuation.
    """
    candidates=[]; used=set()
    by_line={q['id']:q for q in lines}
    links=[l for l in ctx.page.get('links',[]) if l.get('kind_name')=='uri' and
           destination(l.get('destination',{}).get('uri',''))]
    link_by_glyph={}
    for l in links:
        for k in l.get('anchor_objects',[]):
            link_by_glyph.setdefault(k,[]).append(l)
    groups=[]
    covered=set()
    for col in columns:
        for para in col['paragraphs']:
            rows=[[ctx.objects[k] for k in by_line[l]['glyph_ids']] for l in para.get('line_ids') or []]
            if rows:
                groups.append((rows,col['column_bbox'][2])); covered.update(g['id'] for r in rows for g in r)
    # Single-line recognition for physical lines excluded from body profiles
    # (e.g. page margins). Never stitch across unprofiled lines.
    from geometry import baseline_rows
    for row in baseline_rows([g for g in ctx.available('glyphs') if g['id'] not in covered],ctx.params['geometry']['baseline_tolerance']):
        groups.append(([row],bounds(row)[2]))
    for rows,right in groups:
        if not any(re.search(r'[:./]',glyph_value(g)) or g['id'] in link_by_glyph for r in rows for g in r):
            continue
        strings=[row_chars(ctx,r,word_gap,glyph_value) for r in rows]
        flat=[g for r in rows for g in r]; ids=[g['id'] for g in flat]
        index={k:i for i,k in enumerate(ids)}
        row_of={g['id']:i for i,r in enumerate(rows) for g in r}
        ## @brief Record a normalized URI candidate with the original physical IDs and annotation
        #   references.
        # @details Preserve original physical glyphs and let the validated URI candidate carry corrected
        #   text and destination.
        # @param value Input value to inspect, normalize, serialize or store.
        # @param href Validated clickable URI destination.
        # @param refs Original occurrence IDs or records supporting the candidate.
        # @param annotation_ids PDF link annotation identifiers associated with the URI.
        # @return None; effects are applied to the explicitly provided state or destination.
        def add(value,href,refs,annotation_ids=()):
            refs=list(dict.fromkeys(k for k in refs if k is not None))
            if not refs:
                return
            a,b=index[refs[0]],index[refs[-1]]
            if a>b:
                return
            # Whole glyphs only (including any physical wrap-space glyphs).
            if any(k not in refs and not glyph_value(ctx.objects[k]).isspace() for k in ids[a:b+1]):
                return
            span=set(ids[a:b+1])
            overlap=[c for c in candidates if set(c['glyph_ids'])&span] if used&span else []
            if overlap:
                if annotation_ids or not all(c['href']==href and set(c['glyph_ids'])<=set(ids[a:b+1]) for c in overlap):
                    return
                annotation_ids=sorted({k for c in overlap for k in c['link_ids']})
                for c in overlap:
                    candidates.remove(c);used.difference_update(c['glyph_ids'])
            refs=ids[a:b+1]
            used.update(refs)
            candidates.append(dict(value=value,href=href,glyph_ids=refs,link_ids=list(annotation_ids),
                                   source='annotation' if annotation_ids else 'printed'))
        # Annotated text: group contiguous occurrences with the SAME actual
        # destination, including adjacent annotation rectangles on a wrap.
        i=0
        while i<len(flat):
            ls=link_by_glyph.get(ids[i],[])
            if not ls:
                i+=1;continue
            l=ls[0]; href=l['destination']['uri']; j=i+1; refs={l['id']}
            while j<len(flat):
                matches=[q for q in link_by_glyph.get(ids[j],[]) if q['destination']['uri']==href]
                if not matches:
                    # Preserve inter-rectangle whitespace only when followed
                    # immediately by another anchor to the same destination.
                    if glyph_value(flat[j]).isspace() and j+1<len(flat) and any(q['destination']['uri']==href and (q['id'] in refs or row_of[ids[j+1]]!=row_of[ids[j-1]]) for q in link_by_glyph.get(ids[j+1],[])):
                        j+=1;continue
                    break
                refs.update(q['id'] for q in matches);j+=1
            from physical_profiles import plain
            # Trim only boundary whitespace of a text annotation. Keep the
            # original link record even when no meaningful label is present.
            a,b=i,j
            while a<b and glyph_value(flat[a]).isspace(): a+=1
            while b>a and glyph_value(flat[b-1]).isspace(): b-=1
            label=' '.join(plain(ctx,[g for g in flat[a:b] if row_of[g['id']]==r])
                           for r in dict.fromkeys(row_of[k] for k in ids[a:b]))
            compact=''.join(glyph_value(g) for g in flat[a:b] if not glyph_value(g).isspace())
            # A printed www label may point to an actual http annotation.
            # Check exact destination (apart from inferred scheme), keeping
            # the annotation authoritative; do not remove a genuine URL hyphen.
            clean=normalise_printed_url(compact)
            inferred=destination(clean)
            if inferred!=href and not (clean.lower().startswith('www.') and inferred and
                    urlsplit(inferred)._replace(scheme='')==urlsplit(href)._replace(scheme='')):
                trimmed=trim_end(clean)
                inferred=destination(trimmed)
                if inferred==href or (trimmed.lower().startswith('www.') and inferred and
                    urlsplit(inferred)._replace(scheme='')==urlsplit(href)._replace(scheme='')):
                    clean=trimmed
            if inferred==href or (clean.lower().startswith('www.') and inferred and
                    urlsplit(inferred)._replace(scheme='')==urlsplit(href)._replace(scheme='')):
                # Remove trailing contextual punctuation from ownership only
                # if it corresponds to entire glyphs; ordinary text owns it.
                remaining=len(compact)-len(clean)
                end=b
                while remaining and end>a and len(glyph_value(flat[end-1]))<=remaining:
                    remaining-=len(glyph_value(flat[end-1]));end-=1
                if not remaining:
                    label=clean;b=end
            elif len(refs)==1:
                # MuPDF's annotation text may supply word spaces omitted
                # from glyph traces. Trust it only when all letters agree.
                original=l.get('anchor_text','')
                if original and ''.join(original.split())==compact:
                    label=' '.join(original.split())
            if any(c.isalnum() for c in label):
                add(label,href,ids[a:b],sorted(refs))
            i=j
        for n,(s,refs) in enumerate(strings):
            for match in START.finditer(s):
                begin=match.start(); end=match.end()
                while end<len(s) and CHAR.fullmatch(s[end]):
                    end+=1
                value=normalise_printed_url(s[begin:end]); selected=refs[begin:end]
                # Leading doi: label can contain space; it is part of visible text.
                char_end=end; row_index=n
                while not strings[row_index][0][char_end:].strip() and row_index+1<len(rows):
                    nxt,nrefs=strings[row_index+1]; start=len(nxt)-len(nxt.lstrip())
                    stop=start
                    while stop<len(nxt) and CHAR.fullmatch(nxt[stop]):
                        stop+=1
                    token=normalise_printed_url(nxt[start:stop])
                    at_edge=right-bounds(rows[row_index])[2]<=2*size(rows[row_index])
                    if not continuation(value,token,at_edge):
                        break
                    value+=token;selected+=nrefs[start:stop];row_index+=1;char_end=stop
                # An adjacent non-ASCII letter/mark/dash is not a valid RFC
                # 3986 character. Do not emit a misleading valid prefix of
                # an invalid printed URI. The approved en-dash mapping above
                # is the only exception.
                remainder=strings[row_index][0][char_end:]
                if remainder and (unicodedata.category(remainder[0])[0] in 'LMN' or
                                  unicodedata.category(remainder[0])=='Pd' or remainder[0] in '{\\'):
                    continue
                cleaned=trim_end(value)
                href=destination(cleaned)
                if not href or not cleaned:
                    continue
                selected=selected[:len(cleaned)]
                # Reject partial multi-character glyphs at either endpoint.
                if begin and refs[begin] is not None and refs[begin]==refs[begin-1]:
                    continue
                last=selected[-1] if selected else None
                if last is not None and selected.count(last)!=len(glyph_value(ctx.objects[last])):
                    continue
                add(cleaned,href,selected)
    return candidates
