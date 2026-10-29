"""Ordinary S2 pickup transactions required by the S3 phase checks."""
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_items import pickup
from bedwars_arena.core.l2_state import L2Boundary, validate_l2_state
from bedwars_arena.core.transactions import apply_plan
from l2_s3_fixture import step, submit
from test_l2_life import LIMITS, enter_phase


class L2PickupDependencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def test_partial_stack_then_next_player_gets_remainder(self):
        full={'wooden_sword':1,'shears':1,'wool':64*21,'iron':60}
        preset={'players':{'red_1':{'x':0,'z':0,'inventory':full},'red_2':{'x':0,'z':0}},
                'ground_items':[{'item_key':'iron','quantity':10,'x':0,'z':0}]}
        world=L2Boundary.create(self.defs,seed=31,limits=LIMITS,match_id='s3-pickup',preset=preset)
        state=enter_phase(world.state,1,32); eid=next(iter(state['entities']))
        validate=lambda candidate:validate_l2_state(candidate,self.defs)
        state,_=apply_plan(state,pickup(state,self.defs,1,'red_1',eid),budget=LIMITS,validate=validate)
        self.assertEqual(state['players']['red_1']['life']['inventory']['iron'],64)
        self.assertEqual(state['entities'][eid]['quantity'],6)
        state,_=apply_plan(state,pickup(state,self.defs,1,'red_2',eid),budget=LIMITS,validate=validate)
        self.assertEqual(state['players']['red_2']['life']['inventory']['iron'],6)
        self.assertNotIn(eid,state['entities'])
        self.assertIsNone(pickup(state,self.defs,1,'red_3',eid))

    def test_same_tick_pickup_can_pay_team_upgrade(self):
        preset={'players':{'red_1':{'x':5,'z':46}},
                'ground_items':[{'item_key':'diamond','quantity':2,'x':5,'z':46}]}
        world=L2Boundary.create(self.defs,seed=31,limits=LIMITS,match_id='s3-pickup',preset=preset)
        state=submit(world.state,self.defs,'r0',{'red_1':[{'request_id':'forge','kind':'buy_upgrade',
                                      'payload':{'upgrade':'forge','target_level':1}}]})
        state,facts=step(state,self.defs)
        self.assertEqual(state['teams']['red']['upgrades']['forge'],1)
        self.assertNotIn('diamond',state['players']['red_1']['life']['inventory'])
        self.assertEqual([(f['kind'],f['phase']) for f in facts if f['kind'] in ('item_picked_up','upgrade_purchased')],
                         [('item_picked_up',32),('upgrade_purchased',40)])


if __name__=='__main__': unittest.main()
