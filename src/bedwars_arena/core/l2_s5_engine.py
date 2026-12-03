"""Restricted S5 engine with traps and authorized observation support."""
from .l2_s4_engine import L2S4Engine
from .l2_traps import buy_trap, trigger_trap


class L2S5Engine(L2S4Engine):
    """Temporary-test engine; full S2, match results and runner remain pending."""
    boundary_engine='s5-v1'
    policy_action_kinds=L2S4Engine.policy_action_kinds | {'buy_trap'}
    supports_traps=True

    def _purchase_plan(self,tick,request):
        if request['kind']=='buy_trap': return buy_trap(self._state,self.definitions,tick,request)
        return super()._purchase_plan(tick,request)

    def _process_gameplay_phase(self,tick,phase,work,budget):
        work=super()._process_gameplay_phase(tick,phase,work,budget)
        if phase!=80: return work
        for team in self.definitions.map._data_view()['teams']:
            work+=len(self._state['players'])+1
            if work>budget: raise ValueError('Work budget exceeded')
            plan=trigger_trap(self._state,self.definitions,tick,team['team_id'])
            if plan is not None: self._commit(plan)
        return work
