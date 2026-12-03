"""Restricted S4 stage engine using the shared L2/S3 phase pipeline."""
from functools import partial

from .l2_arrow import _ArrowTerrain, check_shoot, complete_shoot, expire_arrow, move_arrow
from .geometry_work import charge_visits, counted
from .l2_controls import process_controls
from .l2_s3_engine import L2S3Engine
from .l2_state import commit_quiet_arrow_moves
from .l2_tnt import check_placement, complete_placement, explode_tnt
from .messages import ScheduledTask
from .world import WorldEngine, WorldFault


_move_arrow = move_arrow


class L2S4Engine(L2S3Engine):
    """Temporary-test S4 engine; incomplete mechanisms still fail closed."""
    boundary_engine='s4-v1'
    policy_action_kinds=L2S3Engine.policy_action_kinds | {'shoot','place_tnt'}
    supports_traps=False
    def step(self,*,_return_state=True):
        if self._fault is not None:
            raise WorldFault('Faulted world cannot advance; restore a complete snapshot')
        if not self.supports_traps and any(team['trap_queue'] for team in self._state['teams'].values()):
            raise WorldFault('S5 traps are not supported by the S4 engine')
        for player in self._state['players'].values():
            life=player['life']
            if life['kind']=='alive' and life['interaction'] is not None and life['interaction']['kind'] not in ('attack','consume','break_bed','shoot','place_tnt'):
                raise WorldFault('Interaction is not supported by the S4 engine')
        return self._run_geometry_limited(lambda:WorldEngine.step(self,_return_state=_return_state))

    def _phase_plan(self,tick,phase):
        if phase==20: return process_controls(self._state,self.definitions,tick,enabled={'arrow','tnt'},
                                              _borrow_state=True)
        return super()._phase_plan(tick,phase)

    def _handle_task(self,task):
        if task.kind=='expire_arrow': return expire_arrow(self._state,task)
        if task.kind=='explode_tnt': return explode_tnt(self._state,self.definitions,task)
        return super()._handle_task(task)

    def _process_gameplay_phase(self,tick,phase,work,budget):
        work=super()._process_gameplay_phase(tick,phase,work,budget)
        idle=phase in (35,45) and self._idle_interaction_roster(tick,phase)
        if idle:
            work=self._account_idle_interactions(work,budget,2*len(self._state['players']))
            candidates=()
        elif phase==30:
            entities=sorted((e for e in counted(self._state['entities'].values(),'arrow_entity_scans',since=3)
                             if e['kind']=='arrow'),
                            key=lambda e:(e['created_at'],e['entity_id']))
            if not entities: return work
            # Moving an arrow updates only the entity and damage intents, so
            # every arrow can borrow this phase's unchanged terrain and beds.
            previous=self._validation_cache.json_state
            borrowed=(previous is not None and self._state['entities'] is previous['entities']
                      and self._state['players'] is previous['players'])
            terrain=_ArrowTerrain(self.definitions.map._data_view(),entities if borrowed else None)
            handler=partial(move_arrow,_terrain=terrain,
                            _profile=self.definitions.profile._data_view(),_roster=self.definitions.scenario._data_view()['players'])
            work+=1
            if work>budget: raise ValueError('Work budget exceeded')
            plan=handler(self._state,self.definitions,tick,entities[0]['entity_id'])
            if plan is not None: self._commit(plan)
            first_unmoved=1
            if (terrain.batch_work is not None and move_arrow is _move_arrow
                    and getattr(self._commit,'__func__',None) is L2S3Engine._standard_phase_commit):
                quiet=terrain.quiet_prefix(self._state,entities[1:],tick)
                if 2<=len(quiet)<=budget-work:
                    candidate=commit_quiet_arrow_moves(self._state,quiet,terrain.batch_work,self._validation_cache)
                    if candidate is not None:
                        self._state=candidate
                        first_unmoved+=len(quiet)
                        work+=len(quiet)
            candidates=[(handler,e['entity_id']) for e in entities[first_unmoved:]]
        elif phase in (35,45):
            handler=check_shoot if phase==35 else complete_shoot
            candidates=[(handler,row['player_id']) for row in self.definitions.scenario._data_view()['players']]
        else: return work
        for handler,key in candidates:
            work+=1
            if work>budget: raise ValueError('Work budget exceeded')
            plan=handler(self._state,self.definitions,tick,key)
            if plan is not None: self._commit(plan)
        if phase in (35,45) and not idle:
            handler=check_placement if phase==35 else complete_placement
            for row in self.definitions.scenario._data_view()['players']:
                work+=1
                if work>budget: raise ValueError('Work budget exceeded')
                plan=handler(self._state,self.definitions,tick,row['player_id'])
                if plan is not None: self._commit(plan)
        if phase==45:
            tasks=self._state['execution']['pending_tasks']
            previous=self._validation_cache.json_state
            if previous is not None and tasks is previous['execution']['pending_tasks']:
                charge_visits('tnt_task_scans',len(tasks),since=3)
                due=[]
                for _,task in self._validation_cache.tasks:
                    if (task.execute_at,task.phase)>(tick,45):break
                    if task.kind=='explode_tnt' and (task.execute_at,task.phase)==(tick,45):due.append(task)
            else:
                due=[ScheduledTask.from_dict(raw) for raw in counted(tasks,'tnt_task_scans',since=3)
                     if raw['kind']=='explode_tnt' and raw['execute_at']==tick and raw['phase']==45]
            def explosion_order(task):
                entity=self._state['entities'].get(task.payload['entity_id'])
                created=entity['created_at'] if entity is not None and entity['kind']=='tnt' else task.created_at
                return created,task.payload['entity_id']
            due.sort(key=explosion_order)
            for task in due:
                radius=max(self.definitions.profile._data_view()['tnt']['wool_radius'],self.definitions.profile._data_view()['tnt']['wood_radius'])
                work+=2*(2*radius+4)**2+len(self._state['players'])+len(self._state['entities'])
                if work>budget: raise ValueError('Work budget exceeded')
                self._commit(explode_tnt(self._state,self.definitions,task))
        return work
