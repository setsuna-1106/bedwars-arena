"""External packets cannot choose their own trusted decision round or observed tick."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_capacity import measure_l2_capacity
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_external_record_bytes import external_byte_limits
from test_l2_runner import Policy, StatefulPolicy


def decision_binding_limits():
    return {**external_byte_limits(),'schema_version':16,'external_round_binding':'trusted_round_v1'}


class L2ExternalRoundBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def policies(self,policy=Policy):
        return {row['player_id']:policy() for row in self.definitions.scenario.data['players']}

    def runner(self,limits=None,*,policy=Policy):
        world=L2MatchEngine.create(self.definitions,seed=241,limits=limits or decision_binding_limits(),match_id='round-binding')
        return L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=3),self.policies(policy),
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)

    @staticmethod
    def packet(request_id='late',round_id='round-0',tick=0):
        return {'protocol_version':1,'match_id':'round-binding','player_id':'red_1',
                'decision_round_id':round_id,'observed_tick':tick,'life_index':1,
                'requests':[{'request_id':request_id,'kind':'turn','payload':{'x':1,'z':0}}]}

    def receive(self,runner,packet=None,**overrides):
        binding={'bound_player_id':'red_1','bound_round_id':'round-0','bound_observed_tick':0}
        binding.update(overrides)
        return runner.receive_recorded(self.packet() if packet is None else packet,**binding)

    def test_schema_requires_known_explicit_decision_binding(self):
        limits=decision_binding_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['external_round_binding'];cases.append(missing)
        wrong=deepcopy(limits);wrong['external_round_binding']='packet_claim';cases.append(wrong)
        boolean=deepcopy(limits);boolean['external_round_binding']=True;cases.append(boolean)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for value in cases:
            with self.subTest(value=value),self.assertRaises(ValueError):validate_limits(value)

    def test_invalid_trusted_binding_does_not_consume_a_record_slot(self):
        runner=self.runner();runner.decision_step();prior=runner.match.snapshot()
        for values in ({'bound_round_id':None},{'bound_round_id':'unknown'},
                       {'bound_observed_tick':True},{'bound_observed_tick':1}):
            with self.subTest(values=values),self.assertRaisesRegex(ValueError,'trusted external decision'):
                self.receive(runner,**values)
        self.assertEqual(runner.external_inputs,[]);self.assertEqual(runner.match.snapshot(),prior)
        self.assertIsNone(runner.failure)
        legacy=self.runner(external_byte_limits());legacy.decision_step()
        with self.assertRaisesRegex(ValueError,'not enabled'):
            self.receive(legacy)

    def test_spoofed_round_or_tick_does_not_modify_request_history(self):
        runner=self.runner();runner.decision_step();prior=runner.match.snapshot()
        for packet in (self.packet(round_id='round-99'),self.packet(tick=1)):
            receipt=self.receive(runner,packet)
            self.assertEqual(receipt,{'request_results':[],
                                      'packet_errors':[{'reason':'INVALID_BINDING','decision_round_id':None}]})
            self.assertEqual(runner.match.snapshot(),prior)
        result=self.receive(runner)
        self.assertEqual(result['request_results'][0]['reason'],'ROUND_CLOSED')
        conflicting=self.receive(runner,self.packet(round_id='round-99'))
        self.assertEqual(conflicting['packet_errors'][0]['reason'],'INVALID_BINDING')
        retry=self.receive(runner)
        self.assertEqual(retry['request_results'],result['request_results'])
        runner.run();trace=runner.trace()
        self.assertEqual(verify_trace(trace,self.definitions,from_tick=1)['checked_ticks'],2)
        changed=deepcopy(trace);changed['external_inputs'][0]['bound_observed_tick']=1
        with self.assertRaisesRegex(ValueError,'trusted external decision'):verify_trace(changed,self.definitions)
        changed=deepcopy(trace);changed['external_inputs'][0]['receipt']['packet_errors'][0]['reason']='MALFORMED'
        with self.assertRaises(ReplayMismatch):verify_trace(changed,self.definitions)

    def test_round_binding_and_retry_survive_checkpoint(self):
        runner=self.runner(policy=StatefulPolicy);runner.decision_step()
        receipt=self.receive(runner)
        restored=L2MatchRunner.restore_checkpoint(runner.checkpoint(),self.definitions,self.policies(StatefulPolicy))
        self.assertEqual(self.receive(restored)['request_results'],receipt['request_results'])
        restored.run();self.assertEqual(verify_trace(restored.trace(),self.definitions)['checked_ticks'],3)

    def test_known_round_binding_survives_a_sealed_initial_snapshot(self):
        world=L2MatchEngine.create(self.definitions,seed=243,limits=decision_binding_limits(),match_id='round-binding')
        match=L2MatchBoundary(world,episode_limit_ticks=3);match.open_round('sealed-round')
        for row in self.definitions.scenario.data['players']:
            packet={**self.packet(round_id='sealed-round'),'player_id':row['player_id'],'requests':[]}
            match.receive_actions(packet)
        match.seal_round()
        restored=L2MatchBoundary.restore(match.snapshot(),self.definitions,world_type=L2MatchEngine)
        runner=L2MatchRunner(restored,self.policies(),soft_timeout_ms=10000,snapshot_interval_ticks=1)
        receipt=self.receive(runner,self.packet(round_id='sealed-round'),bound_round_id='sealed-round')
        self.assertEqual(receipt['request_results'][0]['reason'],'ROUND_CLOSED')
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)

    def test_metrics_use_bound_round_for_spoofed_packet(self):
        runner=self.runner();runner.decision_step()
        self.receive(runner,self.packet(round_id='round-99'))
        self.receive(runner);self.receive(runner)
        records={key:getattr(runner,key) for key in ('rounds','frames','external_inputs','snapshots')}
        report=measure_l2_capacity(runner.match.snapshot(),records=records)
        self.assertEqual(report['schema_version'],4);metrics=report['recorded_input_aggregate']
        self.assertEqual(metrics['external_round_attribution'],'adapter_bound')
        self.assertEqual(metrics['bound_external_round_packets'],3)
        self.assertEqual(metrics['claimed_external_round_packets'],0)
        self.assertEqual(metrics['measured_rounds'],1);self.assertEqual(metrics['max_round_packets'],15)
        self.assertEqual(metrics['max_player_round_packets'],4)

    def test_normal_match_without_external_input_is_unchanged(self):
        runners=[]
        for limits in (external_byte_limits(),decision_binding_limits()):
            runner=self.runner(limits);runner.run()
            self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners);second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second);self.assertEqual(runners[0].rounds,runners[1].rounds)


if __name__=='__main__':unittest.main()
