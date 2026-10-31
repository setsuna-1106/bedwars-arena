"""Capacity measurements count actual structures without changing a match."""
from copy import deepcopy
import json
import unittest

from bedwars_arena.core.l2_capacity import measure_l2_capacity, pending_feedback_counts
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.record import encode_packet
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy


class L2CapacityAccountingTests(unittest.TestCase):
    def test_counts_bytes_and_feedback_window_on_real_boundary(self):
        definitions=load_l2_definitions()
        world=L2MatchEngine.create(definitions,seed=93,limits=LIMITS,match_id='capacity-metrics')
        match=L2MatchBoundary(world,episode_limit_ticks=3)
        policies={pid:Policy() for pid in world.state['players']}
        policies['red_1']=Policy(lambda obs,n:[{'request_id':'turn','kind':'turn','payload':{'x':1,'z':0}}])
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=1)
        runner.decision_step();snapshot=match.snapshot();before=deepcopy(snapshot)
        records={key:getattr(runner,key) for key in ('rounds','frames','external_inputs','snapshots')}
        before_records=deepcopy(records);report=measure_l2_capacity(snapshot,records=records)
        utf8=lambda value:len(json.dumps(value,ensure_ascii=False,sort_keys=True,
                                         separators=(',',':'),allow_nan=False).encode())
        execution=snapshot['world']['state']['execution']
        self.assertEqual(report['snapshot_utf8_bytes'],utf8(snapshot))
        self.assertEqual(report['execution_counts']['request_records'],1)
        self.assertEqual(report['execution_utf8_bytes']['request_records'],utf8(execution['request_records']))
        self.assertEqual(report['record_collections']['rounds'],{'count':1,'utf8_bytes':utf8(records['rounds'])})
        self.assertEqual(report['pending_feedback_by_player']['red_1'],1)
        self.assertEqual(report['pending_feedback_by_player']['blue_1'],0)
        self.assertEqual(snapshot,before);self.assertEqual(records,before_records)
        diagnostic=deepcopy(records);diagnostic['external_inputs'].append({'large_integer':2**60})
        self.assertEqual(measure_l2_capacity(snapshot,records=diagnostic)['record_collections']['external_inputs'],
                         {'count':1,'utf8_bytes':utf8(diagnostic['external_inputs'])})
        match.open_round('manual-r1')
        self.assertEqual(pending_feedback_counts(match.state)['red_1'],0)
        feedback=match.observe('red_1')['feedback']
        self.assertEqual(len(feedback['request_results']),1)
        self.assertEqual(report['pending_feedback_utf8_bytes_by_player']['red_1'],utf8(feedback))
        state=match.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,'decision_round_id':'manual-r1',
                  'observed_tick':1,'life_index':player['life_index'],
                  'requests':[{'invalid':'request'}] if pid=='red_1' else []}
                 for pid,player in state['players'].items()]
        match.receive_actions_batch(packets);match.seal_round()
        sealed=measure_l2_capacity(match.snapshot())
        next_feedback={'request_results':[],
                       'packet_errors':[{'reason':'MALFORMED','decision_round_id':'manual-r1'}],
                       'action_outcomes':[],'hit_events':[],'trap_alarms':[]}
        self.assertEqual(sealed['pending_feedback_by_player']['red_1'],1)
        self.assertEqual(sealed['pending_feedback_utf8_bytes_by_player']['red_1'],utf8(next_feedback))

    def test_recorded_input_sizes_match_receiver_encoding_and_show_missing_bytes(self):
        definitions=load_l2_definitions()
        world=L2MatchEngine.create(definitions,seed=94,limits=LIMITS,match_id='capacity-input')
        snapshot=L2MatchBoundary(world,episode_limit_ticks=3).snapshot()
        packet={'player_id':'red_1','label':'猫'}
        encoded=encode_packet(packet);unmeasurable={'invalid_envelope':True}
        records={'rounds':[{'batch':[encoded,unmeasurable],'replacements':[]},
                           {'batch':[encoded],'replacements':[{'packet':encode_packet({'x':float('nan')})}]}],
                 'frames':[],'snapshots':[],
                 'external_inputs':[{'packet':encode_packet({'label':'\ud800'})},{'large_integer':2**60}]}
        metric=measure_l2_capacity(snapshot,records=records)['recorded_input_bytes']
        size=len(json.dumps(packet,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=True).encode())
        self.assertEqual(metric['primary_packets'],{'measured_packets':2,'unmeasurable_packets':1,
                         'total_utf8_bytes':2*size,'max_packet_utf8_bytes':size})
        self.assertEqual(metric['complete_primary_rounds'],1)
        self.assertEqual(metric['incomplete_primary_rounds'],1)
        self.assertEqual(metric['max_complete_primary_round_utf8_bytes'],size)
        self.assertEqual(metric['replacement_packets']['measured_packets'],1)
        self.assertEqual(metric['external_packets']['unmeasurable_packets'],2)

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'match snapshot'): measure_l2_capacity({})


if __name__=='__main__': unittest.main()
