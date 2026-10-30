"""L2 phase engine with scheduled and natural outcomes under test limits."""
from .l2_outcome import game_end, global_beds, natural_outcome
from .l2_s2_building_engine import L2S2BuildingEngine


class L2MatchEngine(L2S2BuildingEngine):
    """Mechanisms plus outcomes; formal limits, runner and F8 are still pending."""
    boundary_engine='match-v1'

    def _phase_plan(self,tick,phase):
        if phase==90: return natural_outcome(self._state,self.definitions,tick)
        return super()._phase_plan(tick,phase)

    def _handle_task(self,task):
        if task.kind=='global_bed_destruction': return global_beds(self._state,self.definitions,task)
        if task.kind=='game_end': return game_end(self._state,self.definitions,task)
        return super()._handle_task(task)
