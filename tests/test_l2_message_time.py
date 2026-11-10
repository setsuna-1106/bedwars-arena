"""Stored L2 messages cannot precede their own creation or happen in the future."""
from copy import deepcopy
import json
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import _inspect_ledger_message, validate_l2_state
from bedwars_arena.core.messages import Intent, ScheduledTask
from bedwars_arena.core.scheduler import _json
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.core.world_state import _id
from test_l2_active_limits import active_limits
from test_l2_life import LIMITS, enter_phase


class L2MessageTimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def world(self,limits=None):
        return L2MatchEngine.create(self.definitions,seed=119,limits=LIMITS if limits is None else limits,
                                    match_id='message-time')

    @staticmethod
    def fact_key(state):
        return next(key for key,value in state['execution']['seen_messages'].items()
                    if json.loads(value)['category']=='fact')

    def test_future_fact_and_future_created_task_are_rejected_on_restore(self):
        for limits in (LIMITS,active_limits()):
            with self.subTest(version=limits['schema_version']):
                world=self.world(limits);snapshot=world.snapshot()
                fact=deepcopy(snapshot);entries=fact['state']['execution']['seen_messages']
                key=self.fact_key(fact['state']);raw=json.loads(entries[key]);raw['happened_at']=1
                entries[key]=_json(raw);_inspect_ledger_message(entries[key])
                with self.assertRaisesRegex(ValueError,'fact lies in the future'):
                    L2MatchEngine.restore(fact,self.definitions)
                task=deepcopy(snapshot);execution=task['state']['execution'];raw=execution['pending_tasks'][0]
                raw['created_at']=1;execution['seen_messages'][raw['id']]=_json(raw)
                _inspect_ledger_message(execution['seen_messages'][raw['id']])
                with self.assertRaisesRegex(ValueError,'message creation lies in the future'):
                    L2MatchEngine.restore(task,self.definitions)
                self.assertEqual(L2MatchEngine.restore(snapshot,self.definitions).state,world.state)

    def test_same_tick_fact_phase_is_compared_to_current_cursor(self):
        state=enter_phase(self.world().state,1,20)
        validate_l2_state(state,self.definitions)
        key=self.fact_key(state);raw=json.loads(state['execution']['seen_messages'][key])
        for tick,phase in ((0,90),(1,10),(1,20)):
            candidate=deepcopy(state);event={**raw,'happened_at':tick,'phase':phase}
            candidate['execution']['seen_messages'][key]=_json(event)
            with self.subTest(tick=tick,phase=phase):validate_l2_state(candidate,self.definitions)
        future=deepcopy(state);event={**raw,'happened_at':1,'phase':30}
        future['execution']['seen_messages'][key]=_json(event)
        with self.assertRaisesRegex(ValueError,'fact lies in the future'):
            validate_l2_state(future,self.definitions)

    def test_future_historical_intent_cannot_enter_seen_ledger(self):
        state=self.world().state;execution=state['execution'];intent_id=_id(execution)
        intent=Intent.create(intent_id=intent_id,kind='void_death_candidate',created_at=1,
                             target_phase=60,payload={'player_id':'red_1','life_index':1,
                                                      'position':{'x':0,'z':49}})
        execution['seen_messages'][intent_id]=_json(intent.to_dict())
        with self.assertRaisesRegex(ValueError,'message creation lies in the future'):
            validate_l2_state(state,self.definitions,boundary=True)

    def test_new_future_task_fails_without_publishing_candidate(self):
        world=self.world();before=world.snapshot();state=world.state;plan=ChangeSet.from_state(state)
        generator_id=next(iter(state['generators']))
        task=ScheduledTask.create(task_id=plan.allocate(),kind='generator_spawn',created_at=1,
            execute_at=20,phase=25,source_order=0,
            payload={'generator_id':generator_id,'schedule_id':state['generators'][generator_id]['schedule_id']})
        plan.add_tasks.append(task)
        with self.assertRaisesRegex(ValueError,'message creation lies in the future'):world.commit(plan)
        self.assertEqual(world.snapshot(),before)


if __name__=='__main__': unittest.main()
