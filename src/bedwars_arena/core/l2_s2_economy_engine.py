"""Restricted L2 engine integrating S2 purchases, drops and team chests."""
from .l2_controls import process_controls
from .l2_economy import buy_item, complete_chest_transfer, drop_resource
from .l2_s5_engine import L2S5Engine
from .world import WorldEngine, WorldFault


class L2S2EconomyEngine(L2S5Engine):
    """Temporary-test engine; construction and match completion remain pending."""
    boundary_engine='s2-economy-v1'
    policy_action_kinds=L2S5Engine.policy_action_kinds | {'buy','drop_resource','chest_transfer'}
    supported_interactions=frozenset({'attack','consume','break_bed','shoot','place_tnt','chest_transfer'})
    controls_enabled=frozenset({'arrow','tnt','economy'})

    def step(self,*,_return_state=True):
        if self._fault is not None: raise WorldFault('Faulted world cannot advance; restore a complete snapshot')
        for player in self._state['players'].values():
            life=player['life']
            if life['kind']=='alive' and life['interaction'] is not None and life['interaction']['kind'] not in self.supported_interactions:
                raise WorldFault('Interaction is not supported by the S2 economy engine')
        finish=getattr(self,'_finish_quiet_tail',None)
        if finish is not None:
            return self._run_geometry_limited(lambda:WorldEngine.step(self,_return_state=_return_state,
                                                                    _finish_quiet_tail=finish))
        return self._run_geometry_limited(lambda:WorldEngine.step(self,_return_state=_return_state))

    def _phase_plan(self,tick,phase):
        if phase==20:
            return process_controls(self._state,self.definitions,tick,enabled=self.controls_enabled,
                                    resolve_block=getattr(self,'_resolve_block_reference',None),_borrow_state=True)
        return super()._phase_plan(tick,phase)

    def _purchase_plan(self,tick,request):
        if request['kind']=='buy': return buy_item(self._state,self.definitions,tick,request)
        return super()._purchase_plan(tick,request)

    def _instant_plan(self,tick,request):
        if request['kind']=='drop_resource': return drop_resource(self._state,self.definitions,tick,request)
        return super()._instant_plan(tick,request)

    def _process_gameplay_phase(self,tick,phase,work,budget):
        work=super()._process_gameplay_phase(tick,phase,work,budget)
        if phase==45:
            if self._idle_interaction_roster(tick,phase):
                return self._account_idle_interactions(work,budget,len(self._state['players']))
            for row in self.definitions.scenario._data_view()['players']:
                work+=1
                if work>budget: raise ValueError('Work budget exceeded')
                plan=complete_chest_transfer(self._state,self.definitions,tick,row['player_id'])
                if plan is not None: self._commit(plan)
        return work
