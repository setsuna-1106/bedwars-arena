"""Bound recorded L2 input per trusted seat and decision round."""
from copy import deepcopy
import math
import unittest

from bedwars_arena.core.l2_capacity import _packet_bytes
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.record import encode_packet
from bedwars_arena.runner.l2_input_quota import InputAggregateLimit, InputQuotaProvenanceMissing
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_external_round_binding import decision_binding_limits
from test_l2_runner import Policy, StatefulPolicy


def aggregate_limits():
    return {**decision_binding_limits(),'schema_version':17,
            'input_aggregate_limits':{'player_round_utf8_bytes':65536,'round_utf8_bytes':786432}}


class L2InputAggregateLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self,policy=Policy):
        return {row['player_id']:policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,*,policy=Policy,policies=None):
        world=L2MatchEngine.create(self.definitions,seed=251,limits=limits or aggregate_limits(),match_id='aggregate-quota')
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=4),policies or self.policies(policy),
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)

    @staticmethod
    def packet(player_id='red_1',request_id='late',round_id='round-0'):
        return {'protocol_version':1,'match_id':'aggregate-quota','player_id':player_id,
                'decision_round_id':round_id,'observed_tick':0,'life_index':1,
                'requests':[{'request_id':request_id,'kind':'turn','payload':{'x':1,'z':0}}]}

    def receive(self,runner,player_id='red_1',packet=None,round_id='round-0'):
        return runner.receive_recorded(self.packet(player_id,round_id=round_id) if packet is None else packet,
                                      bound_player_id=player_id,bound_round_id=round_id,bound_observed_tick=0)

    def test_schema_requires_independent_seat_and_round_reservations(self):
        limits=aggregate_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['input_aggregate_limits']['round_utf8_bytes'];cases.append(missing)
        boolean=deepcopy(limits);boolean['input_aggregate_limits']['player_round_utf8_bytes']=True;cases.append(boolean)
        small=deepcopy(limits);small['input_aggregate_limits']['player_round_utf8_bytes']=2*small['input_capture_utf8_bytes']-1;cases.append(small)
        unfair=deepcopy(limits);unfair['input_aggregate_limits']['round_utf8_bytes']=12*unfair['input_aggregate_limits']['player_round_utf8_bytes']-1;cases.append(unfair)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for value in cases:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_limits(value)

    def test_retries_count_and_quota_fault_replays_after_checkpoint(self):
        baseline_limits=aggregate_limits();baseline_limits['input_capture_utf8_bytes']=1024
        baseline=self.runner(baseline_limits,policy=StatefulPolicy);baseline.decision_step()
        base=baseline._input_quota._base('red_1','round-0');size=_packet_bytes(encode_packet(self.packet()))
        repetitions=max(2,math.ceil((2048-base)/size));limit=base+repetitions*size
        limits=aggregate_limits();limits['input_capture_utf8_bytes']=1024
        limits['input_aggregate_limits']={'player_round_utf8_bytes':limit,'round_utf8_bytes':12*limit}
        runner=self.runner(limits,policy=StatefulPolicy);runner.decision_step()
        first=self.receive(runner);checkpoint=runner.checkpoint()
        runner=L2MatchRunner.restore_checkpoint(checkpoint,self.definitions,self.policies(StatefulPolicy))
        runner.decision_step()
        for _ in range(repetitions-1):
            self.assertEqual(self.receive(runner)['request_results'],first['request_results'])
        blue=self.receive(runner,'blue_1')
        self.assertEqual(blue['request_results'][0]['reason'],'ROUND_CLOSED')
        prior=runner.match.snapshot()
        with self.assertRaisesRegex(InputAggregateLimit,'player-round input utf8_bytes'):self.receive(runner)
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],prior)
        self.assertEqual(trace['external_inputs'][-1]['error']['type'],'InputAggregateLimit')
        self.assertIn('late',prior['world']['state']['execution']['request_records']['blue_1'])
        self.assertTrue(verify_trace(trace,self.definitions,from_tick=2)['failure_reproduced'])

    def test_spoofed_player_is_charged_to_trusted_seat(self):
        runner=self.runner();runner.decision_step()
        receipt=self.receive(runner,packet=self.packet('blue_1'))
        self.assertEqual(receipt['packet_errors'][0]['reason'],'INVALID_BINDING')
        self.assertIn(('red_1','round-0'),runner._input_quota.extra)
        self.assertNotIn(('blue_1','round-0'),runner._input_quota.extra)
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],4)

    def test_unserializable_primary_uses_conservative_reserved_usage(self):
        limits=aggregate_limits();limits['input_capture_utf8_bytes']=1024
        limits['input_aggregate_limits']={'player_round_utf8_bytes':2048,'round_utf8_bytes':24576}
        policies=self.policies();policies['red_1']=Policy(lambda _obs,_n:[object()])
        runner=self.runner(limits,policies=policies);runner.decision_step()
        self.assertEqual(runner._input_quota._base('red_1','round-0'),2048)
        with self.assertRaises(InputAggregateLimit):self.receive(runner)
        self.assertTrue(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_sealed_snapshot_without_runner_log_reports_missing_provenance(self):
        world=L2MatchEngine.create(self.definitions,seed=253,limits=aggregate_limits(),match_id='aggregate-quota')
        match=L2MatchBoundary(world,episode_limit_ticks=3);match.open_round('sealed-round')
        for row in self.definitions.scenario.data['players']:
            packet={**self.packet(row['player_id'],round_id='sealed-round'),'requests':[]}
            match.receive_actions(packet)
        match.seal_round();snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.definitions,world_type=L2MatchEngine)
        runner=L2MatchRunner(restored,self.policies(),soft_timeout_ms=10000,snapshot_interval_ticks=1)
        with self.assertRaisesRegex(InputQuotaProvenanceMissing,'complete Runner checkpoint'):
            self.receive(runner,round_id='sealed-round')
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],snapshot)
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])
        restored=L2MatchBoundary.restore(snapshot,self.definitions,world_type=L2MatchEngine)
        runner=L2MatchRunner(restored,self.policies(),soft_timeout_ms=10000,snapshot_interval_ticks=1)
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)

    def test_normal_match_is_unchanged_under_generous_limits(self):
        runners=[]
        for limits in (decision_binding_limits(),aggregate_limits()):
            runner=self.runner(limits);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],4)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners);second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second);self.assertEqual(runners[0].rounds,runners[1].rounds)


if __name__=='__main__':unittest.main()
