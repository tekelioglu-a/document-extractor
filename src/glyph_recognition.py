"""Conservative reference outlines and targeted, language-aware local OCR."""
from contextlib import closing
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import hashlib
import base64
import json
import shutil
import subprocess
import time
import unicodedata

REFERENCE_INDEX="""
CREATE TABLE IF NOT EXISTS reference_outline_index(
 units INTEGER NOT NULL, digest TEXT NOT NULL, outline TEXT NOT NULL,
 codepoint INTEGER NOT NULL, fingerprint TEXT NOT NULL, face_index INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS reference_outline_lookup ON reference_outline_index(units,digest);
CREATE TABLE IF NOT EXISTS reference_outline_faces(
 fingerprint TEXT NOT NULL, face_index INTEGER NOT NULL, PRIMARY KEY(fingerprint,face_index));
"""


## @brief Reconstruct exact integer font-unit commands from serialized SVG.
# @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
# @param path File path or physical path record for the current operation.
# @param scale Local font-size or geometric normalization scale.
# @return Normalized vector outline suitable for dictionary matching.
def canonical_outline(path,scale=1):
    """Reconstruct exact integer font-unit commands from serialized SVG.

    Accept only coordinates within the SVG writer's rounding error of an
    integer unit; compare the complete command stream, not just a digest.
    Unsupported fractional or transformed outlines are not guessed.
    """
    from fontTools.pens.recordingPen import RecordingPen
    from fontTools.svgLib.path import parse_path
    if not path:
        return None
    pen=RecordingPen()
    try:
        parse_path(path,pen)
        commands=[]
        for op,points in pen.value:
            coords=[]
            for point in points:
                if point is None:
                    return None
                raw=[v*scale for v in point]
                values=raw if scale==1 else [round(v*2)/2 for v in raw]
                if scale!=1 and any(abs(v-k)>scale*1e-7 for v,k in zip(raw,values)):
                    return None
                coords.append([int(v) if v==int(v) else v for v in values])
            commands.append([op,coords])
        return json.dumps(commands,separators=(',',':')) if len(commands)>2 else None
    except (ValueError,TypeError,IndexError,AssertionError,OverflowError):
        return None


## @brief Calculate a stable digest for the supplied identity or outline.
# @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
# @param outline Native outline command sequence for the glyph.
# @return Stable digest of the supplied identity value.
def digest(outline):
    return hashlib.sha256(outline.encode()).hexdigest()


## @brief Incremental derived index; original font inventory is preserved.
# @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
# @param db Open SQLite connection for the current catalogue operation.
# @return None; effects are applied to the explicitly provided state or destination.
def index_reference(db):
    """Incremental derived index; original font inventory is preserved."""
    db.executescript(REFERENCE_INDEX)
    for fingerprint,face,units in db.execute("""SELECT fingerprint,face_index,units_per_em
            FROM reference_faces WHERE NOT EXISTS(SELECT 1 FROM reference_outline_faces i
            WHERE i.fingerprint=reference_faces.fingerprint AND i.face_index=reference_faces.face_index)""").fetchall():
        if not units or units<=0:
            continue
        with db:
            for cp,path in db.execute("""SELECT codepoint,outline FROM reference_glyphs
                 WHERE fingerprint=? AND face_index=? AND codepoint IS NOT NULL""",(fingerprint,face)):
                outline=canonical_outline(path)
                if outline:
                    db.execute('INSERT INTO reference_outline_index VALUES(?,?,?,?,?,?)',
                               (units,digest(outline),outline,cp,fingerprint,face))
            db.execute('INSERT INTO reference_outline_faces VALUES(?,?)',(fingerprint,face))


class ReferenceMatcher:
    ## @brief Initialize the recognizer from the supplied catalogue or OCR language configuration.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param db Open SQLite connection for the current catalogue operation.
    # @return None; effects are applied to the explicitly provided state or destination.
    def __init__(self,db):
        self.db=db
        index_reference(db)
        self.units=[r[0] for r in db.execute('SELECT DISTINCT units FROM reference_outline_index')]

    ## @brief Match a normalized vector outline against eligible reference outlines.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param path File path or physical path record for the current operation.
    # @return Reference dictionary label when the vector evidence is sufficient, otherwise no match.
    @lru_cache(maxsize=4096)
    def match_path(self,path):
        matches=set()
        for units in self.units:
            outline=canonical_outline(path,units)
            if outline:
                matches.update(r[0] for r in self.db.execute(
                    'SELECT codepoint FROM reference_outline_index WHERE units=? AND digest=? AND outline=?',
                    (units,digest(outline),outline)))
        if len(matches)==1:
            c=chr(next(iter(matches)))
            if not c.isspace() and unicodedata.category(c) not in ('Cc','Cs','Co','Cn'):
                return c
        return None

    ## @brief Search the dictionary using font outline identity and units, not raster similarity.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param path File path or physical path record for the current operation.
    # @param units Font outline units per em, used for normalization.
    # @param fingerprint Optional stable font program identity.
    # @param gid Native glyph index within the font.
    # @return Reference outline match result.
    def match_font_outline(self,path,units,fingerprint=None,gid=None):
        outline=canonical_outline(path)
        if outline is None:
            return None
        # If the actual embedded program is byte-for-byte the imported
        # program, glyph ID is independent evidence. Conflicting cmap
        # entries for that same glyph remain ambiguous.
        if fingerprint is not None and gid is not None:
            exact=[(cp,p) for cp,p in self.db.execute(
                'SELECT codepoint,outline FROM reference_glyphs WHERE fingerprint=? AND glyph_id=? AND codepoint IS NOT NULL',
                (fingerprint,gid)) if canonical_outline(p)==outline]
            matches={cp for cp,_ in exact}
        else:
            matches=set()
        if not matches:
            matches={r[0] for r in self.db.execute(
                'SELECT codepoint FROM reference_outline_index WHERE units=? AND digest=? AND outline=?',
                (units,digest(outline),outline))}
        if len(matches)==1:
            c=chr(next(iter(matches)))
            if not c.isspace() and unicodedata.category(c) not in ('Cc','Cs','Co','Cn'):
                return c
        return None

    ## @brief Recover a label from the supplied preview when supported by the recognition path.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param preview Glyph preview or image supplied for recognition.
    # @return Preview-based match result or no match.
    def match_preview(self,preview):
        roots=preview.get('definitions',[])
        if len(roots)!=1:
            return None
        n=roots[0]; a=n['attributes']
        if n['tag'].split('}')[-1]=='path' and not n['children'] and not any(k in a for k in ('transform','mask','clip-path')):
            return self.match_path(a.get('d',''))
        return None


## @brief Exact vector matching; embedded font outlines avoid renderer hinting.
# @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
# @param catalogue The active glyph catalogue module or records.
# @param db Open SQLite connection for the current catalogue operation.
# @param document Selected document or registered document record.
# @param database Path of the persistent glyph reference database.
# @param stats Mutable recognition statistics and diagnostic counters.
# @return Reference match evidence or no accepted match.
def reference_recognition(catalogue,db,document,database,stats=None):
    """Exact vector matching; embedded font outlines avoid renderer hinting."""

    from fontTools.ttLib import TTFont
    from fontTools.pens.svgPathPen import SVGPathPen
    corrections=catalogue.read_corrections(document)['glyphs']
    with closing(catalogue.connect(database)) as reference:
        pending={r[0]:json.loads(r[1]) for r in db.execute("""SELECT g.id,g.preview
             FROM document_glyphs g JOIN glyph_document_labels l ON l.glyph=g.id
             WHERE l.doc=? AND l.char IS NULL AND g.preview IS NOT NULL""",(document['id'],))
                 if 'char' not in corrections.get(r[0],{})}
        if stats is not None:
            stats["eligible_identities"]=len(pending)
        if not pending:
            return 0
        matcher=ReferenceMatcher(reference)
        if not matcher.units:
            return 0
        import pdf2json as reader
        header,offsets=reader.physical_header(Path(document['path']),catalogue.page_index(db,document))
        fonts={}; names={}
        for xref,entry in header.get('fonts',{}).items():
            data=entry.get('extracted')
            if not data or not isinstance(data[-1],dict) or not data[-1].get('base64'):
                continue
            try:
                program=base64.b64decode(data[-1]['base64'])
                font=TTFont(BytesIO(program),lazy=False)
                units=font['head'].unitsPerEm
                ps=font['name'].getDebugName(6)
                fonts[int(xref)]=(font,units,hashlib.sha256(program).hexdigest())
                if ps:
                    names.setdefault(ps,[]).append(int(xref))
            except Exception:
                # Unsupported Type 1/CFF/bitmap resource: use only exact SVG
                # evidence, or leave unresolved, never infer a mapping.
                continue
        values={}; attempted=set()
        try:
            for offset in offsets:
                page=reader.read_page(document,offset)
                identities={r[0]:r[1] for r in db.execute(
                    'SELECT occurrence,glyph FROM glyph_occurrences WHERE doc=? AND page=?',
                    (document['id'],page['number']))}
                for g in page['glyphs']:
                    key=identities.get(g['id'])
                    if key not in pending or key in values or g.get('association')!='matched':
                        continue
                    attempted.add(key)
                    xref=g.get('font_xref')
                    if xref is None and len(names.get(g.get('font'),[]))==1:
                        xref=names[g['font']][0]
                    value=None
                    if xref in fonts:
                        f,units,fingerprint=fonts[xref]
                        try:
                            glyphs=f.getGlyphSet(); pen=SVGPathPen(glyphs)
                            glyphs[f.getGlyphName(g['glyph_id'])].draw(pen)
                            value=matcher.match_font_outline(pen.getCommands(),units,fingerprint,g['glyph_id'])
                        except (IndexError,KeyError,ValueError):
                            pass
                    if value is None:
                        value=matcher.match_preview(pending[key])
                    if value:
                        values[key]=value
                if len(values)==len(pending):
                    break
        finally:
            for font,_,_ in fonts.values():
                font.close()
        with db:
            db.executemany("UPDATE glyph_document_labels SET char=?,status='Reference outline' WHERE doc=? AND glyph=? AND char IS NULL",
                           ((value,document['id'],key) for key,value in values.items()))
        if stats is not None:
            stats["attempted_identities"]=len(attempted)
        return len(values)


## @brief Only plausible visible glyph strings; multi-letter answers need corroboration.
# @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
# @param value Input value to inspect, normalize, serialize or store.
# @return Unicode label or unresolved result from OCR output.
def glyph_text(value):
    """Only plausible visible glyph strings; multi-letter answers need corroboration."""
    if not isinstance(value,str) or not 1<=len(value)<=8:
        return None
    value=unicodedata.normalize('NFC',value)
    if any(unicodedata.category(c)[0] not in 'LNPSM' or c=='\ufffd' for c in value):
        return None
    if len(value)>1 and (len(value)>4 or any(unicodedata.category(c)[0] not in 'LM' for c in value)):
        return None
    # Expand typographic Latin ligatures only, not mathematical Unicode variants.
    return ''.join(unicodedata.normalize('NFKC',c) if '\ufb00'<=c<='\ufb06' else c for c in value)


class TesseractOCR:
    """Return raw candidates separately from decisions, with contextual geometry."""
    ## @brief Initialize the recognizer from the supplied catalogue or OCR language configuration.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param languages Configured OCR language selection.
    # @return None; effects are applied to the explicitly provided state or destination.
    def __init__(self,languages='eng'):
        self.languages=languages
        self.available=False
        self.calls=0;self.seconds=0;self.last_error=None
        if shutil.which('tesseract'):
            try:
                result=subprocess.run(['tesseract','--list-langs'],capture_output=True,text=True,timeout=15)
                self.available=result.returncode==0 and set(languages.split('+'))<=set(result.stdout.splitlines()[1:])
                if not self.available:
                    self.last_error='required recognition language unavailable'
            except (OSError,subprocess.TimeoutExpired) as error:
                self.last_error=str(error)
        else:
            self.last_error='tesseract not installed'

    ## @brief Invoke the configured Tesseract OCR command with its intended segmentation mode.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param png Encoded PNG crop of the relevant glyph or region.
    # @param psm Tesseract page segmentation mode.
    # @param config Configuration record or path for the operation.
    # @return Output of the configured OCR invocation.
    def call(self,png,psm,config):
        if not self.available:
            return ''
        start=time.monotonic();self.calls+=1;self.last_error=None
        try:
            result=subprocess.run(['tesseract','stdin','stdout','-l',self.languages,'--psm',str(psm),config],
                                  input=png,capture_output=True,timeout=20)
            if result.returncode:
                self.last_error=result.stderr.decode('utf-8','replace')[:500]
                return ''
            return result.stdout.decode('utf-8','replace')
        except (OSError,subprocess.TimeoutExpired) as error:
            self.last_error=str(error)
            return ''
        finally:
            self.seconds+=time.monotonic()-start

    ## @brief Collect the single-glyph OCR evidence used by acceptance checks.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param png Encoded PNG crop of the relevant glyph or region.
    # @return Single-glyph OCR evidence used in the acceptance stage.
    def single_evidence(self,png):
        raw=self.call(png,10,'tsv')
        words=[]
        for row in raw.splitlines()[1:]:
            fields=row.split('\t')
            if len(fields)==12 and fields[11].strip():
                try:
                    confidence=float(fields[10])
                    if 0<=confidence<=100:
                        words.append((fields[11].strip(),confidence))
                except ValueError:
                    pass
        text=''.join(c for c,_ in words)
        return dict(raw=text,value=glyph_text(text),confidence=min((c for _,c in words),default=0),
                    error=self.last_error)

    ## @brief Obtain recognition evidence for a single cropped glyph.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param png Encoded PNG crop of the relevant glyph or region.
    # @return Single-glyph recognition label or evidence if available.
    def single(self,png):
        evidence=self.single_evidence(png)
        return evidence['value'] if evidence['confidence']>=85 else None

    ## @brief Build or recognize a contextual crop to reduce isolated-character ambiguity.
    # @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
    # @param self Current instance and its local state.
    # @param png Encoded PNG crop of the relevant glyph or region.
    # @param width Width in the coordinate units used by this function.
    # @param height Height in the coordinate units used by this function.
    # @return Contextual OCR results for the supplied crop.
    def context(self,png,width,height):
        out=[]
        for line in self.call(png,7,'makebox').splitlines():
            fields=line.rsplit(maxsplit=5)
            if len(fields)!=6:
                continue
            c=glyph_text(fields[0])
            try:
                x,y,X,Y=map(int,fields[1:5])
                if c:
                    out.append((c,[x,height-Y,X,height-y]))
            except ValueError:
                pass
        return out


## @brief Associate an OCR character with a physical glyph region using the observed geometry.
# @details Recognition is advisory; acceptance and persistent decisions remain with the caller.
# @param box Bounding rectangle in the current displayed coordinate system.
# @param characters OCR character observations with their associated geometry.
# @return Character evidence associated with the target physical glyph.
def contextual_character(box,characters):
    from layout_entities import coverage,centre_in,envelope
    candidates=[(c,b) for c,b in characters if centre_in(box,b) and coverage(box,b)>=.55 and coverage(b,box)>=.45]
    if len(candidates)==1:
        return candidates[0][0]
    # A ligature can cover multiple adjacent makebox characters. Require
    # their combined box to agree with the glyph and their centres inside it.
    pieces=[(c,b) for c,b in characters if centre_in(b,box) and coverage(b,box)>=.65]
    if 2<=len(pieces)<=4:
        pieces.sort(key=lambda item:item[1][0])
        b=envelope([b for _,b in pieces])
        if coverage(box,b)>=.65 and coverage(b,box)>=.65 and all(
                a[1][2]<=z[1][0]+.15*(box[2]-box[0]) for a,z in zip(pieces,pieces[1:])):
            return glyph_text(''.join(c for c,_ in pieces))
    return None
