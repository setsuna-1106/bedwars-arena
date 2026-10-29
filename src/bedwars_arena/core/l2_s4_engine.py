"""Restricted S4 stage engine using the shared L2/S3 phase pipeline."""
from .l2_arrow import check_shoot, complete_shoot, expire_arrow, move_arrow
from .l2_controls import process_controls
from .l2_s3_engine import L2S3Engine
from .world import WorldEngine, WorldFault


class L2S4Engine(L2S3Engine):
    """Temporary-test S4 engine; incomplete mechanisms still fail closed."""
    def step(self):
        if self._fault is not None:
            raise WorldFault('Faulted world cannot advance; restore a complete snapshot')
        if any(entity['kind']=='tnt' for entity in self._state['entities'].values()):
            raise WorldFault('S4 TNT is not implemented yet')
        if any(team['trap_queue'] for team in self._state['teams'].values()):
            raise WorldFault('S5 traps are not supported by the S4 engine')
        for player in self._state['players'].values():
            life=player['life']
            if life['kind']=='alive' and life['interaction'] is not None and life['interaction']['kind'] not in ('attack','consume','break_bed','shoot'):
                raise WorldFault('Interaction is not supported by the S4 engine')
        return WorldEngine.step(self)

    def _phase_plan(self,tick,phase):
        if phase==20: return process_controls(self._state,self.definitions,tick,enabled={'arrow'})
        return super()._phase_plan(tick,phase)

    def _handle_task(self,task):
        if task.kind=='expire_arrow': return expire_arrow(self._state,task)
        return super()._handle_task(task)

    def _process_gameplay_phase(self,tick,phase,work,budget):
        work=super()._process_gameplay_phase(tick,phase,work,budget)
        if phase==30:
            entities=sorted((e for e in self._state['entities'].values() if e['kind']=='arrow'),
                            key=lambda e:(e['created_at'],e['entity_id']))
            candidates=[(move_arrow,e['entity_id']) for e in entities]
        elif phase in (35,45):
            handler=check_shoot if phase==35 else complete_shoot
            candidates=[(handler,row['player_id']) for row in self.definitions.scenario.data['players']]
        else: return work
        for handler,key in candidates:
            work+=1
            if work>budget: raise ValueError('Work budget exceeded')
            plan=handler(self._state,self.definitions,tick,key)
            if plan is not None: self._commit(plan)
        return work
