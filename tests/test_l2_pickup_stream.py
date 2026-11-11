"""A pickup work-limit failure cannot publish earlier transfers in the tick."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core import l2_s3_engine
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_reference_geometry_limit import revision_limits
from test_l2_runner import Policy


class L2PickupStreamTests(unittest.TestCase):
    def test_budget_fault_after_a_transfer_preserves_published_boundary(self):
        definitions=load_l2_definitions();limits=revision_limits();limits['work_items_per_tick']=20
        bag={'wooden_sword':1,'shears':1,'iron':64,'gold':63,'speed_potion':20}
        preset={'players':{'red_1':{'x':0,'z':0,'inventory':deepcopy(bag)}},
                'ground_items':[{'item_key':'iron','quantity':2,'x':0,'z':0},
                                {'item_key':'gold','quantity':2,'x':0,'z':0}]}
        world=L2MatchEngine.create(definitions,seed=281,limits=limits,match_id='pickup-limit',preset=preset)
        match=L2MatchBoundary(world,episode_limit_ticks=2)
        policies={row['player_id']:Policy() for row in definitions.scenario.data['players']}
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000)
        calls=[];pickup=l2_s3_engine.pickup
        def record(*args):
            result=pickup(*args)
            calls.append((args[3],result is not None))
            return result
        with patch.object(l2_s3_engine,'pickup',side_effect=record):
            with self.assertRaisesRegex(WorldFault,'Work budget exceeded'):runner.decision_step()
        self.assertTrue(any(player=='red_1' and changed for player,changed in calls))
        snapshot=runner.trace()['final_snapshot'];state=snapshot['world']['state']
        self.assertEqual(state['tick'],0)
        self.assertEqual(state['players']['red_1']['life']['inventory'],bag)
        self.assertEqual({item['item_key']:item['quantity'] for item in state['entities'].values()
                          if item['kind']=='ground_item'},{'iron':2,'gold':2})
        self.assertTrue(verify_trace(runner.trace(),definitions)['failure_reproduced'])


if __name__=='__main__':unittest.main()
