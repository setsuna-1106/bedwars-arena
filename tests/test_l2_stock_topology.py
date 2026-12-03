"""Stock-policy topology reuse stays exact and private to a visible view."""
from copy import deepcopy
import random
import unittest

from bedwars_arena.agents import l2_scripts as scripts
from bedwars_arena.core.geometry import Vec2


def cell(x, z, ground=True, wall=False, bed=None):
    return {'x': x, 'z': z, 'ground': {'material': 'original'} if ground else None,
            'wall': {'material': 'wool', 'reference': 'red-r0000000000000001'} if wall else None,
            'bed': bed}


class L2StockTopologyTests(unittest.TestCase):
    def test_cached_routes_and_sparse_obstacles_match_the_public_policy_path(self):
        rng = random.Random(9041)
        for _ in range(30):
            cells = [cell(x, z, rng.random() > 0.25, rng.random() < 0.2,
                          'blue' if rng.random() < 0.1 else None)
                     for x in range(-3, 4) for z in range(-3, 4) if rng.random() < 0.85]
            observation = {'visible_cells': cells}
            cutoff = deepcopy(cells)
            topology = scripts._StockTopology(cells)
            known = scripts._cell_map(cells)
            for _ in range(8):
                start = (rng.randrange(-4, 5), rng.randrange(-4, 5))
                target = (rng.randrange(-8, 9) / 2, rng.randrange(-8, 9) / 2)
                edge_target = (target[0] + 0.11, target[1])
                for goal in (target, edge_target, target):
                    self.assertEqual(topology.route(start, goal), scripts._python_route(known, start, goal))
                point, end = Vec2(*start), Vec2(*target)
                expected = scripts._sight(observation, point, end, ignore=start)
                token = scripts._ACTIVE_TOPOLOGY.set(topology)
                try:
                    self.assertEqual(scripts._sight(observation, point, end, ignore=start), expected)
                    self.assertIsNone(scripts._topology_for({'visible_cells': deepcopy(cells)}))
                    self.assertEqual([row for row in scripts._visible_walls(observation)],
                                     [row for row in cells if row['wall'] is not None])
                finally:
                    scripts._ACTIVE_TOPOLOGY.reset(token)
            self.assertEqual(cells, cutoff)

    def test_endpoint_in_an_unknown_cell_remains_inaccessible(self):
        cells = [cell(120, 120), cell(119, 120), cell(119, 119, bed='blue')]
        topology = scripts._StockTopology(cells)
        self.assertEqual(topology.route((120, 120), (119.5, 120.0)), (119, 120))
        self.assertIsNone(topology.route((121, 120), (119.5, 120.0)))


if __name__ == '__main__':
    unittest.main()
