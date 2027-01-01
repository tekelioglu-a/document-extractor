"""Transactional state and grammar combinators; no recognition rules."""
from contextlib import contextmanager
from geometry import transform_box, transform_point


class NoMatch(Exception):
    """Ordinary grammatical rejection, distinct from programming errors."""


class ParserContext:
    def __init__(self, page, params, displayed_objects=None):
        self.page=page
        self.params=params
        self.objects={}
        if displayed_objects is not None:
            self.objects={g['id']:g for g in displayed_objects}
        else:
            m=page.get('rotation_matrix',[1,0,0,1,0,0])
            for kind in ('glyphs','paths','images'):
                for original in page.get(kind,[]):
                    g=dict(original,kind=kind)
                    b=g.get('bbox',g.get('rect'))
                    if b is None:
                        continue
                    g['bbox']=g.get('layout_bbox') or transform_box(b,m)
                    if 'layout_size' in g:
                        g['size']=g['layout_size']
                    if 'origin' in g:
                        g['origin']=transform_point(g['origin'],m)
                        d=g.get('dir',[1,0])
                        g['dir']=[m[0]*d[0]+m[2]*d[1],m[1]*d[0]+m[3]*d[1]]
                    self.objects[g['id']]=g
        self.scope_ids=set(self.objects)
        self.scope_order=tuple(self.objects)
        self.order={k:i for i,k in enumerate(self.objects)}
        self.consumed=set()
        self.journal=[]
        self.boundaries=set()

    def logical_page(self,items,left,right,number):
        """One disjoint viewport; work locally, keep original occurrence IDs."""
        objects=[]
        for g in items:
            q=dict(g)
            x,y,X,Y=q['bbox']
            q['bbox']=[x-left,y,X-left,Y]
            if q.get('ink_bbox'):
                a,b,A,B=q['ink_bbox']; q['ink_bbox']=[a-left,b,A-left,B]
            if 'origin' in q:
                q['origin']=[q['origin'][0]-left,q['origin'][1]]
            objects.append(q)
        info=dict(number=number,width=right-left,height=self.page['height'])
        if 'layout_proposals' in self.page:
            info['layout_proposals']=[dict(q,bbox=[max(left,b[0])-left,b[1],min(right,b[2])-left,b[3]])
                for q in self.page['layout_proposals'] for b in [q['bbox']]
                if left<=(b[0]+b[2])/2<right]
        if 'native_figure_entities' in self.page:
            ids={g['id'] for g in objects}
            info['native_figure_entities']=[dict(q,bbox=[max(left,q['bbox'][0])-left,q['bbox'][1],min(right,q['bbox'][2])-left,q['bbox'][3]],native_ids=[k for k in q['native_ids'] if k in ids])
                 for q in self.page['native_figure_entities'] if ids.intersection(q['native_ids'])]
        if 'table_profiles' in self.page:
            ids={g['id'] for g in objects}
            def local(b):
                return [b[0]-left,b[1],b[2]-left,b[3]]
            info['table_profiles']=[dict(q,bbox=local(q['bbox']),
                 rows=[[dict(c,bbox=local(c['bbox'])) for c in r] for r in q['rows']],
                 column_anchors=[dict(a,x=a['x']-left) for a in q.get('column_anchors',[])],
                 caption_candidates=[dict(c,bbox=local(c['bbox'])) for c in q['caption_candidates']])
                 for q in self.page['table_profiles'] if q['rows'] and set(q['glyph_ids']+q['rule_ids'])<=ids]
        return ParserContext(info,self.params,objects)

    def available(self, kind=None):
        return [self.objects[k] for k in self.scope_order if k not in self.consumed
                and (kind is None or self.objects[k]['kind']==kind)]

    def checkpoint(self):
        return len(self.journal)

    def rollback(self, mark):
        for k in self.journal[mark:]:
            self.consumed.remove(k)
        del self.journal[mark:]

    def commit(self, mark):
        # Keep the journal for a possible rollback by an ancestor.
        if not 0<=mark<=len(self.journal):
            raise ValueError('Invalid checkpoint')

    def consume(self, items):
        ids=[i['id'] for i in items]
        if len(set(ids))!=len(ids) or any(i not in self.scope_ids or i in self.consumed for i in ids):
            raise ValueError('Duplicate or out-of-scope consumption')
        self.consumed.update(ids)
        self.journal.extend(ids)

    @contextmanager
    def scope(self, items):
        old,old_order=self.scope_ids,self.scope_order
        ids={i['id'] for i in items}
        if not ids<=old:
            raise ValueError('Scope exceeds parent')
        self.scope_ids=ids
        self.scope_order=tuple(sorted(ids,key=self.order.__getitem__))
        try:
            yield
        finally:
            self.scope_ids,self.scope_order=old,old_order

    @contextmanager
    def production(self):
        mark=self.checkpoint()
        boundaries=self.boundaries.copy()
        try:
            yield
        except BaseException:
            self.rollback(mark)
            self.boundaries=boundaries
            raise
        else:
            self.commit(mark)


def attempt(ctx, fn):
    with ctx.production():
        return fn(ctx)


def alternative(ctx,*functions):
    for fn in functions:
        try:
            return attempt(ctx,fn)
        except NoMatch:
            pass
    raise NoMatch()


def optional(ctx,fn):
    try:
        return attempt(ctx,fn)
    except NoMatch:
        return None


def sequence(ctx,*functions):
    return [attempt(ctx,fn) for fn in functions]


def zero_or_more(ctx,fn):
    out=[]
    while True:
        before=ctx.checkpoint()
        value=optional(ctx,fn)
        if value is None:
            return out
        if before==ctx.checkpoint():
            return out  # nullable productions must not loop
        out.append(value)


def one_or_more(ctx,fn):
    result=zero_or_more(ctx,fn)
    if not result:
        raise NoMatch()
    return result


def terminal(ctx, item):
    ctx.consume([item])
    return item
