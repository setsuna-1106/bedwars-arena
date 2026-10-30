"""Capacity estimates must expose their assumptions and use the L2 rules."""
import importlib.util
from pathlib import Path
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import L2Boundary
from test_l2_life import LIMITS


spec=importlib.util.spec_from_file_location('l2_capacity_analysis',
    Path(__file__).resolve().parents[1]/'examples'/'l2-capacity-analysis.py')
analysis=importlib.util.module_from_spec(spec);spec.loader.exec_module(analysis)


class L2CapacityAnalysisTests(unittest.TestCase):
    def test_standard_horizon_estimates_are_conditional(self):
        result=analysis.analyze(load_l2_definitions(),horizon=18000,packet_bytes=4096)
        self.assertEqual(result['generator_attempt_upper_total'],7410)
        self.assertEqual(result['no_pickup_generated_units_upper_total'],412)
        self.assertEqual(result['accepted_requests_six_groups_scenario'],1296000)
        self.assertEqual(result['one_packet_per_player_per_round_request_upper'],49032000)
        self.assertEqual(result['drop_only_loose_entity_upper'],691200)
        self.assertFalse(result['late_or_retry_packets_bound_by_single_packet_limit'])
        self.assertTrue(result['assumptions'])

    def test_invalid_counts_are_rejected(self):
        definitions=load_l2_definitions()
        for horizon,packet_bytes in ((0,4096),(1,0),(True,4096),(1,True)):
            with self.subTest(horizon=horizon,packet_bytes=packet_bytes), self.assertRaises(ValueError):
                analysis.analyze(definitions,horizon=horizon,packet_bytes=packet_bytes)

    def test_late_packets_can_add_distinct_history_beyond_first_packet(self):
        world=L2Boundary.create(load_l2_definitions(),seed=91,limits=LIMITS,match_id='late-capacity')
        world.open_round('r0');state=world.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],'requests':[]}
                 for pid,player in state['players'].items()]
        world.receive_actions_batch(packets);world.seal_round()
        last=None
        for index in range(3):
            packet={**packets[0],'requests':[{'request_id':f'late-{index}','kind':'turn',
                                               'payload':{'x':1,'z':0}}]}
            last=world.receive_actions(packet)
            self.assertEqual(last['request_results'][0]['reason'],'ROUND_CLOSED')
        self.assertEqual(len(world.state['execution']['request_records']['red_1']),3)
        self.assertEqual(world.receive_actions(packet)['request_results'],last['request_results'])
        self.assertEqual(len(world.state['execution']['request_records']['red_1']),3)


if __name__=='__main__': unittest.main()
