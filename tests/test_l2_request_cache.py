"""Cached request metadata must not weaken contextual ledger checks."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.interfaces import actions
from test_l2_life import LIMITS


class L2RequestCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def state(self):
        world=L2MatchEngine.create(self.definitions,seed=111,limits=LIMITS,match_id='request-cache')
        world.open_round('r0')
        packet={'protocol_version':1,'match_id':'request-cache','player_id':'red_1',
                'decision_round_id':'r0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':'turn','kind':'turn','payload':{'x':1,'z':0}},
                            {'request_id':'move','kind':'move','payload':{'x':1,'z':0}},
                            {'request_id':'cancel','kind':'cancel','payload':{'channel':'interaction'}}]}
        world.receive_actions(packet)
        return world.state

    def validate(self,state):
        return validate_l2_state(state,self.definitions,boundary=True)

    @staticmethod
    def encode(raw):
        return json.dumps(raw,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=True)

    def test_cached_bindings_and_pending_content_are_rechecked(self):
        state=self.state();self.validate(state)
        original=state['execution']['request_records']['red_1']['turn']['fingerprint']
        mutations=[('player_id','blue_1'),('match_id','other'),('decision_round_id','other'),
                   ('observed_tick',True),('life_index',0)]
        for field,value in mutations:
            altered=deepcopy(state);raw=json.loads(original);raw[field]=value
            altered['execution']['request_records']['red_1']['turn']['fingerprint']=self.encode(raw)
            for _ in range(2):
                with self.subTest(field=field),self.assertRaisesRegex(ValueError,'Invalid request fingerprint'):
                    self.validate(altered)
        altered=deepcopy(state);raw=json.loads(original);raw['request']['request_id']='another'
        altered['execution']['request_records']['red_1']['turn']['fingerprint']=self.encode(raw)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError,'Invalid request fingerprint'):self.validate(altered)
        altered=deepcopy(state);raw=json.loads(original);raw['request']['payload']={'x':0,'z':1}
        altered['execution']['request_records']['red_1']['turn']['fingerprint']=self.encode(raw)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError,'Pending request differs'):self.validate(altered)
        aliased=deepcopy(state);record=deepcopy(aliased['execution']['request_records']['red_1']['turn'])
        record['result']['request_id']='copy';aliased['execution']['request_records']['red_1']['copy']=record
        with self.assertRaisesRegex(ValueError,'Invalid request fingerprint'):self.validate(aliased)
        self.validate(state)

    def test_cache_bound_under_concurrent_validation(self):
        state=self.state()
        with patch.dict(actions._fingerprint_cache,{},clear=True),patch.object(actions,'_FINGERPRINT_CACHE_MAX_ENTRIES',2):
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(self.validate,[state]*8))
            self.assertEqual(len(actions._fingerprint_cache),2)

    def test_large_and_noncanonical_fingerprints_are_handled(self):
        state=self.state();encoded=state['execution']['request_records']['red_1']['turn']['fingerprint']
        raw=json.loads(encoded);raw['extra']='猫'*600;large=self.encode(raw)
        self.assertTrue(512<len(large)<1024)
        with patch.dict(actions._fingerprint_cache,{},clear=True):
            self.assertEqual(actions._inspect_request_fingerprint(large)[:4],
                             ('red_1','request-cache','r0','turn'))
            self.assertNotIn(large,actions._fingerprint_cache)
            with self.assertRaisesRegex(ValueError,'Invalid request fingerprint'):
                actions._inspect_request_fingerprint(' '+encoded)
        raw.pop('extra');raw['request']['payload']['invalid']=float('nan')
        self.assertEqual(actions._inspect_request_fingerprint(self.encode(raw))[:4],
                         ('red_1','request-cache','r0','turn'))


if __name__=='__main__': unittest.main()
