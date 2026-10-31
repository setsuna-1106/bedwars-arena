"""Oversized or deeply nested policy input must be rejected without world failure."""
import json
import random
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.actions import validate_envelope
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy


def nested_list(depth):
    value=[]
    for _ in range(depth): value=[value]
    return value


class L2InputLimitTests(unittest.TestCase):
    def packet(self,requests):
        return {'protocol_version':1,'match_id':'input-limit','player_id':'red_1',
                'decision_round_id':'r0','observed_tick':0,'life_index':1,'requests':requests}

    def test_utf8_envelope_size_boundary(self):
        packet=self.packet([{'request_id':'one','kind':'bad','payload':{'note':'猫'*20}}])
        size=len(json.dumps(packet,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=True).encode())
        players={'red_1':{}}
        self.assertIsNone(validate_envelope(packet,match_id='input-limit',players=players,max_bytes=size))
        self.assertEqual(validate_envelope(packet,match_id='input-limit',players=players,max_bytes=size-1),'MALFORMED')

    def test_deep_envelope_is_rejected(self):
        packet=self.packet([nested_list(20000)])
        self.assertEqual(validate_envelope(packet,match_id='input-limit',players={'red_1':{}},max_bytes=4096),'MALFORMED')

    def test_obviously_oversized_inputs_do_not_build_json(self):
        cyclic=[];cyclic.append(cyclic)
        for raw in ('x'*2_000_000,[0]*100_000,nested_list(20_000),cyclic):
            with self.subTest(kind=type(raw).__name__):
                with patch('bedwars_arena.interfaces.actions.json.dumps',side_effect=AssertionError('encoded')):
                    self.assertEqual(validate_envelope(self.packet([raw]),match_id='input-limit',
                                                       players={'red_1':{}},max_bytes=4096),'MALFORMED')

    def test_preflight_preserves_exact_envelope_results(self):
        rng=random.Random(638)
        leaves=[None,True,0,-3,1.5,'','猫','\n','"','\\']
        def value(depth):
            if not depth or rng.randrange(3)==0: return rng.choice(leaves)
            if rng.randrange(2): return [value(depth-1) for _ in range(rng.randrange(5))]
            return {str(i):value(depth-1) for i in range(rng.randrange(5))}
        for _ in range(120):
            packet=self.packet([value(4)])
            size=len(json.dumps(packet,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())
            for limit in (size-1,size,size+1):
                with patch('bedwars_arena.interfaces.actions._definitely_oversized_json',return_value=False):
                    baseline=validate_envelope(packet,match_id='input-limit',players={'red_1':{}},max_bytes=limit)
                self.assertEqual(validate_envelope(packet,match_id='input-limit',players={'red_1':{}},max_bytes=limit),baseline)

    def test_deep_policy_input_uses_fallback_and_replays(self):
        definitions=load_l2_definitions()
        world=L2MatchEngine.create(definitions,seed=97,limits=LIMITS,match_id='input-limit')
        policies={pid:Policy() for pid in world.state['players']}
        policies['red_1']=Policy(lambda obs,n:[nested_list(20000)])
        runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=1),policies,soft_timeout_ms=10000)
        result=runner.run()
        self.assertTrue(result['truncated']);self.assertIsNone(result['failure'])
        self.assertEqual(runner.rounds[0]['faults']['red_1']['reason'],'malformed_packet')
        self.assertEqual(len(runner.rounds[0]['replacements']),1)
        self.assertEqual(verify_trace(runner.trace(),definitions)['checked_ticks'],1)

    def test_encodable_bad_subrequest_does_not_reject_valid_sibling(self):
        definitions=load_l2_definitions()
        world=L2MatchEngine.create(definitions,seed=98,limits=LIMITS,match_id='input-limit')
        policies={pid:Policy() for pid in world.state['players']}
        turn={'request_id':'turn','kind':'turn','payload':{'x':1,'z':0}}
        requests=[nested_list(1500),turn]
        try: json.dumps(self.packet(requests),ensure_ascii=False,sort_keys=True,separators=(',',':'))
        except RecursionError: self.skipTest('This Python cannot encode the deeper valid envelope')
        policies['red_1']=Policy(lambda obs,n:requests)
        runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=1),policies,soft_timeout_ms=10000)
        result=runner.run();self.assertIsNone(result['failure'])
        self.assertNotIn('red_1',runner.rounds[0]['faults'])
        self.assertEqual(runner.rounds[0]['receipts'][0]['packet_errors'][0]['reason'],'MALFORMED')
        self.assertEqual(world.state['execution']['request_records']['red_1']['turn']['result']['status'],'applied')
        self.assertEqual(verify_trace(runner.trace(),definitions)['checked_ticks'],1)


if __name__=='__main__': unittest.main()
