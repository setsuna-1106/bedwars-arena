"""Cached immutable message metadata must not weaken world validation."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from bedwars_arena.core import l2_state
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.messages import FactEvent
from bedwars_arena.core.scheduler import _json
from test_l2_life import LIMITS


class L2LedgerCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def state(self):
        return L2MatchEngine.create(self.definitions,seed=109,limits=LIMITS,match_id='ledger-cache').state

    def validate(self,state):
        return l2_state.validate_l2_state(state,self.definitions,boundary=True)

    def test_cached_messages_still_check_identity_cause_and_commit_collisions(self):
        state=self.state();self.validate(state)
        entries=state['execution']['seen_messages'];ids=list(entries)
        task_id=next(key for key,value in entries.items() if json.loads(value)['category']=='task')
        fact_id=next(key for key,value in entries.items() if json.loads(value)['category']=='fact')
        mismatched=deepcopy(state)
        mismatched['execution']['seen_messages'][ids[1]]=entries[ids[0]]
        with self.assertRaisesRegex(ValueError,'message ledger'):self.validate(mismatched)
        invalid=deepcopy(state);raw=json.loads(entries[task_id]);raw['version']=2
        invalid['execution']['seen_messages'][task_id]=_json(raw)
        with self.assertRaises(ValueError):self.validate(invalid)
        missing=deepcopy(state);raw=json.loads(entries[task_id]);raw['caused_by']={'category':'task','id':'missing'}
        missing['execution']['seen_messages'][task_id]=_json(raw)
        with self.assertRaisesRegex(ValueError,'Unknown message cause'):self.validate(missing)
        collision=deepcopy(state);raw=json.loads(entries[fact_id]);raw['commit_id']=task_id
        collision['execution']['seen_messages'][fact_id]=_json(raw)
        with self.assertRaisesRegex(ValueError,'ID collision'):self.validate(collision)
        self.validate(state)

    def test_cache_has_a_fixed_bound_under_concurrent_validation(self):
        state=self.state()
        with patch.dict(l2_state._message_cache,{},clear=True),patch.object(l2_state,'_MESSAGE_CACHE_MAX_ENTRIES',3):
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(self.validate,[state]*8))
            self.assertEqual(len(l2_state._message_cache),3)
        self.validate(state)

    def test_large_valid_message_is_checked_without_entering_cache(self):
        fact=FactEvent.create(fact_id='i0000000000000001',commit_id='i0000000000000002',
                             kind='large',happened_at=0,phase=0,payload={'text':'猫'*600})
        encoded=_json(fact.to_dict())
        self.assertTrue(512<len(encoded)<1024)
        with patch.dict(l2_state._message_cache,{},clear=True):
            self.assertEqual(l2_state._inspect_ledger_message(encoded)[:3],
                             (fact.fact_id,'fact',fact.commit_id))
            self.assertNotIn(encoded,l2_state._message_cache)


if __name__=='__main__': unittest.main()
