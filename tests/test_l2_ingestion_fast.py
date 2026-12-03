"""Packet byte reuse preserves nested quoting and validates pending content."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from bedwars_arena.core import l2_s3_engine
from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces import l2_actions
from bedwars_arena.interfaces.actions import fingerprint, result, validate_execution_requests
from bedwars_arena.interfaces.receiver import receive, receive_flat_batch
from bedwars_arena.replay.record import encode_packet
from bedwars_arena.runner.l2_match import InputCaptureLimit, _capture_packet
from test_l2_input_shape_limits import input_shape_limits


class L2IngestionFastTests(unittest.TestCase):
    @staticmethod
    def packet(request):
        return {
            'protocol_version': 1, 'match_id': 'ingestion', 'player_id': 'red_1',
            'decision_round_id': 'r0', 'observed_tick': 0, 'life_index': 1,
            'requests': [request],
        }

    def test_capture_length_includes_both_layers_of_ascii_escaping(self):
        for text in ('😀猫\"\\\r\n\t\x7f', '\ud800'):
            with self.subTest(text=ascii(text)):
                packet = self.packet({'key': text, 'value': float('nan')})
                encoded = encode_packet(packet)
                size = _bytes(encoded)
                self.assertEqual(_capture_packet(packet, size), encoded)
                with self.assertRaises(InputCaptureLimit):
                    _capture_packet(packet, size - 1)

    def test_certification_follows_the_fingerprint_when_an_alias_changes(self):
        request = {'request_id': '示例', 'kind': 'turn', 'payload': {'x': 1, 'z': -0.0}}
        encoded = fingerprint(self.packet(request), request)
        limits = input_shape_limits()['input_shape_limits']
        self.assertEqual(l2_actions._check_flat_input(request, encoded, limits)[:2],
                         (None, l2_actions._shape_metrics(request)))
        request['payload']['z'] = 0.0
        self.assertIsNone(l2_actions._check_flat_input(request, encoded, limits))
        request['payload']['z'] = -0.0
        request['payload']['x'] = 2
        self.assertIsNone(l2_actions._check_flat_input(request, encoded, limits))

    def test_flat_publication_matches_full_boundary_and_history_fault(self):
        definitions = load_l2_definitions()
        packet = self.packet({'request_id':'turn','kind':'turn','payload':{'x':1,'z':0.5}})
        packets = [packet,{**packet,'player_id':'blue_1','requests':[]}]

        def run(hard_limit, reuse):
            limits = input_shape_limits()
            if hard_limit:
                limits['history_limits']['request_records']['count'] = 0
            world = L2MatchEngine.create(definitions,seed=53,limits=limits,match_id='ingestion')
            world.open_round('r0')
            before = world.snapshot()
            check = l2_s3_engine.reuse_l2_flat_input if reuse else lambda *args: False
            with patch.object(l2_s3_engine,'reuse_l2_flat_input',wraps=check) as publish:
                if hard_limit:
                    with self.assertRaisesRegex(WorldFault,'request_records history count') as fault:
                        world.receive_actions_batch(packets)
                    self.assertEqual(world.snapshot(),before)
                    result = str(fault.exception)
                else:
                    result = world.receive_actions_batch(packets)
                publish.assert_called_once()
            validate_l2_state(world.state,definitions,boundary=True)
            return result,world.snapshot(),world._validation_cache.accepted_requests

        for hard_limit in (False,True):
            self.assertEqual(run(hard_limit,True),run(hard_limit,False))

    def test_cached_request_proof_does_not_equate_boolean_with_integer(self):
        definitions = load_l2_definitions()
        world = L2MatchEngine.create(definitions, seed=53, limits=input_shape_limits(), match_id='ingestion')
        world.open_round('r0')
        request = {'request_id': 'turn', 'kind': 'turn', 'payload': {'x': 1, 'z': 0}}
        self.assertEqual(world.receive_actions(self.packet(request))['request_results'][0]['status'], 'accepted')
        state = world.state
        altered = deepcopy(state)
        altered['execution']['pending_requests'][0]['payload']['x'] = True
        with self.assertRaisesRegex(ValueError, 'Pending request not accepted/valid'):
            validate_l2_state(altered, definitions, boundary=True)
        altered['execution']['pending_requests'][0]['payload']['x'] = 1.0
        validate_l2_state(altered, definitions, boundary=True)

    def test_flat_batch_matches_ordered_receipt_pipeline_and_exact_envelope_limit(self):
        definitions = load_l2_definitions()
        limits = input_shape_limits()
        world = L2MatchEngine.create(definitions, seed=53, limits=limits, match_id='ingestion')
        world.open_round('r0')
        state = world.state
        order = {row['player_id']: index for index, row in enumerate(definitions.scenario.data['players'])}
        request = {'request_id':'turn-猫"', 'kind':'turn', 'payload':{'x':1, 'z':-0.0}}
        packet = self.packet(request)
        empty = {**packet, 'player_id':'blue_1', 'requests':[]}
        packets = [empty,packet]
        width = len(json.dumps(packet,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8'))
        shape = limits['input_shape_limits']
        actual = receive_flat_batch(state,packets,max_bytes=width,shape_limits=shape,roster_order=order)
        candidate = state
        receipts = []
        for row in packets:
            candidate, receipt = receive(candidate,definitions,row,action_spec=l2_actions,max_bytes=width,
                                         shape_limits=shape,_share_unmodified=True,_roster_order=order)
            receipts.append(receipt)
        self.assertEqual(actual,(candidate,receipts))
        self.assertIsNone(receive_flat_batch(state,packets,max_bytes=width-1,shape_limits=shape,roster_order=order))
        self.assertIsNone(receive_flat_batch(state,[packet,packet],max_bytes=width,shape_limits=shape,roster_order=order))
        request['payload']['z'] = 1
        self.assertEqual(actual[0]['execution']['pending_requests'][0]['payload'], {'x':1,'z':-0.0})

    def test_public_batch_receipts_match_sequential_fallback_and_remain_detached(self):
        definitions = load_l2_definitions()
        first = self.packet({'request_id':'turn','kind':'turn','payload':{'x':1,'z':-0.0}})
        second = {**first,'player_id':'blue_1','requests':[]}
        conflict = {**second,'requests':[
            {'request_id':'move-1','kind':'move','payload':{'x':1,'z':0}},
            {'request_id':'move-2','kind':'move','payload':{'x':0,'z':1}},
        ]}
        for packets in ([first,second], [first,conflict], [first,{**second,'life_index':2}], [first,first]):
            with self.subTest(packets=packets):
                actual = L2MatchEngine.create(definitions,seed=53,limits=input_shape_limits(),match_id='ingestion')
                baseline = L2MatchEngine.create(definitions,seed=53,limits=input_shape_limits(),match_id='ingestion')
                actual.open_round('r0')
                baseline.open_round('r0')
                replies = actual.receive_actions_batch(packets)
                with patch('bedwars_arena.interfaces.receiver.receive_flat_batch',return_value=None):
                    expected = baseline.receive_actions_batch(packets)
                self.assertEqual(replies,expected)
                self.assertEqual(actual.state,baseline.state)
                replies[0]['request_results'][0]['reason'] = 'CHANGED'
                self.assertEqual(actual.state,baseline.state)

    def test_batch_requires_plain_bindings_from_an_owned_boundary(self):
        definitions = load_l2_definitions()
        limits = input_shape_limits()
        world = L2MatchEngine.create(definitions,seed=53,limits=limits,match_id='ingestion')
        world.open_round('r0')
        packet = self.packet({'request_id':'turn','kind':'turn','payload':{'x':1,'z':0}})
        state = world.state
        order = {row['player_id']:index for index,row in enumerate(definitions.scenario.data['players'])}
        class AliasedMatch(str):
            def __eq__(self, value):
                return value in ('ingestion','alias')

            def __ne__(self, value):
                return not self == value

        alias = {**state,'match_id':AliasedMatch('alias')}
        self.assertIsNone(receive_flat_batch(alias,[packet],max_bytes=4096,
                                           shape_limits=limits['input_shape_limits'],roster_order=order))
        world._validation_cache.json_state = None
        with patch('bedwars_arena.interfaces.receiver.receive_flat_batch',side_effect=AssertionError):
            receipts = world.receive_actions_batch([packet])
        self.assertEqual(receipts[0]['request_results'][0]['status'],'accepted')

    def test_reused_pending_checks_report_the_first_late_or_over_budget_row(self):
        definitions = load_l2_definitions()
        limits = input_shape_limits()
        world = L2MatchEngine.create(definitions,seed=53,limits=limits,match_id='ingestion')
        world.open_round('r0')
        first = self.packet({'request_id':'turn','kind':'turn','payload':{'x':1,'z':0}})
        second = {**first,'player_id':'blue_1','requests':[
            {'request_id':'buy','kind':'buy','payload':{'product':'wool'}}]}
        world.receive_actions_batch([first,second])
        state = world.state
        execution = state['execution']

        def validate(value, proof=None):
            return validate_execution_requests(value,state,{},action_spec=l2_actions,budget=limits,_previous=proof)

        proof = execution,validate(execution)
        for phase in (20,40,45):
            late = {**execution,'cursor':{'tick':1,'phase':phase}}
            for limit in (0,3,4,5,50):
                checks = []
                for earlier in (None,proof):
                    with geometry_work(100,revision=3,extra_limit=limit) as meter:
                        try:
                            result = validate(late,earlier)
                        except ValueError as error:
                            result = str(error)
                    checks.append((result,meter.report()))
                with self.subTest(phase=phase,limit=limit):
                    self.assertEqual(*checks)

    def test_request_cache_replays_work_and_budget_in_original_validation_order(self):
        state = {'match_id':'ingestion','tick':0,'players':{'red_1':{}}}
        budget = {'seen_messages_and_requests':100}
        records = {}
        for index in range(20):
            rid = f'turn-{index}'
            request = {'request_id':rid,'kind':'turn','payload':{'x':1,'z':0}}
            records[rid] = {'fingerprint':fingerprint(self.packet(request),request),
                            'result':result(rid,'r0','applied','OK',tick=1)}
        execution = {'request_records':{'red_1':records},'round_history':{'r0':0},
                     'pending_requests':[],'seen_messages':{},'action_outcomes':{},
                     'packet_errors':{},'round':None,'cursor':{'tick':0,'phase':90}}

        def validate(execution, prior=None):
            return validate_execution_requests(execution,state,{},action_spec=l2_actions,budget=budget,_previous=prior)

        proof = execution, validate(execution)
        malformed = {**records,'turn-3':{**records['turn-3'],'result':{}}}
        changed_bad = {**execution,'request_records':{'red_1':malformed}}
        corrected = {**records,'turn-3':{**records['turn-3'],'result':result('turn-3','r0','failed','FAILED',tick=1)}}
        changed_good = {**execution,'request_records':{'red_1':corrected}}
        failing_budget = {**execution,'seen_messages':dict.fromkeys(range(81))}
        cases = ((execution,100,None),(changed_good,100,None),
                 (changed_bad,100,'Invalid request result'),(changed_bad,3,'geometry work budget exceeded'),
                 (failing_budget,100,'Message/request ledger budget exceeded'))
        for value, limit, error in cases:
            with self.subTest(limit=limit,error=error):
                reports = []
                for prior in (None,proof):
                    with geometry_work(limit,revision=3) as meter:
                        if error:
                            with self.assertRaisesRegex(ValueError,error):
                                validate(value,prior)
                        else:
                            self.assertEqual(validate(value,prior),proof[1])
                        reports.append(meter.report())
                self.assertEqual(*reports)


if __name__ == '__main__':
    unittest.main()
