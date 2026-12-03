"""Cached immutable message metadata must not weaken world validation."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from bedwars_arena.core import l2_state
from bedwars_arena.core.l2_capacity import _HistorySizes, _appended_message_items, _bytes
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

    def test_appended_ledger_still_checks_old_instance_and_commit_ids(self):
        state = self.state()
        execution = state['execution']
        ledger = execution['seen_messages']
        cache = l2_state._L2ValidationCache()
        l2_state.validate_l2_state(state,self.definitions,boundary=True,_cache=cache)
        terrain_id = next(iter(state['terrain'].values()))['instance_id']
        old_message_id = next(iter(ledger))
        new_id = f"i{execution['next_id']:016x}"
        for fact_id,commit_id in ((terrain_id,new_id),(new_id,old_message_id)):
            fact = FactEvent.create(fact_id=fact_id,commit_id=commit_id,kind='test_event',
                                    happened_at=0,phase=0,payload={})
            changed = {**execution,'next_id':execution['next_id']+1,
                       'seen_messages':{**ledger,fact_id:_json(fact.to_dict())},'log_cursor':execution['log_cursor']+1}
            candidate = {**state,'execution':changed}
            with self.assertRaisesRegex(ValueError,'ID collision'):
                l2_state.validate_l2_state(candidate,self.definitions,boundary=True,
                                          _cache=cache,_ledger_parent=ledger)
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

    def test_large_message_ledger_suffix_preserves_insertion_order(self):
        prior = {str(index): '' for index in range(256)}
        rows = {**prior, 'last-z': '猫', 'last-a': 'escape\n'}
        self.assertEqual(list(_appended_message_items(rows, len(prior))),
                         [('last-z', '猫'), ('last-a', 'escape\n')])
        sizes = _HistorySizes()
        self.assertEqual(sizes.messages(prior,None),_bytes(prior))
        self.assertEqual(sizes.messages(rows,prior),_bytes(rows))
        # An unfamiliar mapping can define its insertion-order walk.
        class ReverseItems(dict):
            def items(self):
                return reversed(super().items())

        self.assertEqual(list(_appended_message_items(ReverseItems(rows), len(prior))),
                         [('1', ''), ('0', '')])

if __name__=='__main__': unittest.main()
