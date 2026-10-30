"""Restricted engine integrating the S2 building dependency chain."""
from .l2_building import check_building, complete_break, complete_placement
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
        self._public_references=PublicReferenceState(self.definitions,self._state,data).data

    def _resolve_block_reference(self,state,player_id,reference):
        """Resolve only a currently visible block from the caller's team mapping."""
        from bedwars_arena.interfaces.l2_public_refs import PublicReferenceState
        from bedwars_arena.interfaces.l2_visibility import L2Visibility
        data=getattr(self,'_public_references',None)
        if data is None: return None
        refs=PublicReferenceState(self.definitions,state,data); team=state['players'][player_id]['team_id']
        mapping=refs.data['teams'][team]['instances']
        instance=next((instance for instance,public in mapping.items() if public==reference),None)
        if instance is None: return None
        for key,block in state['terrain'].items():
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
            plan,used=merge_ground(self._state,self.definitions,tick,budget=budget-work)
            work+=used
            if plan is not None: self._commit(plan)
        handler={35:check_building,45:complete_placement,50:complete_break}.get(phase)
        if handler is not None:
            for row in self.definitions.scenario.data['players']:
                work+=1
                if work>budget: raise ValueError('Work budget exceeded')
                plan=handler(self._state,self.definitions,tick,row['player_id'])
                if plan is not None: self._commit(plan)
        return work
