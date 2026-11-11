"""Reserve finite input-record slots before accepting the associated input."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_frame_record_limits import frame_limits
from test_l2_runner import Policy, StatefulPolicy


def input_record_limits():
    return {**frame_limits(),'schema_version':11,'input_record_counts':{'rounds':100,'external_inputs':100}}


class L2InputRecordCountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self,policy=Policy):
        return {row['player_id']:policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,*,decision_interval=1,policy=Policy):
        world=L2MatchEngine.create(self.definitions,seed=197,limits=limits or input_record_limits(),
                                   match_id='input-record-count')
        match=L2MatchBoundary(world,episode_limit_ticks=5,decision_interval=decision_interval)
        return L2MatchRunner(match,self.policies(policy),soft_timeout_ms=10000,snapshot_interval_ticks=1)

    def test_schema_requires_both_explicit_nonnegative_counts(self):
        limits=input_record_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['input_record_counts']['rounds'];cases.append(missing)
        extra=deepcopy(limits);extra['input_record_counts']['unknown']=1;cases.append(extra)
        boolean=deepcopy(limits);boolean['input_record_counts']['rounds']=True;cases.append(boolean)
        negative=deepcopy(limits);negative['input_record_counts']['external_inputs']=-1;cases.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for value in cases:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_limits(value)

    def test_round_slot_failure_happens_before_observation_or_policy(self):
        limits=input_record_limits();limits['input_record_counts']['rounds']=0
        runner=self.runner(limits);initial=runner.match.snapshot()
        with self.assertRaisesRegex(ValueError,'rounds record count'):runner.decision_step()
        self.assertEqual(runner.match.snapshot(),initial)
        self.assertEqual(runner.rounds,[]);self.assertEqual(runner.frames,[])
        self.assertTrue(all(not policy.seen for policy in runner.policies.values()))
        trace=runner.trace();self.assertEqual(trace['summary']['failure']['stage'],'round_record_reservation')
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])
        altered=deepcopy(trace);altered['summary']['failure']['message']='invented'
        with self.assertRaises(ReplayMismatch):verify_trace(altered,self.definitions)

    def test_round_count_survives_checkpoint_and_replays_from_later_index(self):
        limits=input_record_limits();limits['input_record_counts']['rounds']=1
        runner=self.runner(limits,policy=StatefulPolicy);runner.decision_step();prior=runner.match.snapshot()
        restored=L2MatchRunner.restore_checkpoint(runner.checkpoint(),self.definitions,self.policies(StatefulPolicy))
        with self.assertRaisesRegex(ValueError,'rounds record count'):restored.decision_step()
        trace=restored.trace();self.assertEqual(trace['final_snapshot'],prior)
        self.assertEqual((len(trace['rounds']),len(trace['frames'])),(1,1))
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=1)['failure_reproduced'])
        altered=deepcopy(trace);altered['rounds'].append(deepcopy(altered['rounds'][0]))
        with self.assertRaisesRegex(ValueError,'input record count'):verify_trace(altered,self.definitions)

    def test_one_round_can_advance_multiple_ticks(self):
        limits=input_record_limits();limits['input_record_counts']['rounds']=1
        runner=self.runner(limits,decision_interval=3)
        self.assertEqual(runner.decision_step()['tick'],3)
        with self.assertRaisesRegex(ValueError,'rounds record count'):runner.decision_step()
        trace=runner.trace();self.assertEqual((len(trace['rounds']),len(trace['frames'])),(1,3))
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=3)['failure_reproduced'])

    def test_external_limit_prevents_encoding_and_receiving(self):
        limits=input_record_limits();limits['input_record_counts']['external_inputs']=0
        runner=self.runner(limits);before=runner.match.snapshot()
        with patch('bedwars_arena.runner.l2_match.encode_packet',side_effect=AssertionError('encoded')):
            with self.assertRaisesRegex(ValueError,'external_inputs record count'):
                runner.receive_recorded(object())
        self.assertEqual(runner.match.snapshot(),before);self.assertEqual(runner.external_inputs,[])
        trace=runner.trace();self.assertEqual(trace['summary']['failure']['stage'],'external_record_reservation')
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_existing_late_input_is_retained_when_next_slot_fails(self):
        limits=input_record_limits();limits['input_record_counts']['external_inputs']=2
        runner=self.runner(limits);runner.decision_step()
        packet={'protocol_version':1,'match_id':'input-record-count','player_id':'red_1',
                'decision_round_id':'round-0','observed_tick':0,'life_index':1,
                'requests':[{'request_id':'late','kind':'turn','payload':{'x':1,'z':0}}]}
        receipt=runner.receive_recorded(packet)
        self.assertEqual(receipt['request_results'][0]['reason'],'ROUND_CLOSED')
        prior=runner.match.snapshot()
        retry=runner.receive_recorded(packet)
        self.assertEqual(retry['request_results'],receipt['request_results'])
        self.assertEqual(runner.match.snapshot(),prior)
        with self.assertRaisesRegex(ValueError,'external_inputs record count'):runner.receive_recorded(packet)
        trace=runner.trace();self.assertEqual(len(trace['external_inputs']),2)
        self.assertEqual(trace['final_snapshot'],prior)
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=1)['failure_reproduced'])

    def test_generous_limits_preserve_ordinary_match(self):
        runners=[]
        for limits in (frame_limits(),input_record_limits()):
            runner=self.runner(limits)
            while not runner.truncated:runner.decision_step()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],5)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second);self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([frame['events'] for frame in runners[0].frames],
                         [frame['events'] for frame in runners[1].frames])


if __name__=='__main__':unittest.main()
