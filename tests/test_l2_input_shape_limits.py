"""L2 input shape limits preserve deduplication and independent receipts."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.interfaces.actions import fingerprint
from bedwars_arena.interfaces import l2_actions
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_runner import Policy
from test_l2_snapshot_limit import snapshot_limits


def input_shape_limits():
    return {**snapshot_limits(),'schema_version':8,'input_shape_limits':{
        'requests_per_packet':16,'payload_depth':4,'container_items':32,
        'string_utf8_bytes':256,'request_utf8_bytes':1024}}


class L2InputShapeLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def world(self,limits=None):
        return L2MatchEngine.create(self.definitions,seed=173,limits=limits or input_shape_limits(),
                                    match_id='input-shape')

    def packet(self,pid,requests):
        return {'protocol_version':1,'match_id':'input-shape','player_id':pid,'decision_round_id':'r0',
                'observed_tick':0,'life_index':1,'requests':requests}

    @staticmethod
    def turn(rid='turn'):
        return {'request_id':rid,'kind':'turn','payload':{'x':1,'z':0}}

    def test_schema_requires_every_limit_and_rejects_formal(self):
        limits=input_shape_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['input_shape_limits']['payload_depth'];cases.append(missing)
        extra=deepcopy(limits);extra['input_shape_limits']['unknown']=1;cases.append(extra)
        boolean=deepcopy(limits);boolean['input_shape_limits']['container_items']=True;cases.append(boolean)
        negative=deepcopy(limits);negative['input_shape_limits']['request_utf8_bytes']=-1;cases.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for candidate in cases:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):validate_limits(candidate)

    def test_request_boundaries_use_utf8_and_cached_limits_are_rechecked(self):
        request={'request_id':'猫','kind':'break_block','payload':{'reference':'猫猫猫'}}
        depth,items,string_bytes,request_bytes=l2_actions._shape_metrics(request)
        exact={'requests_per_packet':2,'payload_depth':depth,'container_items':items,
               'string_utf8_bytes':string_bytes,'request_utf8_bytes':request_bytes}
        self.assertEqual((depth,items,string_bytes),(1,1,9))
        self.assertIsNone(l2_actions.shape_error(request,exact))
        encoded=fingerprint(self.packet('red_1',[request]),request)
        self.assertIsNone(l2_actions.accepted_shape_error(encoded,exact))
        for name in ('payload_depth','container_items','string_utf8_bytes','request_utf8_bytes'):
            limited=deepcopy(exact);limited[name]-=1
            with self.subTest(name=name):
                self.assertEqual(l2_actions.shape_error(request,limited),'MALFORMED')
                self.assertEqual(l2_actions.accepted_shape_error(encoded,limited),'MALFORMED')
        nested={'request_id':'n','kind':'turn','payload':{'a':{'b':[1,2]}}}
        self.assertEqual(l2_actions._shape_metrics(nested)[:2],(3,2))

    def test_shape_cache_is_bounded_and_long_fingerprints_bypass_it(self):
        limits=input_shape_limits()['input_shape_limits']
        requests=[self.turn(f'request-{index}') for index in range(12)]
        encoded=[fingerprint(self.packet('red_1',[request]),request) for request in requests]
        long_request={'request_id':'r'*128,'kind':'break_block','payload':{'reference':'b'*128}}
        packet=self.packet('red_1',[long_request]);packet['match_id']='m'*128;packet['decision_round_id']='d'*128
        large=fingerprint(packet,long_request);self.assertGreater(len(large),l2_actions._SHAPE_CACHE_MAX_CHARS)
        with patch.dict(l2_actions._accepted_shape_cache,{},clear=True),patch.object(l2_actions,'_SHAPE_CACHE_MAX_ENTRIES',2):
            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertEqual(list(pool.map(lambda value:l2_actions.accepted_shape_error(value,limits),encoded)),
                                 [None]*len(encoded))
            self.assertLessEqual(len(l2_actions._accepted_shape_cache),2)
            self.assertIsNone(l2_actions.accepted_shape_error(large,limits))
            self.assertNotIn(large,l2_actions._accepted_shape_cache)

    def test_packet_count_rejection_does_not_change_other_player(self):
        limits=input_shape_limits();limits['input_shape_limits']['requests_per_packet']=1
        world=self.world(limits);world.open_round('r0')
        replies=world.receive_actions_batch([self.packet('red_1',[self.turn('a'),self.turn('b')]),
                                            self.packet('blue_1',[self.turn('c')])])
        self.assertEqual(replies[0]['packet_errors'][0]['reason'],'MALFORMED')
        self.assertEqual(replies[1]['request_results'][0]['status'],'accepted')
        state=world.state
        self.assertEqual(state['execution']['round']['submitted'],['blue_1'])
        self.assertNotIn('red_1',state['execution']['request_records'])

    def test_bad_subrequest_is_independent_and_retries_remain_idempotent(self):
        limits=input_shape_limits();limits['input_shape_limits']['string_utf8_bytes']=10
        world=self.world(limits);world.open_round('r0')
        bad={'request_id':'bad','kind':'break_block','payload':{'reference':'猫猫猫猫'}}
        packet=self.packet('red_1',[self.turn('good'),bad])
        receipt=world.receive_actions(packet)
        self.assertEqual([(item['request_id'],item['status'],item['reason']) for item in receipt['request_results']],
                         [('bad','rejected','MALFORMED'),('good','accepted','OK')])
        before=world.state;self.assertEqual(world.receive_actions(packet),receipt);self.assertEqual(world.state,before)
        changed=deepcopy(packet);changed['requests'][0]['payload']['x']=0
        changed['requests'][0]['payload']['z']=1
        retry=world.receive_actions(changed)
        self.assertEqual(next(item for item in retry['request_results'] if item['request_id']=='good')['reason'],
                         'DUPLICATE_ID_CONFLICT')

    def test_restore_rechecks_accepted_history_under_current_limits(self):
        world=self.world();world.open_round('r0')
        packets=[self.packet(pid,[self.turn()] if pid=='red_1' else []) for pid in world.state['players']]
        world.receive_actions_batch(packets);world.seal_round();world.step()
        snapshot=world.snapshot()
        size=l2_actions._shape_metrics(self.turn())[3]
        snapshot['state']['execution_limits']['input_shape_limits']['request_utf8_bytes']=size-1
        with self.assertRaisesRegex(ValueError,'Accepted request exceeds'):
            L2MatchEngine.restore(snapshot,self.definitions)

    def test_generous_limits_preserve_match_observations_and_replay(self):
        runners=[]
        for limits in (snapshot_limits(),input_shape_limits()):
            world=self.world(limits);match=L2MatchBoundary(world,episode_limit_ticks=2)
            policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
            policies['red_1']=Policy(lambda _obs,n:[self.turn(f'turn-{n}')])
            runner=L2MatchRunner(match,policies,soft_timeout_ms=10000);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],2)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second)
        self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([frame['events'] for frame in runners[0].frames],
                         [frame['events'] for frame in runners[1].frames])


if __name__=='__main__':unittest.main()
