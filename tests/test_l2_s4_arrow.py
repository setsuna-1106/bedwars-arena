"""S4 arrow phase and actual restricted-engine integration."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_s4_engine import L2S4Engine
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.transactions import ChangeSet
from test_l2_life import LIMITS
from test_l2_s3_engine import send, req


class L2S4ArrowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,preset=None):
        return L2S4Engine.create(self.defs,seed=51,limits=LIMITS,match_id='s4-arrow',preset=preset)

    def test_charge_fire_once_and_hit_invisible_enemy(self):
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,
                  'inventory':{'wooden_sword':1,'shears':1,'bow':1,'arrow':1},'held_item':'bow'},
                  'blue_1':{'x':2,'z':0,'protection_ticks':0,
                            'effects':[{'kind':'invisibility','duration_ticks':100}]}}}
        world=self.world(preset); send(world,'r0',{'red_1':[req('shoot','shoot',{})]})
        world.step()
        self.assertFalse(any(e['effect_type']=='spawn_protection' for e in world.state['players']['red_1']['life']['effects']))
        for _ in range(19): world.step()
        self.assertEqual(world.state['tick'],20)
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['arrow'],1)
        self.assertFalse(any(e['kind']=='arrow' for e in world.state['entities'].values()))
        world.step(); self.assertEqual(world.state['tick'],21)
        arrows=[e for e in world.state['entities'].values() if e['kind']=='arrow']
        self.assertEqual(len(arrows),1); self.assertAlmostEqual(arrows[0]['spatial']['x'],0.4)
        self.assertNotIn('arrow',world.state['players']['red_1']['life']['inventory'])
        world.step(); self.assertAlmostEqual(next(e for e in world.state['entities'].values() if e['kind']=='arrow')['spatial']['x'],1.4)
        world.step(); self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],16)
        self.assertFalse(any(e['kind']=='arrow' for e in world.state['entities'].values()))
        self.assertFalse(any(e['effect_type']=='invisibility' for e in world.state['players']['blue_1']['life']['effects']))
        self.assertIn('arrow_hit',[f['kind'] for f in world.last_facts])
        self.assertIsNone(world.state['players']['red_1']['life']['interaction'])

    def test_bad_start_keeps_protection_and_obstructed_origin_keeps_arrow(self):
        world=self.world(); send(world,'r0',{'red_1':[req('shoot','shoot',{})]}); world.step()
        self.assertEqual(world.state['execution']['request_records']['red_1']['shoot']['result']['reason'],'ITEM_NOT_HELD')
        self.assertTrue(any(e['effect_type']=='spawn_protection' for e in world.state['players']['red_1']['life']['effects']))
        preset={'players':{'red_1':{'x':0.7,'z':0.5,'facing_x':1,'facing_z':0,
                  'inventory':{'wooden_sword':1,'shears':1,'bow':1,'arrow':1},'held_item':'bow'}}}
        world=self.world(preset); plan=ChangeSet.from_state(world.state)
        plan.terrain['1,0,0']={'instance_id':plan.allocate(),'kind':'wool'}; world.commit(plan)
        send(world,'r0',{'red_1':[req('shoot','shoot',{})]})
        for _ in range(21): world.step()
        life=world.state['players']['red_1']['life']
        self.assertEqual(life['inventory']['arrow'],1)
        self.assertIsNone(life['interaction'])
        self.assertFalse(any(e['kind']=='arrow' for e in world.state['entities'].values()))

    def test_exact_40_movements_then_expiry(self):
        world=self.world({'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':10,
                                       'direction_x':1,'direction_z':0}]})
        for _ in range(40): world.step()
        arrow=next(e for e in world.state['entities'].values() if e['kind']=='arrow')
        self.assertEqual(arrow['spatial']['x'],40)
        self.assertEqual(arrow['expires_at'],41)
        world.step()
        self.assertFalse(any(e['kind']=='arrow' for e in world.state['entities'].values()))
        self.assertIn('arrow_expired',[f['kind'] for f in world.last_facts])

    def test_arrow_ignores_teammate_and_leaves_map(self):
        preset={'players':{'red_2':{'x':1,'z':5,'protection_ticks':0},
                           'blue_1':{'x':2,'z':5,'protection_ticks':0}},
                'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':5,'direction_x':1,'direction_z':0}]}
        world=self.world(preset); world.step()
        self.assertEqual(world.state['players']['red_2']['life']['vitality']['health'],20)
        world.step(); self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],16)
        world=self.world({'entities':[{'kind':'arrow','player_id':'red_1','x':59.5,'z':10,
                                       'direction_x':1,'direction_z':0}]})
        world.step()
        self.assertFalse(any(e['kind']=='arrow' for e in world.state['entities'].values()))
        self.assertIn('arrow_left_map',[f['kind'] for f in world.last_facts])

    def test_incoming_damage_does_not_cancel_bow_charge(self):
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,
                            'inventory':{'wooden_sword':1,'shears':1,'bow':1,'arrow':1},'held_item':'bow'},
                           'blue_1':{'x':2,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0}}}
        world=self.world(preset)
        send(world,'r0',{'red_1':[req('shoot','shoot',{})],'blue_1':[req('attack','attack',{})]})
        world.step()
        self.assertEqual(world.state['players']['red_1']['life']['vitality']['health'],16)
        self.assertEqual(world.state['players']['red_1']['life']['interaction']['kind'],'shoot')

    def test_cancel_and_switch_held_item_interrupt_charge_without_spending_arrow(self):
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,
                 'inventory':{'wooden_sword':1,'shears':1,'bow':1,'arrow':1},'held_item':'bow'}}}
        for kind,payload in (('cancel',{'channel':'interaction'}),('select_item',{'item':'wooden_sword'})):
            with self.subTest(kind=kind):
                world=self.world(preset); send(world,'r0',{'red_1':[req('shoot','shoot',{})]}); world.step()
                send(world,'r1',{'red_1':[req('interrupt',kind,payload)]}); world.step()
                for _ in range(20): world.step()
                life=world.state['players']['red_1']['life']
                self.assertIsNone(life['interaction'])
                self.assertEqual(life['inventory']['arrow'],1)
                self.assertFalse(any(e['kind']=='arrow' for e in world.state['entities'].values()))

    def test_same_time_terrain_wins_and_player_tie_uses_roster(self):
        preset={'players':{'blue_1':{'x':2.7,'z':1.3,'protection_ticks':0}},
                'entities':[{'kind':'arrow','player_id':'red_1','x':3.5,'z':1,'direction_x':-1,'direction_z':0}]}
        world=self.world(preset); plan=ChangeSet.from_state(world.state)
        plan.terrain['2,0,0']={'instance_id':plan.allocate(),'kind':'wool'}; world.commit(plan)
        world.step()
        self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],20)
        self.assertIn('arrow_collided_terrain',[f['kind'] for f in world.last_facts])
        preset={'players':{'blue_1':{'x':1.3,'z':5,'protection_ticks':0},
                           'green_1':{'x':1.3,'z':5,'protection_ticks':0}},
                'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':5,'direction_x':1,'direction_z':0}]}
        world=self.world(preset); world.step()
        self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],16)
        self.assertEqual(world.state['players']['green_1']['life']['vitality']['health'],20)

    def test_source_eliminated_before_projectile_hit_keeps_credit(self):
        preset={'players':{'blue_1':{'x':2,'z':5,'health':3,'protection_ticks':0,
                            'inventory':{'wooden_sword':1,'shears':1,'gold':7}}},
                'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':5,'direction_x':1,'direction_z':0}]}
        world=self.world(preset); plan=ChangeSet.from_state(world.state)
        team=deepcopy(world.state['teams']['red']); team['bed_state']={'status':'destroyed','destroyed_at':0}
        plan.teams['red']=team
        player=deepcopy(world.state['players']['red_1']); player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
        plan.players['red_1']=player; world.commit(plan)
        world.step(); world.step()
        self.assertEqual(world.state['players']['red_1']['stats']['kills'],1)
        death=next(f['payload'] for f in world.last_facts if f['kind']=='player_died')
        self.assertEqual(death['killer_id'],'red_1')
        self.assertEqual(death['resources']['gold']['destroyed'],7)

    def test_source_waiting_to_respawn_keeps_credit_but_receives_no_resources(self):
        preset={'players':{'blue_1':{'x':2,'z':5,'health':3,'protection_ticks':0,
                            'inventory':{'wooden_sword':1,'shears':1,'gold':7}}},
                'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':5,'direction_x':1,'direction_z':0}]}
        world=self.world(preset); plan=ChangeSet.from_state(world.state)
        player=deepcopy(world.state['players']['red_1'])
        player['life']={'kind':'respawning','died_at':0,'respawn_at':60}; plan.players['red_1']=player
        plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='respawn',created_at=0,
            execute_at=60,phase=10,source_order=0,
            payload={'player_id':'red_1','life_index':1,'respawn_at':60}))
        world.commit(plan); world.step(); world.step()
        self.assertEqual(world.state['players']['red_1']['life']['kind'],'respawning')
        self.assertEqual(world.state['players']['red_1']['stats']['kills'],1)
        death=next(f['payload'] for f in world.last_facts if f['kind']=='player_died')
        self.assertEqual(death['killer_id'],'red_1')
        self.assertEqual(death['resources']['gold']['destroyed'],7)


if __name__=='__main__': unittest.main()
