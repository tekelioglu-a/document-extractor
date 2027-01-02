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
    # @return New context with translated viewport coordinates, preserving original IDs.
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
            ## @brief Convert page-space geometry into the current logical viewport.
            # @details Keep original object IDs stable while exposing only the requested displayed
            #   subset.
            # @param b Second input object, bounding box or scalar for the comparison.
            # @return List of resulting values in the order established by the implementation.
            def local(b):
                return [b[0]-left,b[1],b[2]-left,b[3]]
            info['table_profiles']=[dict(q,bbox=local(q['bbox']),
                 rows=[[dict(c,bbox=local(c['bbox'])) for c in r] for r in q['rows']],
                 column_anchors=[dict(a,x=a['x']-left) for a in q.get('column_anchors',[])],
                 caption_candidates=[dict(c,bbox=local(c['bbox'])) for c in q['caption_candidates']])
                 for q in self.page['table_profiles'] if q['rows'] and set(q['glyph_ids']+q['rule_ids'])<=ids]
        ids={g['id'] for g in objects}
        # Preserve the sheet's table-rule reservation in each logical viewport.
        info['shared_table_rule_ids']=[k for k in self.page.get('shared_table_rule_ids',[]) if k in ids]
        info['recognition_candidates']={'figure':[dict(q,bbox=[q['bbox'][0]-left,q['bbox'][1],q['bbox'][2]-left,q['bbox'][3]])
                                            for q in self.page.get('recognition_candidates',{}).get('figure',[])
                                            if q.get('glyph_ids') and set(q['glyph_ids']+q['graphic_ids'])<=ids],
                                        'url':[q for q in self.page.get('recognition_candidates',{}).get('url',[])
                                               if set(q['glyph_ids'])<=ids],
                                        'mathematical_array':[dict(q,bbox=[q['bbox'][0]-left,q['bbox'][1],q['bbox'][2]-left,q['bbox'][3]])
                                            for q in self.page.get('recognition_candidates',{}).get('mathematical_array',[]) if set(q.get('glyph_ids',[]))<=ids and q.get('glyph_ids')]}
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

