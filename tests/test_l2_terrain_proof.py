"""Preserve fresh terrain work accounting when lending validated geometry."""
import unittest

from bedwars_arena.core.geometry import AABB, Vec2
from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.core.terrain import Terrain, _TerrainCache
from bedwars_arena.core.transactions import ChangeSet


class L2TerrainProofTests(unittest.TestCase):
    def test_terrain_lending_preserves_obstacle_rank_and_first_budget_failure(self):
        definitions = load_l2_definitions()
        world = L2MatchEngine.create(definitions, seed=53, limits=load_formal_l2_limits())
        plan = ChangeSet.from_state(world._state)
        plan.terrain['5,0,0'] = {'instance_id':plan.allocate(),'kind':'wool'}
        plan.terrain['15,-1,0'] = {'instance_id':plan.allocate(),'kind':'end_stone'}
        world.commit(plan)
        state = world._state
        map_data = definitions.map._data_view()
        self.assertIs(world._validation_cache.terrain.source,state['terrain'])

        def exercise(cache, limit):
            with cache.scope(), geometry_work(limit,revision=3) as meter:
                outcome = None
                try:
                    cold = Terrain.from_world(state,map_data)
                    warm = Terrain.from_world(state,map_data)
                    self.assertEqual(cold,warm)
                    self.assertEqual(cold._placed_blocks,warm._placed_blocks)
                    if cache.validation is not None:
                        self.assertIs(cold._ground_source,state['terrain'])
                    start,end = Vec2(4.5,0.5),Vec2(6.5,0.5)
                    x,z = max(warm.ground)
                    support = warm.supported(AABB(x,x+4000,z,z+1))
                    blocked = cold.line_of_sight(start,end)
                    ignored = cold.line_of_sight(start,end,ignore=(5,0,'wall',''))
                    edge = cold.line_of_sight(Vec2(4,0),Vec2(7,0))
                    warm.line_of_sight(start,end)
                    outcome = support,blocked,ignored,edge
                    fault = None
                except ValueError as error:
                    fault = str(error)
                return outcome,fault,meter.report()

        def lent_cache():
            lent = _TerrainCache()
            lent.validation = world._validation_cache
            lent.map = map_data
            return lent

        reference = exercise(_TerrainCache(),100_000)
        self.assertEqual(reference[0],(True,False,True,True))
        total = reference[2]['total']
        for limit in (100_000,1,len(state['terrain'])+1,total-1):
            with self.subTest(limit=limit):
                self.assertEqual(exercise(_TerrainCache(),limit),exercise(lent_cache(),limit))


if __name__ == '__main__':
    unittest.main()
