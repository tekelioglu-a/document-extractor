"""Non-owning displayed physical objects and scoped queries."""
from contextlib import contextmanager
from geometry import layout_object


class PhysicalContext:
    ## @brief Index displayed physical objects by stable ID and initialize the full inherited scope.
    # @details Keep original object IDs stable while exposing only the requested displayed subset.
    # @param self Current instance and its local state.
    # @param page Physical page record containing original objects and displayed geometry.
    # @param params Central recognition parameters shared by physical and grammatical stages.
    # @param displayed_objects Optional pretranslated physical records instead of raw page objects.
    # @return None; effects are applied to the explicitly provided state or destination.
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
                    g=layout_object(original,kind,m)
                    if g is None:
                        continue
                    self.objects[g['id']]=g
        self.scope_ids=set(self.objects)
        self.scope_order=tuple(self.objects)
        self.order={k:i for i,k in enumerate(self.objects)}
        self.consumed=frozenset()

    ## @brief One disjoint viewport; work locally, keep original occurrence IDs.
    # @details Keep original object IDs stable while exposing only the requested displayed subset.
    # @param self Current instance and its local state.
    # @param items Physical records in the current inherited scope.
    # @param left Left boundary, delimiter or starting coordinate of the scoped object.
    # @param right Right boundary, delimiter or ending coordinate of the scoped object.
    # @param number Physical or logical page number as defined by the caller.
    # @param top Top viewport boundary (defaults to the physical sheet top).
    # @param bottom Bottom viewport boundary (defaults to physical sheet bottom).
    # @return New context with translated viewport coordinates, preserving original IDs.
    def logical_page(self,items,left,right,number,top=0,bottom=None):
        """Translate a disjoint rectangular scope while retaining physical IDs."""
        if bottom is None:
            bottom=self.page['height']
        def local(b,clip=False):
            x,y,X,Y=b
            if clip:
                x,y,X,Y=max(left,x),max(top,y),min(right,X),min(bottom,Y)
            return [x-left,y-top,X-left,Y-top]

        objects=[]
        for g in items:
            q=dict(g,bbox=local(g['bbox']))
            if q.get('ink_bbox'):
                q['ink_bbox']=local(q['ink_bbox'])
            if 'origin' in q:
                q['origin']=[q['origin'][0]-left,q['origin'][1]-top]
            objects.append(q)
        ids={g['id'] for g in objects}
        info=dict(number=number,width=right-left,height=bottom-top)
        def in_view(b):
            return left<=(b[0]+b[2])/2<right and top<=(b[1]+b[3])/2<bottom
        if 'layout_proposals' in self.page:
            info['layout_proposals']=[dict(q,bbox=local(q['bbox'],True))
                for q in self.page['layout_proposals'] if in_view(q['bbox'])]
        if 'native_figure_entities' in self.page:
            info['native_figure_entities']=[dict(q,bbox=local(q['bbox'],True),
                native_ids=[k for k in q['native_ids'] if k in ids])
                for q in self.page['native_figure_entities'] if ids.intersection(q['native_ids'])]
        if 'table_profiles' in self.page:
            info['table_profiles']=[dict(q,bbox=local(q['bbox']),
                rows=[[dict(c,bbox=local(c['bbox'])) for c in r] for r in q['rows']],
                column_anchors=[dict(a,x=a['x']-left) for a in q.get('column_anchors',[])],
                caption_candidates=[dict(c,bbox=local(c['bbox'])) for c in q['caption_candidates']])
                for q in self.page['table_profiles'] if q['rows']
                and set(q['glyph_ids']+q['rule_ids'])<=ids]
        info['shared_table_rule_ids']=[k for k in self.page.get('shared_table_rule_ids',[]) if k in ids]
        candidates=self.page.get('recognition_candidates',{})
        info['recognition_candidates']={
            'figure':[dict(q,bbox=local(q['bbox'])) for q in candidates.get('figure',[])
                if q.get('glyph_ids') and set(q['glyph_ids']+q['graphic_ids'])<=ids],
            'url':[dict(q,bbox=local(q['bbox'])) if 'bbox' in q else dict(q)
                for q in candidates.get('url',[]) if set(q['glyph_ids'])<=ids],
            'mathematical_array':[dict(q,bbox=local(q['bbox']))
                for q in candidates.get('mathematical_array',[])
                if q.get('glyph_ids') and set(q.get('glyph_ids',[]))<=ids]}
        return type(self)(info,self.params,objects)

    ## @brief Return unconsumed physical objects within the inherited scope, optionally filtered by kind.
    # @details Keep original object IDs stable while exposing only the requested displayed subset.
    # @param self Current instance and its local state.
    # @param kind Requested record, object or grammatical node type.
    # @return List of currently available physical object records.
    def available(self, kind=None):
        return [self.objects[k] for k in self.scope_order if k not in self.consumed
                and (kind is None or self.objects[k]['kind']==kind)]

    ## @brief Temporarily restrict the physical context to a validated subset of its parent.
    # @details Keep original object IDs stable while exposing only the requested displayed subset.
    # @param self Current instance and its local state.
    # @param items Physical records in the current inherited scope.
    # @return Yields once with the temporary object scope; restores the parent on exit.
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

