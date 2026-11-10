"""World geometry work has a deterministic, recoverable temporary limit."""
from copy import deepcopy
import unittest

from bedwars_arena.core.geometry import AABB, Vec2
from bedwars_arena.core.geometry_work import charge, geometry_work
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_s2_economy_engine import L2S2EconomyEngine
from bedwars_arena.core.l2_s3_engine import L2S3Engine
from bedwars_arena.core.l2_s4_engine import L2S4Engine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.terrain import Terrain
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_runner import Policy
from test_l2_transaction_limits import transaction_limits


def geometry_limits():
    return {**transaction_limits(),'schema_version':5,'geometry_work_per_tick':100000000}


class L2GeometryLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def world(self,limits=None,engine=L2MatchEngine):
        return engine.create(self.definitions,seed=151,limits=limits or geometry_limits(),match_id='geometry-limit')

    def policies(self):
        return {row['player_id']:Policy() for row in self.definitions.scenario.data['players']}

    def test_schema_is_explicit_and_formal_remains_closed(self):
        limits=geometry_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['geometry_work_per_tick'];cases.append(missing)
        boolean=deepcopy(limits);boolean['geometry_work_per_tick']=True;cases.append(boolean)
        negative=deepcopy(limits);negative['geometry_work_per_tick']=-1;cases.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for candidate in cases:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):validate_limits(candidate)

    def test_direct_geometry_counts_and_scope_isolation(self):
        with geometry_work(100) as meter:
            terrain=Terrain(frozenset({(0,0)}),frozenset({(1,0)}),(),(-2,2,-2,2))
            self.assertTrue(terrain.ground_at(0,0))
            self.assertTrue(terrain.supported(AABB(0.1,0.2,0.1,0.2)))
            self.assertTrue(terrain.line_of_sight(Vec2(0,0),Vec2(0,1)))
        self.assertEqual(meter.total,8)
        self.assertEqual(meter.counts,{'terrain_validation_cells':2,'terrain_index_cells':1,
            'terrain_ground_queries':1,'support_cells':1,'obstacle_build':1,'obstacle_sort':1,
            'obstacle_candidates':1})
        with geometry_work(2) as outer:
            charge('outer')
            with geometry_work(1) as inner:charge('inner')
            charge('outer')
        self.assertEqual((outer.total,inner.total),(2,1))
        charge('outside')
        self.assertEqual(outer.total,2)

    def test_exact_tick_limit_and_fault_replay(self):
        probe=self.world();probe.step();required=probe._last_geometry_work['total']
        self.assertGreater(required,0)
        exact=geometry_limits();exact['geometry_work_per_tick']=required
        world=self.world(exact);world.step()
        self.assertEqual(world._last_geometry_work['total'],required)
        low=geometry_limits();low['geometry_work_per_tick']=required-1
        match=L2MatchBoundary(self.world(low),episode_limit_ticks=2)
        runner=L2MatchRunner(match,self.policies(),soft_timeout_ms=10000)
        with self.assertRaisesRegex(WorldFault,'geometry work budget exceeded'):runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['final_snapshot']['world']['state']['tick'],0)
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_all_stage_engines_enforce_the_world_limit(self):
        limits=geometry_limits();limits['geometry_work_per_tick']=0
        for engine in (L2S3Engine,L2S4Engine,L2S2EconomyEngine,L2MatchEngine):
            with self.subTest(engine=engine.__name__):
                world=self.world(limits,engine);before=world.snapshot()
                with self.assertRaisesRegex(WorldFault,'geometry work budget exceeded'):world.step()
                self.assertEqual(world.snapshot(),before)
                self.assertGreater(world._last_geometry_work['total'],0)

    def test_generous_limit_preserves_authorized_match(self):
        runners=[]
        for limits in (transaction_limits(),geometry_limits()):
            runner=L2MatchRunner(L2MatchBoundary(self.world(limits),episode_limit_ticks=3),
                                 self.policies(),soft_timeout_ms=10000)
            runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions)['checked_ticks'],3)
            runners.append(runner)
        first,second=(runner.match.state for runner in runners)
        second['execution_limits']=first['execution_limits']
        self.assertEqual(first,second)
        self.assertEqual(runners[0].rounds,runners[1].rounds)
        self.assertEqual([frame['events'] for frame in runners[0].frames],
                         [frame['events'] for frame in runners[1].frames])


if __name__=='__main__':unittest.main()
