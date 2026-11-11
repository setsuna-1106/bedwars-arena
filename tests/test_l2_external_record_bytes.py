"""Reserve cumulative external-record bytes before accepting a retry or late input."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner, _external_issue, _external_record_reservation
from test_l2_round_record_bytes import round_byte_limits
from test_l2_runner import Policy, StatefulPolicy


def external_byte_limits():
    return {**round_byte_limits(),'schema_version':15,'external_record_utf8_bytes':100000000}


class L2ExternalRecordByteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self,policy=Policy):
        return {row['player_id']:policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,*,policy=Policy):
        world=L2MatchEngine.create(self.definitions,seed=233,limits=limits or external_byte_limits(),match_id='external-bytes')
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=3),self.policies(policy),
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)

    @staticmethod
    def packet(request_id='late'):
        return {'protocol_version':1,'match_id':'external-bytes','player_id':'red_1',
                'decision_round_id':'round-0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':request_id,'kind':'turn','payload':{'x':1,'z':0}}]}

    def receive(self,runner,request_id='late'):
        return runner.receive_recorded(self.packet(request_id),bound_player_id='red_1')

    def test_schema_requires_nonnegative_explicit_budget(self):
        limits=external_byte_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['external_record_utf8_bytes'];cases.append(missing)
        boolean=deepcopy(limits);boolean['external_record_utf8_bytes']=True;cases.append(boolean)
        negative=deepcopy(limits);negative['external_record_utf8_bytes']=-1;cases.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for value in cases:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_limits(value)

    def test_reservation_fails_before_encoding_or_receiving(self):
        limits=external_byte_limits();reserve=_external_record_reservation(limits)
        limits['external_record_utf8_bytes']=reserve-1
        runner=self.runner(limits);before=runner.match.snapshot()
        with patch('bedwars_arena.runner.l2_match.encode_packet',side_effect=AssertionError('encoded')):
            with self.assertRaisesRegex(ValueError,'reservation utf8_bytes'):self.receive(runner)
        self.assertEqual(runner.match.snapshot(),before);self.assertEqual(runner.external_inputs,[])
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_exact_reservation_and_checkpoint_recovery(self):
        baseline=self.runner(policy=StatefulPolicy);self.receive(baseline);size=_bytes(baseline.external_inputs[0])
        limits=external_byte_limits();reserve=_external_record_reservation(limits)
        limits['external_record_utf8_bytes']=reserve+size-1
        runner=self.runner(limits,policy=StatefulPolicy);first=self.receive(runner)
        self.assertEqual(runner._external_record_bytes,size)
        restored=L2MatchRunner.restore_checkpoint(runner.checkpoint(),self.definitions,self.policies(StatefulPolicy))
        self.assertEqual(restored._external_record_bytes,size)
        with self.assertRaisesRegex(ValueError,'reservation utf8_bytes'):self.receive(restored)
        trace=restored.trace();self.assertEqual(trace['external_inputs'][0]['receipt'],first)
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])
        wrong=deepcopy(trace);wrong['summary']['failure']['message']='invented'
        with self.assertRaises(ReplayMismatch):verify_trace(wrong,self.definitions)
        exact=external_byte_limits();exact['external_record_utf8_bytes']=reserve+size
        runner=self.runner(exact);self.receive(runner);self.receive(runner)
        with self.assertRaisesRegex(ValueError,'reservation utf8_bytes'):self.receive(runner)
        self.assertEqual(len(runner.external_inputs),2)
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_record_count_precedes_byte_reservation(self):
        limits=external_byte_limits();limits['external_record_utf8_bytes']=0
        limits['input_record_counts']['external_inputs']=0
        runner=self.runner(limits)
        with self.assertRaisesRegex(ValueError,'external_inputs record count'):self.receive(runner)
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_unicode_request_results_are_counted_in_utf8(self):
        runner=self.runner();packet=self.packet()
        packet['requests']=[{'request_id':'猫'*8+str(i),'kind':'turn','payload':{'x':1,'z':0}} for i in range(16)]
        receipt=runner.receive_recorded(packet,bound_player_id='red_1')
        self.assertEqual(len(receipt['request_results']),16)
        self.assertEqual(runner._external_record_bytes,_bytes(runner.external_inputs[0]))
        self.assertLessEqual(runner._external_record_bytes,_external_record_reservation(external_byte_limits()))
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)

    def test_large_exception_is_digest_recorded_and_reproduced(self):
        runner=self.runner();error=RuntimeError('猫'*100000)
        with patch('bedwars_arena.runner.l2_match._receive_bound_input',side_effect=error):
            with self.assertRaises(RuntimeError):self.receive(runner)
        trace=runner.trace();issue=trace['external_inputs'][0]['error']
        self.assertEqual(issue['type'],'ExternalErrorDigest');self.assertTrue(issue['message'].startswith('sha256:'))
        self.assertLess(_bytes(trace['external_inputs'][0]),_external_record_reservation(external_byte_limits()))
        with patch('bedwars_arena.replay.l2_verify._receive_bound_input',side_effect=RuntimeError('猫'*100000)):
            self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])
        sanitized=_external_issue(RuntimeError('invalid\ud800'),16384)
        self.assertEqual(sanitized['message'],'invalid\\ud800')

    def test_snapshot_failure_keeps_external_record_within_quota(self):
        baseline=self.runner();baseline.decision_step()
        self.receive(baseline,'late-1');before=_bytes(baseline.match.snapshot())
        self.receive(baseline,'late-2');after=_bytes(baseline.match.snapshot())
        limits=external_byte_limits();limits['match_snapshot_utf8_bytes']=(before+after)//2
        runner=self.runner(limits);runner.decision_step();self.receive(runner,'late-1');prior=runner.match.snapshot()
        with self.assertRaisesRegex(WorldFault,'snapshot utf8_bytes'):self.receive(runner,'late-2')
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],prior)
        self.assertEqual(runner._external_record_bytes,sum(_bytes(row) for row in trace['external_inputs']))
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=1)['failure_reproduced'])

    def test_internal_reservation_bug_retains_received_input_for_diagnosis(self):
        runner=self.runner()
        with patch('bedwars_arena.runner.l2_match._external_record_reservation',return_value=1):
            with self.assertRaisesRegex(ValueError,'internal reservation'):self.receive(runner)
        self.assertEqual(len(runner.external_inputs),1);self.assertIsNotNone(runner.external_inputs[0]['receipt'])
        self.assertEqual(runner.failure['stage'],'external_recording')
        with self.assertRaisesRegex(ValueError,'cannot yet be replay-verified'):verify_trace(runner.trace(),self.definitions)

    def test_generous_budget_preserves_existing_behavior(self):
        runners=[]
        for limits in (round_byte_limits(),external_byte_limits()):
            runner=self.runner(limits);self.receive(runner);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners);second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second);self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual(runners[0].external_inputs,runners[1].external_inputs)


if __name__=='__main__':unittest.main()
