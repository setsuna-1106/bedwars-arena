"""Reserve cumulative round-record bytes before observing or accepting input."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner, _round_record_reservation
from test_l2_input_capture_limit import capture_limits
from test_l2_runner import Policy, StatefulPolicy


def round_byte_limits():
    return {**capture_limits(),'schema_version':14,'round_record_utf8_bytes':1000000000}


class L2RoundRecordByteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self,policy=Policy):
        return {row['player_id']:policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,*,policy=Policy,policies=None,interval=1):
        world=L2MatchEngine.create(self.definitions,seed=227,limits=limits or round_byte_limits(),match_id='round-bytes')
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=4,decision_interval=interval),
                             policies or self.policies(policy),soft_timeout_ms=10000,snapshot_interval_ticks=1)

    def test_schema_requires_nonnegative_explicit_byte_budget(self):
        limits=round_byte_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['round_record_utf8_bytes'];cases.append(missing)
        boolean=deepcopy(limits);boolean['round_record_utf8_bytes']=True;cases.append(boolean)
        negative=deepcopy(limits);negative['round_record_utf8_bytes']=-1;cases.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for value in cases:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_limits(value)

    def test_reservation_fails_before_open_or_policy_callbacks(self):
        limits=round_byte_limits();reserve=_round_record_reservation(limits,12)
        limits['round_record_utf8_bytes']=reserve-1
        runner=self.runner(limits);initial=runner.match.snapshot()
        with self.assertRaisesRegex(ValueError,'reservation utf8_bytes'):runner.decision_step()
        self.assertEqual(runner.match.snapshot(),initial)
        self.assertTrue(all(not policy.seen for policy in runner.policies.values()))
        trace=runner.trace();self.assertEqual(trace['rounds'],[])
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_exact_reservation_and_later_failure_replay(self):
        baseline=self.runner();baseline.decision_step();size=_bytes(baseline.rounds[0])
        limits=round_byte_limits();reserve=_round_record_reservation(limits,12)
        limits['round_record_utf8_bytes']=reserve+size-1
        runner=self.runner(limits);runner.decision_step()
        self.assertEqual(runner._round_record_bytes,size)
        with self.assertRaisesRegex(ValueError,'reservation utf8_bytes'):runner.decision_step()
        trace=runner.trace();self.assertEqual((len(trace['rounds']),len(trace['frames'])),(1,1))
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=1)['failure_reproduced'])
        wrong=deepcopy(trace);wrong['summary']['failure']['message']='invented'
        with self.assertRaises(ReplayMismatch):verify_trace(wrong,self.definitions)
        exact=round_byte_limits();exact['round_record_utf8_bytes']=reserve+size
        runner=self.runner(exact);runner.decision_step();runner.decision_step()
        with self.assertRaisesRegex(ValueError,'reservation utf8_bytes'):runner.decision_step()
        self.assertEqual(len(runner.rounds),2)
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_checkpoint_rebuilds_accumulated_utf8_size(self):
        baseline=self.runner(policy=StatefulPolicy);baseline.decision_step();size=_bytes(baseline.rounds[0])
        limits=round_byte_limits();reserve=_round_record_reservation(limits,12)
        limits['round_record_utf8_bytes']=reserve+size-1
        runner=self.runner(limits,policy=StatefulPolicy);runner.decision_step()
        restored=L2MatchRunner.restore_checkpoint(runner.checkpoint(),self.definitions,self.policies(StatefulPolicy))
        self.assertEqual(restored._round_record_bytes,sum(_bytes(row) for row in restored.rounds))
        with self.assertRaisesRegex(ValueError,'reservation utf8_bytes'):restored.decision_step()
        self.assertTrue(verify_trace(restored.trace(),self.definitions,from_tick=1)['failure_reproduced'])

    def test_count_limit_takes_priority_when_both_are_exhausted(self):
        limits=round_byte_limits();limits['input_record_counts']['rounds']=0;limits['round_record_utf8_bytes']=0
        runner=self.runner(limits)
        with self.assertRaisesRegex(ValueError,'rounds record count'):runner.decision_step()
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_reservation_covers_high_request_and_unicode_receipts(self):
        def many(_obs,_n):
            return [{'request_id':'猫'*8+str(i),'kind':'turn','payload':{'x':1,'z':0}} for i in range(32)]
        policies={pid:Policy(many) for pid in self.policies()}
        limits=round_byte_limits();limits['input_shape_limits']['requests_per_packet']=32
        runner=self.runner(limits,policies=policies);runner.decision_step()
        reserve=_round_record_reservation(limits,12)
        self.assertLessEqual(_bytes(runner.rounds[0]),reserve)
        self.assertEqual(len(runner.rounds[0]['receipts'][0]['request_results']),32)
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],4)

    def test_malformed_packet_and_fallback_are_in_the_byte_count(self):
        policies=self.policies()
        policies['red_1']=Policy(lambda _obs,_n:[{'request_id':f'r{i}','kind':'turn','payload':{'x':1,'z':0}}
                                                 for i in range(17)])
        runner=self.runner(policies=policies);runner.decision_step()
        self.assertEqual(runner.rounds[0]['replacements'][0]['player_id'],'red_1')
        self.assertEqual(runner._round_record_bytes,_bytes(runner.rounds[0]))
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],4)

    def test_internal_reservation_bug_keeps_the_accepted_round_for_diagnosis(self):
        runner=self.runner()
        with patch('bedwars_arena.runner.l2_match._round_record_reservation',return_value=1):
            with self.assertRaisesRegex(ValueError,'internal reservation'):runner.decision_step()
        self.assertEqual(len(runner.rounds),1)
        self.assertEqual(len(runner.rounds[0]['batch']),12)
        self.assertEqual(runner.failure['stage'],'round_collection')

    def test_generous_byte_budget_preserves_ordinary_match(self):
        runners=[]
        for limits in (capture_limits(),round_byte_limits()):
            runner=self.runner(limits);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],4)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second);self.assertEqual(runners[0].rounds,runners[1].rounds)


if __name__=='__main__':unittest.main()
