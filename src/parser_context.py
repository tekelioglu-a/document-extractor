"""Transactional state and grammar combinators; no recognition rules."""
from contextlib import contextmanager
from geometry import transform_box, transform_point


class NoMatch(Exception):
    """Ordinary grammatical rejection, distinct from programming errors."""


class ParserContext:
    def __init__(self, page, params, trace=False):
        self.page=page
        self.params=params
        self.objects={}
        m=page.get('rotation_matrix',[1,0,0,1,0,0])
        for kind in ('glyphs','paths','images'):
            for original in page.get(kind,[]):
                g=dict(original,kind=kind)
                b=g.get('bbox',g.get('rect'))
                if b is None:
                    continue
                g['bbox']=transform_box(b,m)
                if 'origin' in g:
                    g['origin']=transform_point(g['origin'],m)
                    d=g.get('dir',[1,0])
                    g['dir']=[m[0]*d[0]+m[2]*d[1],m[1]*d[0]+m[3]*d[1]]
                self.objects[g['id']]=g
        self.scope_ids=set(self.objects)
        self.consumed=set()
        self.journal=[]
        self.stack=[]
        self.diagnostics=[] if trace else None

    def available(self, kind=None):
        return [g for k,g in self.objects.items() if k in self.scope_ids
                and k not in self.consumed and (kind is None or g['kind']==kind)]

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
        old=self.scope_ids
        ids={i['id'] for i in items}
        if not ids<=old:
            raise ValueError('Scope exceeds parent')
        self.scope_ids=ids
        try:
            yield
        finally:
            self.scope_ids=old

    def trace(self,event,**details):
        if self.diagnostics is not None:
            self.diagnostics.append(dict(event=event,stack=list(self.stack),**details))

    @contextmanager
    def production(self,name):
        mark=self.checkpoint()
        self.stack.append(name)
        self.trace('enter')
        try:
            yield
        except BaseException:
            self.rollback(mark)
            self.trace('reject')
            raise
        else:
            self.commit(mark)
            self.trace('accept',consumed=len(self.journal)-mark)
        finally:
            self.stack.pop()


def attempt(ctx, fn):
    with ctx.production(fn.__name__):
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
