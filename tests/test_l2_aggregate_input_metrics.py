"""Measure primary, fallback, late and retry inputs without inventing missing identities."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_capacity import _aggregate_input_metrics, _packet_bytes, measure_l2_capacity
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.record import encode_packet
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_external_record_bytes import external_byte_limits
from test_l2_runner import Policy


class L2AggregateInputMetricsTests(unittest.TestCase):
    @staticmethod
    def packet(player,round_id='r0',label='猫'):
        return encode_packet({'player_id':player,'decision_round_id':round_id,'label':label})

    def test_aggregates_primary_fallback_and_bound_external_attempts(self):
        red=self.packet('red_1');blue=self.packet('blue_1');fallback=self.packet('red_1',label='fallback')
        retry=self.packet('red_1',label='retry');spoof=self.packet('blue_1',label='spoof')
        records={'rounds':[{'round_id':'r0','batch':[red,blue],
                            'replacements':[{'player_id':'red_1','packet':fallback}]}],
                 'external_inputs':[{'bound_player_id':'red_1','packet':retry},
                                    {'bound_player_id':'red_1','packet':spoof}],
                 'frames':[],'snapshots':[]}
        before=deepcopy(records);result=_aggregate_input_metrics(records)
        self.assertEqual(records,before);self.assertTrue(result['complete'])
        self.assertEqual(result['measured_packets'],5)
        self.assertEqual(result['measured_player_rounds'],2);self.assertEqual(result['measured_rounds'],1)
        self.assertEqual(result['max_player_round_packets'],4);self.assertEqual(result['max_round_packets'],5)
        self.assertEqual(result['max_player_round_utf8_bytes'],sum(map(_packet_bytes,(red,fallback,retry,spoof))))
        self.assertEqual(result['max_round_utf8_bytes'],sum(map(_packet_bytes,(red,blue,fallback,retry,spoof))))
        self.assertEqual(result['external_round_attribution'],'packet_claimed')

    def test_missing_binding_and_unserializable_inputs_are_not_invented(self):
        records={'rounds':[{'round_id':'r0','batch':[self.packet('red_1'),{'invalid_envelope':True}],
                            'replacements':[]}],
                 'external_inputs':[{'packet':self.packet('blue_1')},{'packet':{'invalid_envelope':True}}],
                 'frames':[],'snapshots':[]}
        result=_aggregate_input_metrics(records)
        self.assertFalse(result['complete']);self.assertEqual(result['measured_packets'],2)
        self.assertEqual(result['unmeasurable_packets'],2);self.assertEqual(result['unbound_external_packets'],2)
        self.assertEqual(result['unattributed_packets'],3);self.assertEqual(result['unresolved_round_packets'],1)
        self.assertEqual(result['max_player_round_packets'],1)
        self.assertEqual(result['max_round_packets'],2)

    def test_mixed_round_binding_is_reported_without_promoting_claims(self):
        records={'rounds':[],'frames':[],'snapshots':[],
                 'external_inputs':[{'bound_player_id':'red_1','bound_round_id':'r0',
                                     'packet':self.packet('red_1',round_id='spoof')},
                                    {'bound_player_id':'red_1','packet':self.packet('red_1',round_id='r0')}]}
        result=_aggregate_input_metrics(records)
        self.assertEqual(result['external_round_attribution'],'mixed')
        self.assertEqual((result['bound_external_round_packets'],result['claimed_external_round_packets']),(1,1))
        self.assertEqual(result['measured_rounds'],1);self.assertEqual(result['max_player_round_packets'],2)

    def test_missing_round_and_non_utf8_are_explicit(self):
        records={'rounds':[{'batch':[self.packet('red_1')],'replacements':[]}],
                 'external_inputs':[{'bound_player_id':'red_1','packet':self.packet('red_1',label='\ud800')}],
                 'frames':[],'snapshots':[]}
        result=_aggregate_input_metrics(records)
        self.assertFalse(result['complete']);self.assertEqual(result['unmeasurable_packets'],1)
        self.assertEqual(result['unresolved_round_packets'],1)
        self.assertIsNone(result['max_round_utf8_bytes'])

    def test_real_runner_reports_all_twelve_packets_and_bound_retry(self):
        definitions=load_l2_definitions()
        world=L2MatchEngine.create(definitions,seed=239,limits=external_byte_limits(),match_id='aggregate')
        policies={row['player_id']:Policy() for row in definitions.scenario.data['players']}
        runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=2),policies,soft_timeout_ms=10000)
        runner.decision_step()
        packet={'protocol_version':1,'match_id':'aggregate','player_id':'red_1','decision_round_id':'round-0',
                'observed_tick':0,'life_index':1,'requests':[{'request_id':'late','kind':'turn','payload':{'x':1,'z':0}}]}
        runner.receive_recorded(packet,bound_player_id='red_1');runner.receive_recorded(packet,bound_player_id='red_1')
        records={key:getattr(runner,key) for key in ('rounds','frames','external_inputs','snapshots')}
        report=measure_l2_capacity(runner.match.snapshot(),records=records)
        self.assertEqual(report['schema_version'],4);metrics=report['recorded_input_aggregate']
        self.assertTrue(metrics['complete']);self.assertEqual(metrics['measured_packets'],14)
        self.assertEqual(metrics['measured_player_rounds'],12);self.assertEqual(metrics['max_player_round_packets'],3)
        self.assertEqual(metrics['max_round_packets'],14)


if __name__=='__main__':unittest.main()
