"""Movement/void/speed integration for the guarded S3 phase fixture."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.core import l2_motion
from bedwars_arena.core._l2_visibility_native import _configured_library
from bedwars_arena.core.geometry_work import geometry_work
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import L2Boundary
from bedwars_arena.core.physics import _first_support_loss
from bedwars_arena.core.transactions import ChangeSet
from l2_s3_fixture import step, submit
from test_l2_life import LIMITS


def move(): return {'request_id':'move','kind':'move','payload':{'x':1,'z':0}}


class L2S3MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def create(self,preset=None):
        return L2Boundary.create(self.defs,seed=23,limits=LIMITS,match_id='s3-motion',preset=preset)

    def test_speed_applies_at_real_motion_phase(self):
        for speed,expected in ((False,0.2),(True,0.24)):
            with self.subTest(speed=speed):
                player={'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0}
                if speed: player['effects']=[{'kind':'speed','duration_ticks':600}]
                state=self.create({'players':{'red_1':player}}).state
                state=submit(state,self.defs,'r0',{'red_1':[move()]})
                state,_=step(state,self.defs)
                self.assertAlmostEqual(state['players']['red_1']['life']['spatial']['x'],expected)
                self.assertEqual(state['execution']['request_records']['red_1']['move']['result']['status'],'applied')

    def test_map_blocks_body_and_does_not_create_void(self):
        world=self.create(); plan=ChangeSet.from_state(world.state)
        plan.terrain['59,-1,0']={'instance_id':plan.allocate(),'kind':'wool'}
        player=deepcopy(world.state['players']['red_1'])
        player['life']['spatial'].update(x=59.65,z=0,facing_x=1,facing_z=0)
        plan.players['red_1']=player; world.commit(plan)
        state=submit(world.state,self.defs,'r0',{'red_1':[move()]})
        state,facts=step(state,self.defs)
        self.assertEqual(state['players']['red_1']['life']['kind'],'alive')
        self.assertLessEqual(state['players']['red_1']['life']['spatial']['x']+0.3,60)
        self.assertAlmostEqual(state['players']['red_1']['life']['spatial']['x'],59.7)
        self.assertIn('movement_collision',[fact['kind'] for fact in facts])
        state,_=step(state,self.defs)
        self.assertEqual(state['players']['red_1']['life']['kind'],'alive')
        self.assertAlmostEqual(state['players']['red_1']['life']['spatial']['x'],59.7)

    def test_map_blocks_body_at_all_four_boundaries(self):
        cases=(('positive_x','59,-1,0',59.65,0,1,0,'x',59.7),
               ('negative_x','-60,-1,0',-59.65,0,-1,0,'x',-59.7),
               ('positive_z','0,-1,59',0,59.65,0,1,'z',59.7),
               ('negative_z','0,-1,-60',0,-59.65,0,-1,'z',-59.7))
        for name,ground,x,z,dx,dz,axis,expected in cases:
            with self.subTest(boundary=name):
                world=self.create(); plan=ChangeSet.from_state(world.state)
                plan.terrain[ground]={'instance_id':plan.allocate(),'kind':'wool'}
                player=deepcopy(world.state['players']['red_1'])
                player['life']['spatial'].update(x=x,z=z,facing_x=dx,facing_z=dz)
                plan.players['red_1']=player; world.commit(plan)
                action={'request_id':'move','kind':'move','payload':{'x':dx,'z':dz}}
                state=submit(world.state,self.defs,'r0',{'red_1':[action]})
                state,facts=step(state,self.defs)
                self.assertEqual(state['players']['red_1']['life']['kind'],'alive')
                spatial=state['players']['red_1']['life']['spatial']
                self.assertAlmostEqual(spatial[axis],expected)
                self.assertLessEqual(abs(spatial[axis])+0.3,60)
                self.assertAlmostEqual(spatial['z' if axis=='x' else 'x'],0)
                self.assertIn('movement_collision',[fact['kind'] for fact in facts])
                state,_=step(state,self.defs)
                self.assertEqual(state['players']['red_1']['life']['kind'],'alive')
                self.assertAlmostEqual(state['players']['red_1']['life']['spatial'][axis],expected)

    def test_knockback_sweep_preserves_motion_and_work(self):
        state=self.create({'players':{'red_1':{'x':0,'z':0}}}).state
        state['execution']['cursor']={'tick':1,'phase':30}
        life=state['players']['red_1']['life']
        life['spatial'].update(knockback_x=0.35,knockback_z=0.2)
        life['movement']={'params':{'x':-1,'z':0.5}}
        with patch.object(l2_motion,'prepare_clear_motion',return_value=None), patch.object(
                l2_motion,'prepare_path_support',return_value=_first_support_loss):
            with geometry_work(100_000,revision=3) as reference:
                expected=l2_motion.process_motion(state,self.defs,1,_borrow_state=True)
        with patch.object(l2_motion,'move_player',wraps=l2_motion.move_player) as fallback:
            with geometry_work(100_000,revision=3) as optimized:
                actual=l2_motion.process_motion(state,self.defs,1,_borrow_state=True)
        self.assertEqual(actual,expected)
        self.assertEqual(optimized.report(),reference.report())
        if _configured_library() is not None:
            fallback.assert_not_called()

        limit=reference.total-reference.counts['support_interval_candidates']
        fault_work=[]
        for disable_native in (False,True):
            with patch.object(l2_motion,'prepare_clear_motion',
                              wraps=(lambda *_: None) if disable_native else l2_motion.prepare_clear_motion):
                with geometry_work(limit,revision=3) as meter:
                    with self.assertRaisesRegex(ValueError,'geometry work budget exceeded'):
                        l2_motion.process_motion(state,self.defs,1,_borrow_state=True)
                fault_work.append(meter.report())
        self.assertEqual(*fault_work)

    def test_support_loss_becomes_same_tick_void_death(self):
        preset={'players':{'red_1':{'x':9.15,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':40,
                                    'inventory':{'wooden_sword':1,'shears':1,'iron':2}}}}
        state=self.create(preset).state
        state=submit(state,self.defs,'r0',{'red_1':[move()]})
        state,facts=step(state,self.defs)
        self.assertEqual(state['players']['red_1']['life']['kind'],'respawning')
        death=next(f['payload'] for f in facts if f['kind']=='player_died')
        self.assertEqual(death['reason'],'void')
        self.assertEqual(death['resources']['iron']['destroyed'],2)
        self.assertEqual(state['execution']['pending_intents'],[])


if __name__=='__main__': unittest.main()
