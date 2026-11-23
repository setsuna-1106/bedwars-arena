"""Controlled engine failures during round collection, with replay evidence."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.replay.l2_viewer import build_l2_viewer_data
from bedwars_arena.replay.verify import ReplayMismatch
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_runner import Policy
from test_l2_active_limits import active_limits
from test_l2_input_aggregate_limit import aggregate_limits


TURN={'request_id':'bounded-turn','kind':'turn','payload':{'x':1,'z':0}}


class FailedRoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.defs=load_l2_definitions()

    def runner(self,maximum,policy,*,interval=None):
        limits=aggregate_limits()
        limits['active_limits']['pending_requests']['count']=maximum
        world=L2MatchEngine.create(self.defs,seed=107,limits=limits,match_id='failed-round-prototype')
        match=L2MatchBoundary(world,episode_limit_ticks=4)
        policies={row['player_id']:Policy() for row in self.defs.scenario.data['players']}
        policies['red_1']=Policy(policy)
        return L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=interval)

    def failure(self,runner,where):
        with self.assertRaises(WorldFault):runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['schema_version'],3)
        self.assertEqual(trace['summary']['failure']['stage'],'round_collection')
        self.assertEqual(trace['failed_round']['failed_at'],where)
        self.assertFalse(trace['summary']['terminated']);self.assertFalse(trace['summary']['truncated'])
        self.assertTrue(verify_trace(trace,self.defs)['failure_reproduced'])
        return trace

    def test_failed_primary_batch_is_retained_and_tampering_is_rejected(self):
        runner=self.runner(0,lambda o,n:[TURN])
        before=runner.initial_snapshot;trace=self.failure(runner,'batch')
        self.assertEqual(trace['final_snapshot'],before)
        self.assertEqual((len(trace['rounds']),len(trace['frames'])),(0,0))
        self.assertEqual(len(trace['failed_round']['batch']),12)
        self.assertIsNone(trace['failed_round']['receipts'])
        viewer=build_l2_viewer_data(trace,self.defs)
        self.assertIsNotNone(viewer)
        with tempfile.TemporaryDirectory() as directory:
            runner.write_trace(Path(directory)/'trace')
            self.assertTrue(verify_trace(read_trace(Path(directory)/'trace'),self.defs)['failure_reproduced'])
        bad=deepcopy(trace);bad['summary']['failure']['message']='incorrect failure'
        with self.assertRaises(ReplayMismatch):verify_trace(bad,self.defs)
        bad=deepcopy(trace)
        row=next(row for row in bad['failed_round']['batch'] if json.loads(row['json'])['player_id']=='red_1')
        packet=json.loads(row['json']);packet['requests']=[];row['json']=json.dumps(packet)
        with self.assertRaises(ReplayMismatch):verify_trace(bad,self.defs)
        bad=deepcopy(trace);bad['failed_round']['observation_sha256']['red_1']='bad'
        with self.assertRaises(ReplayMismatch):verify_trace(bad,self.defs)
        bad=deepcopy(trace);bad['failed_round']['batch'][0]={'json':'x'*20000}
        with self.assertRaisesRegex(ValueError,'capture bound'):verify_trace(bad,self.defs)

    def test_later_failure_replays_from_initial_or_indexed_boundary(self):
        runner=self.runner(0,lambda o,n:[] if n==1 else [TURN],interval=1)
        runner.decision_step();before=runner.match.snapshot()
        trace=self.failure(runner,'batch')
        self.assertEqual(trace['final_snapshot'],before)
        self.assertEqual(verify_trace(trace,self.defs)['checked_ticks'],1)
        self.assertEqual(verify_trace(trace,self.defs,from_tick=1)['checked_ticks'],0)

    def test_failed_fallback_records_primary_receipts_and_failing_packet(self):
        many=[{'request_id':f'bad-{i}','kind':'turn','payload':{'x':1,'z':0}} for i in range(33)]
        runner=self.runner(1,lambda o,n:many)
        trace=self.failure(runner,'replacement')
        self.assertEqual(len(trace['failed_round']['receipts']),12)
        self.assertEqual(len(trace['failed_round']['replacements']),1)
        self.assertIsNone(trace['failed_round']['replacements'][0]['receipt'])
        bad=deepcopy(trace);bad['failed_round']['replacements'][0]['player_id']='blue_1'
        with self.assertRaises(ValueError):verify_trace(bad,self.defs)

    def test_unserializable_primary_representative_still_reproduces_batch_fault(self):
        runner=self.runner(0,lambda o,n:[object()])
        runner.policies['red_2'].fn=lambda o,n:[TURN]
        trace=self.failure(runner,'batch')
        self.assertIn({'invalid_envelope':True},trace['failed_round']['batch'])

    def test_successful_fallback_before_failed_fallback_is_replayed(self):
        many=[{'request_id':f'bad-{i}','kind':'turn','payload':{'x':1,'z':0}} for i in range(33)]
        runner=self.runner(3,lambda o,n:many)
        runner.policies['red_2'].fn=lambda o,n:many
        trace=self.failure(runner,'replacement')
        rows=trace['failed_round']['replacements']
        self.assertEqual([row['player_id'] for row in rows],['red_1','red_2'])
        self.assertIsNotNone(rows[0]['receipt']);self.assertIsNone(rows[1]['receipt'])
        bad=deepcopy(trace);bad['failed_round']['replacements'][0]['receipt']['packet_errors'].append({'reason':'fake'})
        with self.assertRaises(ReplayMismatch):verify_trace(bad,self.defs)

    def test_older_limits_can_emit_a_new_failure_trace(self):
        limits=active_limits();limits['active_limits']['pending_requests']['count']=0
        world=L2MatchEngine.create(self.defs,seed=107,limits=limits,match_id='old-limit-failed-round')
        match=L2MatchBoundary(world,episode_limit_ticks=2)
        policies={row['player_id']:Policy() for row in self.defs.scenario.data['players']}
        policies['red_1']=Policy(lambda o,n:[TURN])
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000)
        self.failure(runner,'batch')

    def test_seal_failure_branch_requires_same_engine_exception(self):
        runner=self.runner(20,lambda o,n:[])
        with patch.object(L2MatchEngine,'seal_round',side_effect=WorldFault('controlled seal failure')):
            trace=self.failure(runner,'seal')
        with self.assertRaises(ReplayMismatch):verify_trace(trace,self.defs)

    def test_engine_fault_subclass_remains_replayable(self):
        class DerivedWorldFault(WorldFault):pass
        runner=self.runner(20,lambda o,n:[])
        with patch.object(L2MatchEngine,'seal_round',side_effect=DerivedWorldFault('controlled derived fault')):
            trace=self.failure(runner,'seal')
        self.assertEqual(trace['summary']['failure']['type'],'DerivedWorldFault')

    def test_failed_capture_of_diagnostic_never_masks_original_world_fault(self):
        runner=self.runner(0,lambda o,n:[TURN])
        with patch('bedwars_arena.runner.l2_match._chunked_json_size',side_effect=ValueError('diagnostic failure')):
            with self.assertRaisesRegex(WorldFault,'pending_requests active count'):runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['schema_version'],2)
        self.assertFalse(verify_trace(trace,self.defs)['failure_reproduced'])


if __name__=='__main__':unittest.main()
