"""Restricted L2 S3 engine using the shared world phase loop.

This is a temporary-test capability, not a complete L2 match. Unsupported
mechanisms are rejected and unsupported scheduled work faults the engine.
"""
from copy import deepcopy

from .economy import _request_finish
from .geometry_work import charge, counted
from .l2_bed import check_bed_action, complete_bed_break
from .l2_combat import resolve_melee_and_deaths
from .l2_controls import process_controls
from .l2_generators import expire_ground, generator_attempt
from .l2_items import pickup
from .l2_life import complete_consumption, expire_effect, natural_regeneration, respawn
from .l2_motion import process_motion
from .l2_state import L2Boundary, create_l2_state, validate_l2_state
from .l2_upgrades import buy_upgrade
from .outcome import team_eliminations
from .transactions import ChangeSet, apply_plan
from .world import WorldEngine, WorldFault


class L2S3Engine(WorldEngine, L2Boundary):
    """Advance the implemented S3 subset with explicit temporary limits."""
    boundary_engine='s3-v1'
    policy_action_kinds=frozenset({'turn','select_item','move','cancel','attack','consume','break_bed','buy_upgrade'})
    @classmethod
    def create(cls,definitions,*,seed,limits,match_id=None,preset=None):
        state,facts=create_l2_state(definitions,seed=seed,limits=limits,match_id=match_id,preset=preset)
        return cls(definitions,state,initial_facts=facts)

    @classmethod
    def restore(cls,snapshot,definitions):
        return L2Boundary.restore.__func__(cls,snapshot,definitions)

    def _validate(self,value):
        validate_l2_state(value,self.definitions)

    def _validate_boundary(self,value):
        validate_l2_state(value,self.definitions,boundary=True)

    def _budget(self):
        return self._state['execution_limits']

    def _run_geometry_limited(self,step):
        limit=self._budget().get('geometry_work_per_tick')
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

    def _publish_input(self,candidate):
        # A candidate reaching this point was built by the engine, not supplied
        # as an unchecked world state. Failure to validate or publish it is an
        # internal fault; the previous published boundary remains authoritative.
        try:
            return super()._publish_input(candidate)
        except WorldFault:
            raise
        except Exception as error:
            self._fail_boundary('publishing input',error)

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
        self._state=candidate; self._published=deepcopy(candidate)
        return tuple(fact.to_dict() for fact in facts)

    def _commit(self,plan):
        # L2 publishes detached boundaries, and each internal transaction
        # builds a new candidate. Reuse untouched, engine-owned history while
        # keeping the public commit API fully detached.
        charge('transaction_attempts',since=3)
        candidate,facts=apply_plan(self._state,plan,budget=self._budget(),
                                   validate=self._validate,_share_unmodified=True)
        self._state=candidate
        self._phase_has_batch_commit=True
        self._working_facts.extend(fact.to_dict() for fact in facts)

    def receive_actions(self,packet):
        return self.receive_actions_batch([packet])[0]

    def receive_actions_batch(self,packets):
        from bedwars_arena.interfaces import l2_actions
        from bedwars_arena.interfaces.l2_feedback import public_receipt
        from bedwars_arena.interfaces.receiver import receive
        if self._fault is not None or self._state['result'] is not None:
            raise WorldFault('World cannot accept input after fault or result')
        if not isinstance(packets,list): raise ValueError('Packets must be an array')
        candidate=self._state; replies=[]
        for packet in packets:
            candidate,reply=receive(candidate,self.definitions,packet,action_spec=l2_actions,
                max_bytes=self._state['execution_limits']['input_bytes_per_player_per_round'],
                shape_limits=self._state['execution_limits'].get('input_shape_limits'),_share_unmodified=True)
            replies.append(public_receipt(reply))
        if candidate is not self._state: self._publish_input(candidate)
        return replies

    def observe(self,player_id):
        raise ValueError('L2 observation requires an authorized L2MatchBoundary')

    def feedback(self,player_id):
        raise ValueError('L2 feedback requires an authorized L2MatchBoundary')

    def step(self):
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
        return self._run_geometry_limited(super().step)

    def _phase_plan(self,tick,phase):
        if phase==20: return process_controls(self._state,self.definitions,tick)
        if phase==30: return process_motion(self._state,self.definitions,tick)
        if phase==60: return resolve_melee_and_deaths(self._state,self.definitions,tick)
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

    def _process_gameplay_phase(self,tick,phase,work,budget):
        if phase not in (32,35,40,45,50): return work
        state=self._state; roster=[row['player_id'] for row in self.definitions.scenario.data['players']]
        order={pid:i for i,pid in enumerate(roster)}
        candidates=[]
        if phase==32:
            entities=sorted((e for e in counted(state['entities'].values(),'pickup_entity_scans',since=3)
                             if e['kind']=='ground_item'),
                            key=lambda item:(item['created_at'],item['entity_id']))
            # Freeze the original entity order, but do not materialize the
            # player-by-entity Cartesian product before its work-budget checks.
            entity_ids=tuple(entity['entity_id'] for entity in entities)
            candidates=(('pickup',pid,entity_id) for pid in roster for entity_id in entity_ids)
        elif phase==35:
            candidates=[('bed_check',pid,None) for pid in roster]
        elif phase==40:
            due=[r for r in counted(state['execution']['pending_requests'],'purchase_request_scans',since=3)
                 if r['tick']==tick and r['phase']==40]
            candidates=[('purchase',r,None)
                        for r in sorted(due,key=lambda r:(order[r['player_id']],r['request_id']))]
        elif phase==45:
            candidates=[('consume',pid,None) for pid in roster]
            due=[r for r in counted(state['execution']['pending_requests'],'instant_request_scans',since=3)
                 if r['tick']==tick and r['phase']==45]
            candidates.extend(('unavailable',r,None) for r in sorted(due,key=lambda r:(order[r['player_id']],r['request_id'])))
        else:
            candidates=[('bed_complete',pid,None) for pid in roster]
        for kind,first,second in candidates:
            work+=1
            if work>budget: raise ValueError('Work budget exceeded')
            if kind=='pickup': plan=pickup(self._state,self.definitions,tick,first,second)
            elif kind=='bed_check': plan=check_bed_action(self._state,self.definitions,tick,first)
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
