"""Transactional state and grammar combinators; no recognition rules."""
from contextlib import contextmanager
from physical_context import PhysicalContext


class NoMatch(Exception):
    """Ordinary grammatical rejection, distinct from programming errors."""


class ParserContext(PhysicalContext):
    def __init__(self,page,params,displayed_objects=None):
        super().__init__(page,params,displayed_objects)
        self.consumed=set()
        self.journal=[]
        self.boundaries=set()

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
