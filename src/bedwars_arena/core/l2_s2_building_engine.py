"""Restricted engine integrating the S2 building dependency chain."""
from .l2_building import check_building, complete_break, complete_placement
from .geometry_work import counted
from .l2_items import merge_ground
from .l2_s2_economy_engine import L2S2EconomyEngine


class L2S2BuildingEngine(L2S2EconomyEngine):
    """Temporary-test engine; match result, runner and S2 cleanup remain pending."""
    boundary_engine='s2-building-v1'
    policy_action_kinds=L2S2EconomyEngine.policy_action_kinds | {'break_block','place_block'}
    supported_interactions=L2S2EconomyEngine.supported_interactions | {'break_block','place_block'}
    controls_enabled=L2S2EconomyEngine.controls_enabled | {'building'}

    def set_public_references(self,data):
        from bedwars_arena.interfaces.l2_public_refs import PublicReferenceState
        self._public_references=PublicReferenceState(self.definitions,self._state,data)

    def _bind_owned_references(self,references):
        if (getattr(self.set_public_references,'__func__',None) is L2S2BuildingEngine.set_public_references and
                references._definitions is self.definitions):
            self._public_references=references._checked(self._state)
        else:
            self.set_public_references(references.data)

    def _resolve_block_reference(self,state,player_id,reference):
        """Resolve only a currently visible block from the caller's team mapping."""
        from bedwars_arena.interfaces.l2_visibility import L2Visibility
        refs=getattr(self,'_public_references',None)
        if refs is None: return None
        refs._checked(state); team=state['players'][player_id]['team_id']
        instance=refs._find_instance(team,reference)
        if instance is None: return None
        for key,block in counted(state['terrain'].items(),'reference_terrain_candidates',since=2):
            if block['instance_id']!=instance or block['kind']=='original': continue
            x,y,z=map(int,key.split(',')); visibility=L2Visibility(state,self.definitions)
            ignore=visibility.cell_ignore(x,z)
            if not visibility.visible(team,(x+0.5,z+0.5),ignore=ignore): return None
            return {'x':x,'z':z,'layer':'bridge' if y==-1 else 'wall',
                    'instance_id':instance,'material':block['kind']}
        return None

    def _process_gameplay_phase(self,tick,phase,work,budget):
        work=super()._process_gameplay_phase(tick,phase,work,budget)
        if phase==30:
            plan,used=merge_ground(self._state,self.definitions,tick,budget=budget-work,
                                   _index=self._ground_phase_index())
            work+=used
            if plan is not None: self._commit(plan)
        handler={35:check_building,45:complete_placement,50:complete_break}.get(phase)
        if handler is not None:
            if self._idle_interaction_roster(tick,phase):
                return self._account_idle_interactions(work,budget,len(self._state['players']))
            for row in self.definitions.scenario._data_view()['players']:
                work+=1
                if work>budget: raise ValueError('Work budget exceeded')
                plan=handler(self._state,self.definitions,tick,row['player_id'])
                if plan is not None: self._commit(plan)
        return work
