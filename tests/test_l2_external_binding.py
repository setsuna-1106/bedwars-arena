"""External retries use a trusted seat binding, not a claimed packet identity."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_input_record_counts import input_record_limits
from test_l2_runner import Policy, StatefulPolicy


def binding_limits():
    return {**input_record_limits(),'schema_version':12,'external_input_binding':'trusted_seat_v1'}


class L2ExternalBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self,policy=Policy):
        return {row['player_id']:policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,*,policy=Policy):
        world=L2MatchEngine.create(self.definitions,seed=199,limits=limits or binding_limits(),match_id='seat-binding')
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=3),self.policies(policy),
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)

    @staticmethod
    def packet(player_id='red_1',request_id='late'):
        return {'protocol_version':1,'match_id':'seat-binding','player_id':player_id,
                'decision_round_id':'round-0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':request_id,'kind':'turn','payload':{'x':1,'z':0}}]}

    def test_schema_requires_explicit_known_binding(self):
        limits=binding_limits();self.assertEqual(validate_limits(limits),limits)
        candidates=[]
        missing=deepcopy(limits);del missing['external_input_binding'];candidates.append(missing)
        wrong=deepcopy(limits);wrong['external_input_binding']='packet_claim';candidates.append(wrong)
        boolean=deepcopy(limits);boolean['external_input_binding']=True;candidates.append(boolean)
        formal=deepcopy(limits);formal['purpose']='formal';candidates.append(formal)
        for candidate in candidates:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):validate_limits(candidate)

    def test_missing_or_unknown_adapter_seat_cannot_consume_a_slot(self):
        runner=self.runner();before=runner.match.snapshot()
        for binding in (None,'nobody',True):
            with self.subTest(binding=binding),self.assertRaisesRegex(ValueError,'trusted external player'):
                runner.receive_recorded(self.packet(),bound_player_id=binding)
        self.assertEqual(runner.external_inputs,[]);self.assertEqual(runner.match.snapshot(),before)
        self.assertIsNone(runner.failure)
        legacy=self.runner(input_record_limits())
        with self.assertRaisesRegex(ValueError,'not enabled'):
            legacy.receive_recorded(self.packet(),bound_player_id='red_1')

    def test_spoofed_player_cannot_change_another_seats_ledger(self):
        runner=self.runner();runner.decision_step();before=runner.match.snapshot()
        packet=self.packet('blue_1');receipt=runner.receive_recorded(packet,bound_player_id='red_1')
        self.assertEqual(receipt,{'request_results':[],
                                  'packet_errors':[{'reason':'INVALID_BINDING','decision_round_id':None}]})
        self.assertEqual(runner.match.snapshot(),before)
        self.assertNotIn('late',runner.match.state['execution']['request_records'].get('blue_1',{}))
        receipt=runner.receive_recorded(packet,bound_player_id='blue_1')
        self.assertEqual(receipt['request_results'][0]['reason'],'ROUND_CLOSED')
        self.assertIn('late',runner.match.state['execution']['request_records']['blue_1'])
        retry=runner.receive_recorded(packet,bound_player_id='blue_1')
        self.assertEqual(retry['request_results'],receipt['request_results'])
        runner.run();trace=runner.trace()
        self.assertEqual([item['bound_player_id'] for item in trace['external_inputs']],['red_1','blue_1','blue_1'])
        self.assertEqual(verify_trace(trace,self.definitions,from_tick=1)['checked_ticks'],2)
        forged=deepcopy(trace);forged['external_inputs'][0]['bound_player_id']='blue_1'
        with self.assertRaises(ReplayMismatch):verify_trace(forged,self.definitions)

    def test_spoof_does_not_hide_an_existing_world_fault(self):
        runner=self.runner();runner.world._fault='pre-existing fault'
        with self.assertRaises(WorldFault):
            runner.receive_recorded(self.packet('blue_1'),bound_player_id='red_1')
        self.assertEqual(runner.failure['stage'],'external_input')
        self.assertEqual(runner.external_inputs[-1]['error']['type'],'WorldFault')

    def test_invalid_envelopes_keep_protocol_results_and_replay(self):
        runner=self.runner();runner.decision_step()
        unsupported=self.packet('blue_1');unsupported['protocol_version']=2
        receipt=runner.receive_recorded(unsupported,bound_player_id='red_1')
        self.assertEqual(receipt['packet_errors'][0]['reason'],'UNSUPPORTED_PROTOCOL')
        invalid=self.packet();invalid['requests'][0]['payload']['x']=object()
        receipt=runner.receive_recorded(invalid,bound_player_id='red_1')
        self.assertEqual(receipt['packet_errors'][0]['reason'],'MALFORMED')
        self.assertEqual(runner.external_inputs[-1]['packet'],{'invalid_envelope':True})
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)

    def test_binding_and_retry_records_survive_checkpoint(self):
        runner=self.runner(policy=StatefulPolicy);runner.decision_step()
        packet=self.packet();receipt=runner.receive_recorded(packet,bound_player_id='red_1')
        restored=L2MatchRunner.restore_checkpoint(runner.checkpoint(),self.definitions,self.policies(StatefulPolicy))
        retry=restored.receive_recorded(packet,bound_player_id='red_1')
        self.assertEqual(retry['request_results'],receipt['request_results'])
        restored.run();self.assertEqual(verify_trace(restored.trace(),self.definitions)['checked_ticks'],3)

    def test_invalid_binding_cannot_consume_exhausted_seat_slot(self):
        limits=binding_limits();limits['input_record_counts']['external_inputs']=0
        runner=self.runner(limits)
        with self.assertRaisesRegex(ValueError,'trusted external player'):
            runner.receive_recorded(self.packet())
        self.assertIsNone(runner.failure)
        with self.assertRaisesRegex(ValueError,'external_inputs record count'):
            runner.receive_recorded(self.packet(),bound_player_id='red_1')
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_generous_binding_preserves_ordinary_match(self):
        runners=[]
        for limits in (input_record_limits(),binding_limits()):
            runner=self.runner(limits);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second);self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([frame['events'] for frame in runners[0].frames],
                         [frame['events'] for frame in runners[1].frames])


if __name__=='__main__':unittest.main()
