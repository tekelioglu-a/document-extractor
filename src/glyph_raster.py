"""Derived raster candidates from the imported reference fonts, not a learned mapping."""
from math import log
from pathlib import Path
import hashlib
import unicodedata

# Versioned derived data: the original outline/font tables are never changed.
SCHEMA = """
CREATE TABLE IF NOT EXISTS reference_raster_v1(
 fingerprint TEXT, face_index INTEGER, codepoint INTEGER, aspect INTEGER, bits BLOB,
 PRIMARY KEY(fingerprint,face_index,codepoint));
CREATE INDEX IF NOT EXISTS reference_raster_v1_aspect ON reference_raster_v1(aspect);
CREATE TABLE IF NOT EXISTS reference_raster_v1_faces(
 fingerprint TEXT, face_index INTEGER, PRIMARY KEY(fingerprint,face_index));
"""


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


def index(db):
    from PIL import Image, ImageFont, ImageOps
    db.executescript(SCHEMA)
    faces=db.execute("""SELECT path, fingerprint, face_index FROM reference_faces f
        WHERE NOT EXISTS(SELECT 1 FROM reference_raster_v1_faces r
        WHERE r.fingerprint=f.fingerprint AND r.face_index=f.face_index)""").fetchall()
    for path,fingerprint,face in faces:
        try:
            # A moved/changed installed font is not evidence for the imported face.
            if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=fingerprint:
                continue
            font=ImageFont.truetype(path,64,index=face)
        except (OSError,ValueError):
            continue
        rows=[]
        for cp, in db.execute("""SELECT DISTINCT codepoint FROM reference_glyphs
                WHERE fingerprint=? AND face_index=? AND codepoint IS NOT NULL""",(fingerprint,face)):
            c=chr(cp)
            if unicodedata.category(c)[0] not in 'LNPSM':
                continue
            try:
                mask=font.getmask(c,mode='L')
                if min(mask.size)<2:
                    continue
                sig=signature(ImageOps.invert(Image.frombytes('L',mask.size,bytes(mask))))
                if sig:
                    rows.append((fingerprint,face,cp,*sig))
            except (OSError,ValueError):
                continue
        with db:
            db.executemany('INSERT OR REPLACE INTO reference_raster_v1 VALUES(?,?,?,?,?)',rows)
            db.execute('INSERT INTO reference_raster_v1_faces VALUES(?,?)',(fingerprint,face))


class RasterMatcher:
    def __init__(self,db):
        self.db=db
        index(db)
        self.buckets={}

    def candidate(self,image):
        """Return evidence, not an authoritative character. Similar shapes can be different Unicode."""
        sig=signature(image)
        if not sig:
            return None
        aspect,bits=sig
        bits=int.from_bytes(bits,'big')
        # Reject simple solid shapes: a short dash/bar/dot has no discriminating topology.
        density=bits.bit_count()/576
        if density<.08 or density>.88:
            return None
        scores={}
        for a in range(aspect-3,aspect+4):
            if a not in self.buckets:
                self.buckets[a]=[(cp,int.from_bytes(b,'big')) for cp,b in self.db.execute(
                    'SELECT codepoint,bits FROM reference_raster_v1 WHERE aspect=?',(a,))]
            for cp,b in self.buckets[a]:
                distance=(bits^b).bit_count()/576+abs(a-aspect)*.008
                if distance<scores.get(cp,1):
                    scores[cp]=distance
        winners=sorted(scores.items(),key=lambda t:t[1])[:2]
        if len(winners)<2:
            return None
        (cp,d),(_,other)=winners
        return dict(value=chr(cp),distance=round(d,4),margin=round(other-d,4))
