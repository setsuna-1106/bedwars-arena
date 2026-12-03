"""Cached immutable task content never replaces current-world validation."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import _L2ValidationCache, _inspect_ledger_message, _message_cache, validate_l2_state
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.scheduler import _json
from test_l2_life import LIMITS


class L2PendingTaskCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def state(self):
        return L2MatchEngine.create(self.definitions,seed=179,limits=LIMITS,match_id='pending-cache').state

    def validate(self,state):
        validate_l2_state(state,self.definitions,boundary=True)

    def test_mutating_pending_task_is_rejected_after_cache_warmup(self):
        state=self.state();self.validate(state)
        changed=deepcopy(state);changed['execution']['pending_tasks'][0]['payload']['schedule_id']='other'
        with self.assertRaisesRegex(ValueError,'task time or ledger'):self.validate(changed)
        malformed=deepcopy(state);malformed['execution']['pending_tasks'][0]['source_order']=0.0
        with self.assertRaises(ValueError):self.validate(malformed)
        reordered=deepcopy(state);reordered['execution']['pending_tasks'].reverse()
        with self.assertRaisesRegex(ValueError,'pending task order'):self.validate(reordered)
        self.validate(state)

    def test_cached_task_payload_is_detached_and_world_link_is_rechecked(self):
        state=self.state();self.validate(state)
        raw=state['execution']['pending_tasks'][0];encoded=state['execution']['seen_messages'][raw['id']]
        cached=_inspect_ledger_message(encoded)[-1]
        payload=cached.payload;payload.clear()
        self.assertNotEqual(cached.payload,payload);self.validate(state)
        changed=deepcopy(state);task=changed['execution']['pending_tasks'][0]
        task['payload']['schedule_id']='other'
        changed['execution']['seen_messages'][task['id']]=_json(task)
        with self.assertRaisesRegex(ValueError,'Generator missing schedule'):self.validate(changed)

    def test_reused_task_rows_recheck_the_ledger_fingerprint(self):
        state = self.state()
        cache = _L2ValidationCache()
        validate_l2_state(state,self.definitions,boundary=True,_cache=cache)
        raw = state['execution']['pending_tasks'][0]
        tampered = {**raw,'payload':{'unrelated':True}}
        ledger = {**state['execution']['seen_messages'],raw['id']:_json(tampered)}
        queue = state['execution']['pending_tasks']
        for current in (queue, queue.copy()):
            changed = {**state,'execution':{**state['execution'],'seen_messages':ledger,
                                            'pending_tasks':current}}
            with self.subTest(same_queue=current is queue), self.assertRaisesRegex(ValueError,'Invalid task time or ledger'):
                validate_l2_state(changed,self.definitions,boundary=True,_cache=cache)
        validate_l2_state(state,self.definitions,boundary=True,_cache=cache)

    def test_entity_schedule_is_rechecked_when_its_binding_changes(self):
        state = L2MatchEngine.create(self.definitions,seed=179,limits=LIMITS,
            preset={'ground_items':[{'item_key':'iron','quantity':1,'x':1,'z':1}]}).state
        cache = _L2ValidationCache()
        validate_l2_state(state,self.definitions,boundary=True,_cache=cache)
        entity_id,entity = next(iter(state['entities'].items()))
        execution = state['execution']
        tasks = execution['pending_tasks']
        task = next(row for row in tasks if row['kind']=='expire_ground_item')
        changed_entity = {**entity,'expires_at':entity['expires_at']+1}
        changes = {
            'entity': {**state,'entities':{entity_id:changed_entity}},
            'queue': {**state,'execution':{**execution,'pending_tasks':[row for row in tasks if row is not task]}},
            'cancellations': {**state,'execution':{**execution,'cancelled':[task['id']]}},
        }
        for source,changed in changes.items():
            with self.subTest(source=source), self.assertRaisesRegex(ValueError,'Entity missing matching schedule'):
                validate_l2_state(changed,self.definitions,boundary=True,_cache=cache)
        validate_l2_state(state,self.definitions,boundary=True,_cache=cache)

    def test_task_binding_index_counts_equivalent_active_tasks(self):
        world = L2MatchEngine.create(self.definitions,seed=179,limits=LIMITS,
            preset={'ground_items':[{'item_key':'iron','quantity':1,'x':1,'z':1}]})
        state = world.state
        execution = state['execution']
        tasks = execution['pending_tasks']
        original = next(raw for raw in tasks if raw['kind']=='expire_ground_item')
        duplicate = {**original,'id':f"i{execution['next_id']:016x}"}
        ordered = sorted([*tasks,duplicate],key=lambda row: (row['execute_at'],row['phase'],
                                                            row['source_order'],row['id']))
        execution = {**execution,'pending_tasks':ordered,'next_id':execution['next_id']+1,
                     'seen_messages':{**execution['seen_messages'],duplicate['id']:_json(duplicate)}}
        state = {**state,'execution':execution}
        cache = _L2ValidationCache()
        for queue in (ordered,[row for row in ordered if row is not original]):
            candidate = {**state,'execution':{**execution,'pending_tasks':queue}}
            reports = []
            for prior in (None,cache):
                with geometry_work(100_000,revision=3) as meter:
                    validate_l2_state(candidate,self.definitions,boundary=True,_cache=prior)
                reports.append(meter.report())
            self.assertEqual(*reports)
        missing = [row for row in ordered if row is not original and row is not duplicate]
        with self.assertRaisesRegex(ValueError,'Entity missing matching schedule'):
            validate_l2_state({**state,'execution':{**execution,'pending_tasks':missing}},
                              self.definitions,boundary=True,_cache=cache)

    def test_oversize_task_content_is_validated_without_cached_object(self):
        task=ScheduledTask.create(task_id='task-large',kind='example',created_at=0,execute_at=1,
                                  phase=25,source_order=0,payload={'text':'猫'*600})
        encoded=_json(task.to_dict())
        with patch.dict(_message_cache,{},clear=True):
            parsed=_inspect_ledger_message(encoded)[-1]
            self.assertEqual(parsed,task)
            self.assertIsNot(parsed,task)
            self.assertNotIn(encoded,_message_cache)


if __name__=='__main__':unittest.main()
