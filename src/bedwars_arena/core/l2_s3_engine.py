"""Restricted L2 S3 engine using the shared world phase loop.

This is a temporary-test capability, not a complete L2 match. Unsupported
mechanisms are rejected and unsupported scheduled work faults the engine.
"""

from ._l2_data_native import copy_l2_json
from .economy import _request_finish
from .geometry_work import charge, charge_visits, counted
from .l2_bed import check_bed_action, complete_bed_break
from .l2_combat import resolve_melee_and_deaths
from .l2_controls import process_controls
from .l2_generators import expire_ground, generator_attempt
from .l2_items import _GroundPhaseIndex, _pickup_order, pickup, pickup_candidates
from .l2_life import complete_consumption, expire_effect, natural_regeneration, respawn
from .l2_motion import process_motion
from .l2_state import (L2Boundary, _L2ValidationCache, create_l2_state, reuse_l2_finalization, reuse_l2_flat_input,
                       reuse_l2_round_open, reuse_l2_round_update, validate_arrow_position_update,
                       validate_l2_state)
from .l2_upgrades import buy_upgrade
from .outcome import team_eliminations
from .terrain import _TerrainCache
from .transactions import ChangeSet, apply_plan
from .world import WorldEngine, WorldFault


_publish_world_input = WorldEngine._publish_input


class L2S3Engine(WorldEngine, L2Boundary):
    """Advance the implemented S3 subset with explicit temporary limits."""
    boundary_engine='s3-v1'
    policy_action_kinds=frozenset({'turn','select_item','move','cancel','attack','consume','break_bed','buy_upgrade'})

    def __init__(self,definitions,state,*,initial_facts=()):
        # The constructor validates caller-owned data before taking a copy.
        self._validation_cache = None
        self._terrain_cache = _TerrainCache()
        self._ground_index = _GroundPhaseIndex()
        self._interaction_roster = None
        self._no_active_interactions = False
        super().__init__(definitions,state,initial_facts=initial_facts)
        self._validation_cache = _L2ValidationCache()
        self._terrain_cache.validation = self._validation_cache
        self._terrain_cache.map = self.definitions.map._data_view()

    @classmethod
    def create(cls,definitions,*,seed,limits,match_id=None,preset=None):
        state,facts=create_l2_state(definitions,seed=seed,limits=limits,match_id=match_id,preset=preset)
        return cls(definitions,state,initial_facts=facts)

    @classmethod
    def restore(cls,snapshot,definitions):
        return L2Boundary.restore.__func__(cls,snapshot,definitions)

    @property
    def state(self):
        """Only the last complete boundary, detached from the engine."""
        return copy_l2_json(self._published)

    def _validate(self,value,*,_ledger_parent=None):
        validate_l2_state(value,self.definitions,_cache=self._validation_cache,_ledger_parent=_ledger_parent)

    def _validate_boundary(self,value):
        if not (reuse_l2_finalization(value,self._validation_cache) or
                reuse_l2_round_update(value,self._validation_cache) or
                reuse_l2_round_open(value,self._validation_cache)):
            validate_l2_state(value,self.definitions,boundary=True,_cache=self._validation_cache)

    def _budget(self):
        return self._state['execution_limits']

    def _run_geometry_limited(self,step):
        limit=self._budget().get('geometry_work_per_tick')
        with self._terrain_cache.scope():
            if limit is None:return step()
            from .geometry_work import geometry_work
            revision=self._budget().get('geometry_accounting_revision',1)
            with geometry_work(limit,revision=revision,join_current=revision>=2) as meter:
                try:return step()
                finally:self._last_geometry_work=meter.report()

    def _fail_boundary(self,location,error):
        """Stop after an internal match-boundary failure without changing its state."""
        self._fault=f'{type(error).__name__}: {error}'
        raise WorldFault(f'World failed while {location}: {error}') from error

    def _publish_boundary(self,candidate):
        # L2 input and phase transitions copy the paths they write. Retain
        # the owned boundary for readers and detach it at public accessors.
        self._state = self._published = candidate

    _standard_boundary_validator = _validate_boundary

    def _publish_input(self,candidate,*,_flat=False):
        # A candidate reaching this point was built by the engine, not supplied
        # as an unchecked world state. Failure to validate or publish it is an
        # internal fault; the previous published boundary remains authoritative.
        try:
            if (_flat and self._fault is None and self._state['result'] is None
                    and WorldEngine._publish_input is _publish_world_input
                    and getattr(self._validate_boundary,'__func__',None) is self._standard_boundary_validator.__func__):
                candidate['execution']['revision'] += 1
                if not reuse_l2_flat_input(candidate,self._state,self._validation_cache):
                    self._validate_boundary(candidate)
                self._publish_boundary(candidate)
                return None
            return super()._publish_input(candidate)
        except WorldFault:
            raise
        except Exception as error:
            self._fail_boundary('publishing input',error)

    _standard_input_publisher = _publish_input

    def open_round(self,decision_round_id):
        if self._fault is not None:
            raise WorldFault('Faulted world cannot accept input; restore a complete snapshot')
        return super().open_round(decision_round_id)

    def seal_round(self):
        if self._fault is not None:
            raise WorldFault('Faulted world cannot accept input; restore a complete snapshot')
        return super().seal_round()

    def snapshot(self):
        return L2Boundary.snapshot(self)

    def commit(self,plan):
        """Publish a trusted boundary transaction, keeping snapshots coherent."""
        if self._fault is not None:
            raise WorldFault('Faulted world cannot commit; restore a complete snapshot')
        candidate,facts=apply_plan(self._state,plan,budget=self._budget(),validate=self._validate_boundary)
        self._publish_boundary(candidate)
        return tuple(fact.to_dict() for fact in facts)

    def _commit(self,plan):
        # L2 publishes detached boundaries, and each internal transaction
        # builds a new candidate. Reuse untouched, engine-owned history while
        # keeping the public commit API fully detached.
        charge('transaction_attempts',since=3)
        prior=self._state
        entity_id=next(iter(plan.entities)) if len(plan.entities)==1 else None
        def validate(value):
            if entity_id is not None and validate_arrow_position_update(value,prior,entity_id,self._validation_cache):
                return
            self._validate(value,_ledger_parent=prior['execution']['seen_messages'])
        candidate,facts=apply_plan(self._state,plan,budget=self._budget(),validate=validate,
                                   _share_unmodified=True,_validation_cache=self._validation_cache)
        self._state=candidate
        self._phase_has_batch_commit=True
        self._working_facts.extend(fact.to_dict() for fact in facts)

    _standard_phase_commit = _commit

    def receive_actions(self,packet):
        return self.receive_actions_batch([packet])[0]

    def receive_actions_batch(self,packets):
        from bedwars_arena.interfaces import l2_actions
        from bedwars_arena.interfaces.l2_feedback import public_receipt
        from bedwars_arena.interfaces.receiver import receive, receive_flat_batch
        if self._fault is not None or self._state['result'] is not None:
            raise WorldFault('World cannot accept input after fault or result')
        if not isinstance(packets,list): raise ValueError('Packets must be an array')
        candidate=self._state; replies=[]
        order={row['player_id']:index for index,row in enumerate(self.definitions.scenario._data_view()['players'])}
        limits = self._state['execution_limits']
        max_bytes = limits['input_bytes_per_player_per_round']
        shape = limits.get('input_shape_limits')
        staged = None
        if self._validation_cache.boundary and self._validation_cache.json_state is candidate:
            staged = receive_flat_batch(candidate,packets,max_bytes=max_bytes,shape_limits=shape,roster_order=order)
        if staged is None:
            for packet in packets:
                candidate,reply=receive(candidate,self.definitions,packet,action_spec=l2_actions,
                    max_bytes=max_bytes,shape_limits=shape,_share_unmodified=True,_roster_order=order)
                replies.append(public_receipt(reply))
        else:
            candidate, replies = staged
            # Fresh accepted results contain only detached scalar fields and
            # a public reason. The internal action ID is the only private key.
            for reply in replies:
                for result in reply['request_results']:
                    del result['action_id']
        if candidate is not self._state:
            publish = self._publish_input
            if staged is not None and getattr(publish,'__func__',None) is self._standard_input_publisher.__func__:
                publish(candidate,_flat=True)
            else:
                publish(candidate)
        return replies

    def observe(self,player_id):
        raise ValueError('L2 observation requires an authorized L2MatchBoundary')

    def feedback(self,player_id):
        raise ValueError('L2 feedback requires an authorized L2MatchBoundary')

    def _queue_behind(self,queue,target,tick_key,work_key):
        previous=self._validation_cache.json_state
        name='pending_tasks' if tick_key=='execute_at' else 'pending_requests'
        if previous is not None and queue is previous['execution'][name]:
            behind=bool(queue and (queue[0][tick_key],queue[0]['phase'])<target)
            charge_visits(work_key,1 if behind else len(queue),since=3)
            return behind
        return super()._queue_behind(queue,target,tick_key,work_key)

    def _scheduled_for(self,queue,tick,phase):
        previous=self._validation_cache.json_state
        if previous is not None and queue is previous['execution']['pending_tasks']:
            task=self._validation_cache.tasks[0][1]
            return task if (task.execute_at,task.phase)==(tick,phase) else None
        return super()._scheduled_for(queue,tick,phase)

    def _step_for_match(self,advance):
        from .l2_s2_economy_engine import L2S2EconomyEngine
        from .l2_s4_engine import L2S4Engine
        if getattr(advance,'__func__',None) in (L2S3Engine.step,L2S4Engine.step,L2S2EconomyEngine.step):
            return advance(_return_state=False)
        return advance()

    def step(self,*,_return_state=True):
        if self._fault is not None:
            raise WorldFault('Faulted world cannot advance; restore a complete snapshot')
        if any(e['kind'] in ('arrow','tnt') for e in self._state['entities'].values()):
            raise WorldFault('S4 independent entities are not supported by the S3 engine')
        if any(team['trap_queue'] for team in self._state['teams'].values()):
            raise WorldFault('S5 traps are not supported by the S3 engine')
        for player in self._state['players'].values():
            life=player['life']
            if life['kind']=='alive' and life['interaction'] is not None and life['interaction']['kind'] not in ('attack','consume','break_bed'):
                raise WorldFault('Interaction is not supported by the S3 engine')
        return self._run_geometry_limited(lambda:super(L2S3Engine,self).step(_return_state=_return_state))

    def _phase_plan(self,tick,phase):
        if phase==20: return process_controls(self._state,self.definitions,tick,_borrow_state=True)
        if phase==30:
            previous=self._validation_cache.json_state
            return process_motion(self._state,self.definitions,tick,
                                  _borrow_state=previous is not None and self._state['players'] is previous['players'])
        if phase==60:
            previous=self._validation_cache.json_state
            return resolve_melee_and_deaths(self._state,self.definitions,tick,_borrow_state=(
                previous is not None and self._state['players'] is previous['players']
                and self._state['execution']['action_outcomes'] is previous['execution']['action_outcomes']))
        if phase==70: return team_eliminations(self._state,self.definitions,tick)
        if phase==90:
            active={p['team_id'] for p in self._state['players'].values() if p['life']['kind']!='eliminated'}
            if len(active)<2: raise ValueError('Natural result processing is not implemented for L2')
        return None

    def _handle_task(self,task):
        if task.kind=='expire_l2_effect': return expire_effect(self._state,self.definitions,task)
        if task.kind=='natural_regeneration': return natural_regeneration(self._state,self.definitions,task)
        if task.kind=='respawn': return respawn(self._state,self.definitions,task)
        if task.kind=='generator_spawn': return generator_attempt(self._state,self.definitions,task)
        if task.kind=='expire_ground_item': return expire_ground(self._state,task)
        raise ValueError(f'No S3 handler for scheduled task {task.kind!r}')

    def _purchase_plan(self,tick,request):
        if request['kind']=='buy_upgrade': return buy_upgrade(self._state,self.definitions,tick,request)
        plan=ChangeSet.from_state(self._state)
        _request_finish(plan,self._state,request,tick,'FEATURE_UNAVAILABLE')
        return plan

    def _instant_plan(self,tick,request):
        plan=ChangeSet.from_state(self._state)
        _request_finish(plan,self._state,request,tick,'FEATURE_UNAVAILABLE')
        return plan

    def _ground_phase_index(self):
        previous = self._validation_cache.json_state
        if previous is not None and self._state['entities'] is previous['entities']:
            return self._ground_index
        return None

    def _idle_interaction_roster(self, tick, phase):
        """Lend a quiet roster to the interaction handlers for this phase."""
        players=self._state['players']
        previous=self._validation_cache.json_state
        if previous is None or players is not previous['players']:
            return False
        cursor=self._state['execution']['cursor']
        if cursor['tick']!=tick or cursor['phase']!=phase:
            return False
        if players is not self._interaction_roster:
            self._interaction_roster=players
            self._no_active_interactions=all(player['life']['kind']!='alive'
                                             or player['life']['interaction'] is None
                                             for player in players.values())
        return self._no_active_interactions

    @staticmethod
    def _account_idle_interactions(work,budget,count):
        work+=count
        if work>budget: raise ValueError('Work budget exceeded')
        return work

    def _process_gameplay_phase(self,tick,phase,work,budget):
        if phase not in (32,35,40,45,50): return work
        state=self._state
        idle=phase in (35,45,50) and self._idle_interaction_roster(tick,phase)
        if idle and phase!=45:
            return self._account_idle_interactions(work,budget,len(state['players']))
        roster=[row['player_id'] for row in self.definitions.scenario._data_view()['players']]
        order={pid:i for i,pid in enumerate(roster)}
        candidates=[]
        if phase==32:
            ground_index = self._ground_phase_index()
            if ground_index is not None:
                charge_visits('pickup_entity_scans',len(state['entities']),since=3)
                entities = ground_index.ordered(state['entities'])
            else:
                entities = sorted((e for e in counted(state['entities'].values(),'pickup_entity_scans',since=3)
                                   if e['kind']=='ground_item'),key=_pickup_order)
            if not entities:return work
            profile=self.definitions.profile._data_view()
            # Pickups can change inventory, quantity and entity existence, but
            # leave the frozen positions and pickup windows valid for this phase.
            for index,pid,eid in pickup_candidates(state,profile,tick,roster,entities,
                                                   _borrow_state=ground_index is not None):
                if work+index>budget: raise ValueError('Work budget exceeded')
                plan=pickup(self._state,self.definitions,tick,pid,eid,profile)
                if plan is not None:self._commit(plan)
            work+=len(roster)*len(entities)
            if work>budget: raise ValueError('Work budget exceeded')
            return work
        elif phase==35:
            candidates=[('bed_check',pid,None) for pid in roster]
        elif phase==40:
            due=[r for r in counted(state['execution']['pending_requests'],'purchase_request_scans',since=3)
                 if r['tick']==tick and r['phase']==40]
            candidates=[('purchase',r,None)
                        for r in sorted(due,key=lambda r:(order[r['player_id']],r['request_id']))]
        elif phase==45:
            if not idle: candidates=[('consume',pid,None) for pid in roster]
            due=[r for r in counted(state['execution']['pending_requests'],'instant_request_scans',since=3)
                 if r['tick']==tick and r['phase']==45]
            candidates.extend(('unavailable',r,None) for r in sorted(due,key=lambda r:(order[r['player_id']],r['request_id'])))
            if idle: work=self._account_idle_interactions(work,budget,len(roster))
        else:
            candidates=[('bed_complete',pid,None) for pid in roster]
        for kind,first,second in candidates:
            work+=1
            if work>budget: raise ValueError('Work budget exceeded')
            if kind=='bed_check': plan=check_bed_action(self._state,self.definitions,tick,first)
            elif kind=='purchase': plan=self._purchase_plan(tick,first)
            elif kind=='consume': plan=complete_consumption(self._state,self.definitions,tick,first)
            elif kind=='bed_complete': plan=complete_bed_break(self._state,self.definitions,tick,first)
            else: plan=self._instant_plan(tick,first)
            if plan is not None: self._commit(plan)
        return work

    def _handle_intents(self,tick,phase,work,budget):
        if any(i['target_phase']==phase for i in counted(self._state['execution']['pending_intents'],
                                                         'phase_intent_scans',since=3)):
            raise ValueError('Unsupported or unconsumed L2 intent')
        return work
