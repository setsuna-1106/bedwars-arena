"""Cached immutable task content never replaces current-world validation."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import _inspect_ledger_message, _message_cache, validate_l2_state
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
