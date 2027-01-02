"""Transactional state and grammar combinators; no recognition rules."""
from contextlib import contextmanager
from physical_context import PhysicalContext


class NoMatch(Exception):
    """Ordinary grammatical rejection, distinct from programming errors."""


class ParserContext(PhysicalContext):
    ## @brief Initialize the physical context and an empty consumption journal for nested grammar
    #   transactions.
    # @details The journal is shared by nested productions, so a failed alternative must not leave
    #   partial ownership.
    # @param self Current instance and its local state.
    # @param page Physical page record containing original objects and displayed geometry.
    # @param params Central recognition parameters shared by physical and grammatical stages.
    # @param displayed_objects Optional pretranslated physical records instead of raw page objects.
    # @return None; effects are applied to the explicitly provided state or destination.
    def __init__(self,page,params,displayed_objects=None):
        super().__init__(page,params,displayed_objects)
        self.consumed=set()
        self.journal=[]
        self.boundaries=set()

    ## @brief Record the current journal length as a reversible transaction boundary.
    # @details The journal is shared by nested productions, so a failed alternative must not leave
    #   partial ownership.
    # @param self Current instance and its local state.
    # @return Journal length at the current transaction boundary.
    def checkpoint(self):
        return len(self.journal)

    ## @brief Undo physical consumption performed after the checkpoint.
    # @details The journal is shared by nested productions, so a failed alternative must not leave
    #   partial ownership.
    # @param self Current instance and its local state.
    # @param mark Journal checkpoint index defining the transaction boundary.
    # @return None; effects are applied to the explicitly provided state or destination.
    def rollback(self, mark):
        for k in self.journal[mark:]:
            self.consumed.remove(k)
        del self.journal[mark:]

    ## @brief Validate the transaction mark while retaining the journal for possible ancestor rollback.
    # @details The journal is shared by nested productions, so a failed alternative must not leave
    #   partial ownership.
    # @param self Current instance and its local state.
    # @param mark Journal checkpoint index defining the transaction boundary.
    # @return None; effects are applied to the explicitly provided state or destination.
    def commit(self, mark):
        # Keep the journal for a possible rollback by an ancestor.
        if not 0<=mark<=len(self.journal):
            raise ValueError('Invalid checkpoint')

    ## @brief Claim in-scope physical IDs once, rejecting duplicate or out-of-scope ownership.
    # @details The journal is shared by nested productions, so a failed alternative must not leave
    #   partial ownership.
    # @param self Current instance and its local state.
    # @param items Physical records in the current inherited scope.
    # @return None; effects are applied to the explicitly provided state or destination.
    def consume(self, items):
        # Validate every ID before changing either structure, making a
        # malformed consumption request all-or-nothing.
        ids=[i['id'] for i in items]
        if len(set(ids))!=len(ids) or any(i not in self.scope_ids or i in self.consumed for i in ids):
            raise ValueError('Duplicate or out-of-scope consumption')
        # The set supports cheap membership checks; the ordered journal
        # provides precisely the operations to undo during rollback.
        self.consumed.update(ids)
        self.journal.extend(ids)

    ## @brief Open a grammar transaction and restore consumption and boundary state on failure.
    # @details The journal is shared by nested productions, so a failed alternative must not leave
    #   partial ownership.
    # @param self Current instance and its local state.
    # @return Yields once within the transaction; restores state on exceptional exit.
    @contextmanager
    def production(self):
        # Boundary flags also affect grammar progress, so roll them back
        # together with physical ownership when a production rejects.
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


## @brief Execute one grammar rule inside a transaction so rejection cannot leak consumed physical IDs.
# @details The journal is shared by nested productions, so a failed alternative must not leave partial
#   ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param fn Callable to execute using the current context.
# @return Production result; exceptions roll back speculative physical consumption.
def attempt(ctx, fn):
    with ctx.production():
        return fn(ctx)


## @brief Try alternatives in the prescribed order, accepting the first complete match.
# @details The journal is shared by nested productions, so a failed alternative must not leave partial
#   ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param functions Ordered production callables, tried without reordering.
# @return First successful production result; raises NoMatch if none succeeds.
def alternative(ctx,*functions):
    for fn in functions:
        try:
            return attempt(ctx,fn)
        except NoMatch:
            pass
    raise NoMatch()


## @brief Try a production transactionally and return no node when it does not match.
# @details The journal is shared by nested productions, so a failed alternative must not leave partial
#   ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param fn Callable to execute using the current context.
# @return Production result or None on ordinary grammatical rejection.
def optional(ctx,fn):
    try:
        return attempt(ctx,fn)
    except NoMatch:
        return None


## @brief Recognize a sequence of required productions in grammar order.
# @details The journal is shared by nested productions, so a failed alternative must not leave partial
#   ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param functions Ordered production callables, tried without reordering.
# @return Ordered list of successful required production results.
def sequence(ctx,*functions):
    return [attempt(ctx,fn) for fn in functions]


## @brief Repeat an optional production; stop when the rule rejects or consumes nothing.
# @details The journal is shared by nested productions, so a failed alternative must not leave partial
#   ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param fn Callable to execute using the current context.
# @return List of zero or more non-nullable production results.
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


## @brief Recognize a nonempty repetition and reject an empty result.
# @details The journal is shared by nested productions, so a failed alternative must not leave partial
#   ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param fn Callable to execute using the current context.
# @return Nonempty list of production results, or raises NoMatch.
def one_or_more(ctx,fn):
    result=zero_or_more(ctx,fn)
    if not result:
        raise NoMatch()
    return result


## @brief Consume the single supplied physical terminal in the inherited scope.
# @details The journal is shared by nested productions, so a failed alternative must not leave partial
#   ownership.
# @param ctx Current physical or parser context; restrict all lookups to its inherited scope.
# @param item Physical object or grammar terminal in the inherited scope.
# @return The consumed physical terminal.
def terminal(ctx, item):
    ctx.consume([item])
    return item
