"""Bound individual recorded inputs before submitting any part of a round."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.time import MAX_SAFE_INTEGER
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.record import encode_packet
from bedwars_arena.runner.l2_match import (InputCaptureLimit, L2MatchRunner, _cancel_capture_bound,
                                          _capture_packet, _capture_round_packets)
from test_l2_external_binding import binding_limits
from test_l2_runner import Policy


def capture_limits():
    return {**binding_limits(),'schema_version':13,'input_capture_utf8_bytes':16384}


class L2InputCaptureLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self):return {row['player_id']:Policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,policies=None):
        world=L2MatchEngine.create(self.definitions,seed=223,limits=limits or capture_limits(),match_id='capture')
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=2),policies or self.policies(),
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)

    @staticmethod
    def packet(player='red_1',requests=None):
        return {'protocol_version':1,'match_id':'capture','player_id':player,'decision_round_id':'round-0',
                'observed_tick':0,'life_index':1,'requests':[] if requests is None else requests}

    def test_schema_requires_nonnegative_explicit_capture_limit(self):
        limits=capture_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['input_capture_utf8_bytes'];cases.append(missing)
        boolean=deepcopy(limits);boolean['input_capture_utf8_bytes']=True;cases.append(boolean)
        negative=deepcopy(limits);negative['input_capture_utf8_bytes']=-1;cases.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for value in cases:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_limits(value)

    def test_exact_encoded_utf8_boundary_and_early_large_rejection(self):
        packet=self.packet(requests=[{'request_id':'猫','kind':'turn','payload':{'x':1,'z':0}}])
        required=_bytes(encode_packet(packet))
        self.assertEqual(_capture_packet(packet,required),encode_packet(packet))
        with self.assertRaises(InputCaptureLimit):_capture_packet(packet,required-1)
        large=self.packet(requests=['猫'*1000000])
        with patch('bedwars_arena.runner.l2_match.encode_packet',side_effect=AssertionError('encoded')):
            with self.assertRaises(InputCaptureLimit):_capture_packet(large,4096)

    def test_empty_batch_capture_matches_both_layers_of_json_escaping(self):
        packet=self.packet('月🌙')
        packet.update(match_id='"\\match',decision_round_id='line\nzero',observed_tick=MAX_SAFE_INTEGER,
                      life_index=MAX_SAFE_INTEGER)
        encoded=encode_packet(packet)
        required=_bytes(encoded)
        self.assertEqual(_capture_round_packets([packet],None),[encoded])
        self.assertEqual(_capture_round_packets([packet],required),[encoded])
        with self.assertRaises(InputCaptureLimit):_capture_round_packets([packet],required-1)

    def test_oversized_policy_result_stops_before_receiving_any_player(self):
        policies=self.policies();policies['red_1']=Policy(lambda _obs,_n:[{'request_id':'huge','kind':'break_block',
                                                                        'payload':{'reference':'猫'*100000}}])
        runner=self.runner(policies=policies);initial=runner.initial_snapshot
        with patch.object(runner.match,'receive_actions_batch',side_effect=AssertionError('received')):
            with self.assertRaises(InputCaptureLimit):runner.decision_step()
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],initial)
        self.assertEqual(trace['rounds'],[]);self.assertEqual(trace['frames'],[])
        self.assertEqual(trace['summary']['failure']['stage'],'round_collection')
        report=verify_trace(trace,self.definitions)
        self.assertFalse(report['failure_reproduced']);self.assertEqual(report['final_tick'],0)

    def test_fallback_capture_is_reserved_before_any_submission(self):
        players=[row['player_id'] for row in self.definitions.scenario.data['players']]
        primary=max(_bytes(encode_packet(self.packet(player))) for player in players)
        fallback=min(_bytes(encode_packet(self.packet(player,L2MatchRunner._fallback(player,'round-0'))))
                     for player in players)
        self.assertGreater(fallback,primary)
        limits=capture_limits();limits['input_capture_utf8_bytes']=fallback-1
        runner=self.runner(limits)
        with patch.object(runner.match,'receive_actions_batch',side_effect=AssertionError('received')):
            with self.assertRaises(InputCaptureLimit):runner.decision_step()
        self.assertFalse(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_fallback_capture_bound_covers_both_layers_of_unicode_escaping(self):
        astral = '\U0001f319' * 128
        packet = self.packet(astral,L2MatchRunner._fallback(astral,astral))
        packet.update(match_id=astral,decision_round_id=astral,observed_tick=MAX_SAFE_INTEGER,
                      life_index=MAX_SAFE_INTEGER)
        self.assertEqual(_cancel_capture_bound(packet),_bytes(encode_packet(packet)))

    def test_oversized_external_packet_is_not_admitted_or_claimed_replayed(self):
        limits=capture_limits();limits['input_capture_utf8_bytes']=2048
        runner=self.runner(limits);initial=runner.match.snapshot()
        packet=self.packet(requests=['猫'*100000])
        with patch.object(runner.match,'receive_actions',side_effect=AssertionError('received')):
            with self.assertRaises(InputCaptureLimit):runner.receive_recorded(packet,bound_player_id='red_1')
        trace=runner.trace();self.assertEqual(trace['final_snapshot'],initial)
        self.assertEqual(trace['external_inputs'],[])
        self.assertEqual(trace['summary']['failure']['stage'],'external_capture')
        report=verify_trace(trace,self.definitions)
        self.assertFalse(report['failure_reproduced']);self.assertEqual(report['final_tick'],0)

    def test_external_capture_failure_keeps_previously_recorded_late_input(self):
        limits=capture_limits();limits['input_capture_utf8_bytes']=2048
        runner=self.runner(limits);runner.decision_step()
        packet=self.packet(requests=[{'request_id':'late','kind':'turn','payload':{'x':1,'z':0}}])
        runner.receive_recorded(packet,bound_player_id='red_1');prior=runner.match.snapshot()
        with self.assertRaises(InputCaptureLimit):
            runner.receive_recorded(self.packet(requests=['猫'*100000]),bound_player_id='red_1')
        trace=runner.trace();self.assertEqual(len(trace['external_inputs']),1)
        self.assertEqual(trace['final_snapshot'],prior)
        report=verify_trace(trace,self.definitions,from_tick=1)
        self.assertFalse(report['failure_reproduced']);self.assertEqual(report['final_tick'],1)

    def test_oversized_policy_exception_is_detected_before_submission(self):
        def fails(_obs,_number):raise RuntimeError('猫'*100000)
        policies=self.policies();policies['red_1']=Policy(fails)
        runner=self.runner(policies=policies)
        with patch.object(runner.match,'receive_actions_batch',side_effect=AssertionError('received')):
            with self.assertRaises(InputCaptureLimit):runner.decision_step()
        self.assertFalse(verify_trace(runner.trace(),self.definitions)['failure_reproduced'])

    def test_bounded_malformed_packet_gets_fallback_and_replays(self):
        policies=self.policies()
        policies['red_1']=Policy(lambda _obs,_n:[{'request_id':f'r{i}','kind':'turn','payload':{'x':1,'z':0}}
                                                 for i in range(17)])
        runner=self.runner(policies=policies);runner.run();trace=runner.trace()
        self.assertEqual(trace['rounds'][0]['receipts'][0]['packet_errors'][0]['reason'],'MALFORMED')
        self.assertEqual(trace['rounds'][0]['replacements'][0]['player_id'],'red_1')
        self.assertEqual(verify_trace(trace,self.definitions)['checked_ticks'],2)

    def test_generous_capture_preserves_ordinary_match(self):
        runners=[]
        for limits in (binding_limits(),capture_limits()):
            runner=self.runner(limits);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],2)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second);self.assertEqual(runners[0].rounds,runners[1].rounds)


if __name__=='__main__':unittest.main()
