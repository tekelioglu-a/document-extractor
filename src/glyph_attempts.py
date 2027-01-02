"""Rank and retry original glyph occurrences; decisions precede grammar parsing."""
from collections import Counter,defaultdict
from contextlib import ExitStack
from io import BytesIO

from math import isfinite,log
from functools import lru_cache
import time
import unicodedata
import base64
import pymupdf as pdf
from PIL import Image,ImageOps
from glyph_recognition import TesseractOCR,contextual_character
from layout_entities import coverage,centre_in

MAX_OCCURRENCES=3
# Conservative diagnostic threshold: contextual agreement supplies additional evidence,
# low-confidence guesses alone never qualify.
AGREEMENT_CONFIDENCE=45
HIGH_CONFIDENCE=85


## @brief Fingerprint a glyph image for stable recognition-attempt identity.
# @details Retain evidence identities so retries and acceptance decisions are reproducible.
# @param image Image evidence to inspect or process.
# @return Tuple of the computed values in the order established by the implementation.
def signature(image):
    from PIL import Image, ImageOps
    ink=ImageOps.invert(image.convert('L')).point(lambda p: 255 if p>=128 else 0)
    box=ink.getbbox()
    if not box:
        return None
    ink=ink.crop(box)
    w,h=ink.size
    if min(w,h)<2:
        return None
    # Keep aspect separately instead of equating stretched shapes.
    aspect=round(20*log(w/h))
    bits=ink.resize((24,24),Image.Resampling.LANCZOS).point(lambda p:255 if p>=128 else 0).convert('1').tobytes()
    return aspect,bits



## @brief Directly recover a single stencil mask. MuPDF's SVG renderer may paint a masked rectangle
#   solid; never use that as glyph evidence. Compare orientation with the original rendered ink, without
#   inventing it.
# @details Retain evidence identities so retries and acceptance decisions are reproducible.
# @param preview Glyph preview or image supplied for recognition.
# @param source_image Rendered source image from which the glyph crop is obtained.
# @return Isolated raster image derived from the input glyph or scene.
def bitmap_image(preview,source_image):
    """Directly recover a single stencil mask. MuPDF's SVG renderer may
    paint a masked rectangle solid; never use that as glyph evidence.
    Compare orientation with the original rendered ink, without inventing it.
    """
    root=preview['definitions'][0]
    children=root.get('children',[])
    masks=[n for n in children if n['tag'].endswith('}mask')]
    rects=[n for n in children if n['tag'].endswith('}rect')]
    if len(children)!=2 or len(masks)!=1 or len(rects)!=1:
        return None
    mask=masks[0];rect=rects[0]
    if rect['attributes'].get('mask')!='url(#'+mask['attributes'].get('id','')+')':
        return None
    images=mask.get('children',[])
    if len(images)!=1 or not images[0]['tag'].endswith('}image'):
        return None
    attrs=images[0]['attributes']
    href=attrs.get('{http://www.w3.org/1999/xlink}href','')
    if not href.startswith('data:image/png;base64,'):
        return None
    try:
        with Image.open(BytesIO(base64.b64decode(href.split(',',1)[1]))) as im:
            mask=im.convert('L')
        ink=ImageOps.invert(mask)
        target=signature(source_image)
        if not target:
            return None
        # Restrict this fallback to simple axis-aligned mask placements.
        a,b,c,d=preview['transform']
        if abs(b)+abs(c)>1e-8 or a==0 or d==0:
            return None
        candidates=[ink,ImageOps.flip(ink),ImageOps.mirror(ink),ImageOps.mirror(ImageOps.flip(ink))]
        ## @brief Assess the image geometry for representative glyph cropping.
        # @details Retain evidence identities so retries and acceptance decisions are reproducible.
        # @param im Image object under examination.
        # @return Distance or ranking score for selecting a representative occurrence.
        def distance(im):
            sig=signature(im)
            if not sig:
                return 1
            return (int.from_bytes(sig[1],'big')^int.from_bytes(target[1],'big')).bit_count()/576+abs(sig[0]-target[0])*.015
        best=min(candidates,key=distance)
        if distance(best)>.20:
            return None
        scale=96/max(best.size)
        resized=best.resize(tuple(max(1,round(v*scale)) for v in best.size),Image.Resampling.NEAREST)
        return ImageOps.expand(resized.convert('RGB'),border=16,fill='white')
    except (OSError,ValueError,KeyError,TypeError):
        return None


## @brief Render only the linked SVG definition, using the actual placement. Unsupported/masked SVG
#   rendering falls back to the original PDF crop.
# @details Retain evidence identities so retries and acceptance decisions are reproducible.
# @param preview Glyph preview or image supplied for recognition.
# @param use Native SVG glyph use record associated with a physical occurrence.
# @param box Bounding rectangle in the current displayed coordinate system.
# @param source_image Rendered source image from which the glyph crop is obtained.
# @return Encoded isolated glyph crop, or no usable crop.
def isolated_image(preview,use,box,source_image=None):
    """Render only the linked SVG definition, using the actual placement.
    Unsupported/masked SVG rendering falls back to the original PDF crop.
    """
    from xml.etree import ElementTree as ET
    if not preview or not use or not use.get('transform'):
        return None
    if any(n['tag'].endswith('}mask') for root in preview['definitions'] for n in root.get('children',[])):
        return bitmap_image(preview,source_image) if source_image is not None else None
    ## @brief Build the renderable representation of a scene element.
    # @details Retain evidence identities so retries and acceptance decisions are reproducible.
    # @param n Current tree node or local record under examination.
    # @return Renderable XML representation of the input scene element.
    def element(n):
        e=ET.Element(n['tag'],n['attributes'])
        e.text=n.get('text')
        for child in n.get('children',[]):
            e.append(element(child))
        return e
    ns='http://www.w3.org/2000/svg'
    ET.register_namespace('',ns)
    ET.register_namespace('xlink','http://www.w3.org/1999/xlink')
    scale=96/max(box.width,box.height)
    svg=ET.Element('{'+ns+'}svg',dict(width=str(max(1,round(box.width*scale))),
        height=str(max(1,round(box.height*scale))),viewBox=' '.join(map(str,[box.x0,box.y0,box.width,box.height]))))
    defs=ET.SubElement(svg,'{'+ns+'}defs')
    for d in preview['definitions']:
        defs.append(element(d))
    ET.SubElement(svg,'{'+ns+'}use',{'{http://www.w3.org/1999/xlink}href':'#'+preview['name'],
        'transform':'matrix('+ ' '.join(map(str,use['transform']))+')',
        'fill':preview.get('fill','#000000'),'stroke':preview.get('stroke','none')})
    try:
        with pdf.open('svg',ET.tostring(svg)) as doc:
            pix=doc[0].get_pixmap(colorspace=pdf.csRGB)
            image=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
            ink=ImageOps.invert(image.convert('L')).point(lambda p:255 if p>=128 else 0)
            b=ink.getbbox()
            if b and sum(ink.crop(b).histogram()[128:])/( (b[2]-b[0])*(b[3]-b[1]) )<.98:
                return ImageOps.expand(image,border=16,fill='white')
    except (RuntimeError,ValueError,TypeError):
        pass
    return None


## @brief Prioritize useful glyph occurrences so OCR sees representative context.
# @details Retain evidence identities so retries and acceptance decisions are reproducible.
# @param catalogue The active glyph catalogue module or records.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param reader Function or object used to read the physical page data.
# @param pending Unresolved glyph identities eligible for recognition.
# @return Representative occurrences ordered for the recognition attempt.
def rank_occurrences(catalogue,db,document,reader,pending):
    groups=defaultdict(list)
    offsets=catalogue.page_index(db,document)
    for offset in offsets:
        page=reader.read_page(document,offset)
        n=page['number']
        lines={ident:line for line in page.get('line_profiles',[]) for ident in line['glyph_ids']}
        glyphs={g['id']:g for g in page['glyphs']}
        byline=defaultdict(list)
        for gid,line in lines.items():
            g=glyphs.get(gid)
            if g and g.get('ink_bbox'):
                byline[line['id']].append(g)
        proposals=page.get('layout_proposals',[])
        prose=[q['bbox'] for q in proposals if q['label'] in ('text','paragraph_title','doc_title','reference_content','figure_title','footnote')]
        maths=[q['bbox'] for q in proposals if q['label'] in ('inline_formula','display_formula')]
        for g in page['glyphs']:
            identity=pending.get((n,g['id']))
            b=g.get('ink_bbox')
            if not identity or not b or g.get('type')==3 or not all(map(isfinite,b)) or b[2]<=b[0] or b[3]<=b[1]:
                continue
            line=lines.get(g['id'])
            # Overlap with other glyph ink, not advance boxes or white space.
            overlap=max((coverage(b,h['ink_bbox']) for h in byline.get((line or {}).get('id'),[]) if h['id']!=g['id']),default=0)
            math=any(centre_in(b,p) for p in maths)
            ordinary=bool(line and any(centre_in(b,p) for p in prose) and not math)
            score=(overlap<.15,ordinary,bool(line),-overlap,min(b[2]-b[0],b[3]-b[1]))
            item=dict(page=n,offset=offset,gid=g['id'],box=b,line=line,score=score,overlap=overlap,ordinary=ordinary,math=math)
            # Keep a bounded, diverse set across different lines. Same-line repetitions
            # may still supply cleaner ink but cannot crowd out all other contexts.
            bucket=groups[identity]
            key=(n,(line or {}).get('id',g['id']))
            old=next((x for x in bucket if x['context_key']==key),None)
            item['context_key']=key
            if old and old['score']>=score:
                continue
            if old:
                bucket.remove(old)
            bucket.append(item)
            bucket.sort(key=lambda x:x['score'],reverse=True)
            del bucket[MAX_OCCURRENCES:]
    return groups


## @brief Check agreement among recognition evidence before accepting a candidate label.
# @details Retain evidence identities so retries and acceptance decisions are reproducible.
# @param evidence Physical or recognition observations used to justify the candidate.
# @param context Contextual OCR evidence for the same physical target.
# @param prior Earlier evidence or label considered by the acceptance check.
# @param math Whether mathematical context is present.
# @return Accepted label when the supplied evidence agrees, otherwise no accepted result.
def agreed(evidence,context,prior,math=False):
    v=evidence['value'];confidence=evidence['confidence']
    if not v:
        return None
    # In formula regions text OCR's agreement is not independent of its
    # language bias: Latin/Greek lookalikes and prose dashes require visual
    # reference or additional mathematical recognition.
    if math and (any(unicodedata.category(c).startswith('L') for c in v) or any(c in '-–—' for c in v)):
        return None
    # An earlier confident contradictory observation is a reason to review,
    # unless a separate reference or another agreeing contextual observation resolves it.
    if any(p['value'] and p['value']!=v and p['confidence']>=75 for p in prior) and not any(
            p['value']==v and p['context']==v and p['confidence']>=45 for p in prior):
        return None
    if context==v and confidence>=AGREEMENT_CONFIDENCE:
        return v
    # Two distinct lines with the same OCR and context can rescue a low
    # confidence glyph. Do not count multiple renders of one occurrence.
    if context==v and confidence>=20 and any(p['value']==v and p['context']==v and p['confidence']>=20 for p in prior):
        return v
    # For text outside V4 prose, strong consistent isolated answers alone
    # remain insufficient when no reliable contextual or dictionary evidence.
    return None


## @brief Perform recognition using the currently enabled evidence sources and acceptance conditions.
# @details Retain evidence identities so retries and acceptance decisions are reproducible.
# @param catalogue The active glyph catalogue module or records.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param source Input document, source path or source metadata identifier.
# @param ocr Configured OCR client for the current recognition run.
# @param languages Configured OCR language selection.
# @param tesseract Whether the Tesseract recognizer is enabled, or its supplied client.
# @param diagnostics Whether detailed recognition diagnostics are enabled.
# @return Recognition statistics and evidence for the pending glyph identities.
def recognise(catalogue,db,document,source,ocr,languages,tesseract,diagnostics):
    tess=TesseractOCR(languages) if tesseract else None
    corrected=catalogue.read_corrections(document)['glyphs']
    rows=list(db.execute("""SELECT o.page,o.occurrence,o.glyph,o.visual FROM glyph_occurrences o
        JOIN glyph_document_labels g ON g.doc=o.doc AND g.glyph=o.glyph
        WHERE o.doc=? AND g.char IS NULL""",(document['id'],)))
    unknown={r['glyph'] for r in rows if 'char' not in corrected.get(r['glyph'],{})}
    pending={(r['page'],r['occurrence']):r['glyph'] for r in rows if r['glyph'] in unknown and r['visual'] is not None}
    result=dict(tesseract_available=bool(tess and tess.available),glm_available=False,
        tesseract_attempted_identities=0,glm_attempted_identities=0,tesseract_calls=0,tesseract_seconds=0,glm_calls=0,glm_seconds=0)
    reasons=Counter();details=[];t_attempt=set();o_attempt=set()
    start=(ocr.calls,ocr.seconds) if ocr else (0,0)
    if not unknown:
        return result
    if ocr is not None:
        ocr.begin_document()
        result['glm_available']=ocr.available
        if not ocr.available:
            reasons['glm_service_or_model_unavailable']+=len(unknown)
            result['glm_error']=ocr.last_error
    import pdf2json as reader
    groups=rank_occurrences(catalogue,db,document,reader,pending)
    reasons['no_visual_association']+=len(unknown-set(pending.values()))
    reasons['no_eligible_ink']+=len(set(pending.values())-groups.keys())
    with ExitStack() as stack:
        original=stack.enter_context(pdf.open(source))
        ## @brief Load the requested physical page and its occurrence geometry.
        # @details Retain evidence identities so retries and acceptance decisions are reproducible.
        # @param offset Byte position or coordinate offset in the current record.
        # @return Tuple of the computed values in the order established by the implementation.
        @lru_cache(maxsize=3)
        def page_data(offset):
            page=reader.read_page(document,offset)
            nodes={n['id']:n for n in catalogue.walk(page['scene'])}
            svg_ids={n['attributes']['id']:n for n in nodes.values() if n['attributes'].get('id')}
            uses={u['glyph_id_ref']:u for u in page['glyph_uses'] if u.get('glyph_id_ref')}
            return page,nodes,svg_ids,uses
        ## @brief Prepare the displayed source page for contextual OCR.
        # @details Retain evidence identities so retries and acceptance decisions are reproducible.
        # @param number Physical or logical page number as defined by the caller.
        # @return Rendered or prepared source image for the requested physical page.
        @lru_cache(maxsize=3)
        def display(number):
            return original[number-1].get_displaylist()
        ## @brief Build or recognize a contextual crop to reduce isolated-character ambiguity.
        # @details Retain evidence identities so retries and acceptance decisions are reproducible.
        # @param number Physical or logical page number as defined by the caller.
        # @param box Bounding rectangle in the current displayed coordinate system.
        # @return Tuple of the computed values in the order established by the implementation.
        @lru_cache(maxsize=512)
        def context(number,box):
            crop=pdf.Rect(box)&original[number-1].rect
            if crop.is_empty:
                return None
            zoom=min(6,1800/max(crop.width,1))
            cp=display(number).get_pixmap(matrix=pdf.Matrix(zoom,zoom),clip=crop,colorspace=pdf.csRGB)
            chars=tess.context(cp.tobytes('png'),cp.width,cp.height)
            return zoom,cp.x,cp.y,chars
        ## @brief Obtain recognition evidence for a single cropped glyph.
        # @details Retain evidence identities so retries and acceptance decisions are reproducible.
        # @param png Encoded PNG crop of the relevant glyph or region.
        # @return Single-glyph recognition label or evidence if available.
        @lru_cache(maxsize=512)
        def single(png):
            return tess.single_evidence(png)
        ## @brief Store the validated recognition attempt under its evidence identity.
        # @details Retain evidence identities so retries and acceptance decisions are reproducible.
        # @param key Stable field or record identifier.
        # @param value Input value to inspect, normalize, serialize or store.
        # @param status Recognition or document revision status.
        # @return None; effects are applied to the explicitly provided state or destination.
        def save(key,value,status):
            with db:
                db.execute('UPDATE glyph_document_labels SET char=?,status=? WHERE doc=? AND glyph=? AND char IS NULL',
                           (value,status,document['id'],key))
        for identity,items in groups.items():
            prior=[]; glm_votes=[]; value=None; status=None; rendered=[]
            for item in items:
                number=item['page'];box=pdf.Rect(item['box'])&original[number-1].rect
                if box.is_empty or min(box.width,box.height)<=0:
                    reasons['clipped_ink']+=1;continue
                if not (tess and tess.available or ocr and ocr.available):
                    reasons['no_available_method']+=1;break
                scale=96/max(box.width,box.height)
                pix=display(number).get_pixmap(matrix=pdf.Matrix(scale,scale),clip=box,colorspace=pdf.csRGB)
                image=ImageOps.expand(Image.frombytes('RGB',(pix.width,pix.height),pix.samples),border=16,fill='white')
                crop_kind='page'
                # Attempt isolated scene only for potentially contaminated ink;
                # preserve the validated original page crop for clean occurrences.
                if item['overlap']>=.15:
                    page,nodes,svg_ids,uses=page_data(tuple(item['offset']))
                    use=uses.get(item['gid'])
                    preview=catalogue.preview(use,nodes,svg_ids) if use else None
                    iso=isolated_image(preview,use,box,image)
                else:
                    iso=None
                if item['overlap']>=.15 and iso:
                    image=iso;crop_kind='isolated'
                png=BytesIO();image.save(png,format='PNG');png=png.getvalue()
                diagnostic=dict(identity=identity,page=number,glyph=item['gid'],crop=crop_kind,ordinary=item['ordinary'],overlap=round(item['overlap'],3),math=item['math'])
                if not value and tess and tess.available:
                    t_attempt.add(identity)
                    expected=None
                    if item['line']:
                        ctx=context(number,tuple(item['line']['bbox']))
                        if ctx:
                            z,x,y,chars=ctx
                            expected=contextual_character([box.x0*z-x,box.y0*z-y,box.x1*z-x,box.y1*z-y],chars)
                    ev=dict(single(png),context=expected)
                    diagnostic['tesseract']=ev
                    value=agreed(ev,expected,prior,item['math'])
                    if value:
                        status='Tesseract'
                    else:
                        reasons['tesseract_'+('error' if ev['error'] else 'no_candidate' if not ev['value'] else 'not_corroborated')]+=1
                    prior.append(ev)
                rendered.append((png,diagnostic))
                if diagnostics:
                    details.append(diagnostic)
                if value:
                    diagnostic['accepted']=status
                    break
            # Try GLM only after testing the eligible dictionary/Tesseract examples.
            if not value and ocr and ocr.available:
                seen=set()
                for png,entry in rendered:
                    if png in seen:
                        continue
                    seen.add(png)
                    o_attempt.add(identity)
                    v=ocr.recognise(png)
                    entry['glm']=dict(raw=ocr.last_raw,value=v,error=ocr.last_error)
                    if not v:
                        reasons['glm_no_accepted_candidate']+=1
                        if not ocr.available:
                            break
                        continue
                    conflict=any(p['value'] and p['confidence']>=HIGH_CONFIDENCE and p['value']!=v for p in prior)
                    corroborated=any(p['value']==v or p['context']==v for p in prior) or v in glm_votes
                    glm_votes.append(v)
                    if entry['math'] and v in '-–—':
                        reasons['glm_math_dash_ambiguous']+=1
                        continue
                    if (len(v)==1 and not conflict and entry['overlap']<.15) or corroborated and not conflict:
                        value=v;status='GLM-OCR';entry['accepted']=status;break
                    reasons['glm_not_corroborated']+=1
            if value:
                save(identity,value,status)
            else:
                reasons['unresolved_identity']+=1
    result.update(tesseract_attempted_identities=len(t_attempt),glm_attempted_identities=len(o_attempt),
        tesseract_single_cache_hits=single.cache_info().hits,
        tesseract_context_cache_hits=context.cache_info().hits,tesseract_calls=tess.calls if tess else 0,
        tesseract_seconds=tess.seconds if tess else 0,glm_calls=ocr.calls-start[0] if ocr else 0,
        glm_seconds=ocr.seconds-start[1] if ocr else 0,glm_available_at_end=bool(ocr and ocr.available),
        reasons=dict(reasons))
    if diagnostics:
        result['diagnostics']=details
    return result
