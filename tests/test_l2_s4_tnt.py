"""S4 timed TNT, pre-blast geometry and support in the real phase loop."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_s4_engine import L2S4Engine
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.transactions import ChangeSet
from test_l2_life import LIMITS
from test_l2_s3_engine import send, req


class L2S4TntTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,preset=None):
        return L2S4Engine.create(self.defs,seed=61,limits=LIMITS,match_id='s4-tnt',preset=preset)

    @staticmethod
    def equipment(x,z,fx=1,fz=0):
        return {'x':x,'z':z,'facing_x':fx,'facing_z':fz,
                'inventory':{'wooden_sword':1,'shears':1,'tnt':2},'held_item':'tnt'}

    def test_placement_waits_four_ticks_and_only_success_removes_protection(self):
        world=self.world({'players':{'red_1':self.equipment(4.5,0.5)}})
        send(world,'r0',{'red_1':[req('tnt','place_tnt',{'x':4,'z':0})]})
        for _ in range(4): world.step()
        self.assertTrue(any(e['effect_type']=='spawn_protection' for e in world.state['players']['red_1']['life']['effects']))
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['tnt'],2)
        self.assertFalse(any(e['kind']=='tnt' for e in world.state['entities'].values()))
        world.step(); entity=next(e for e in world.state['entities'].values() if e['kind']=='tnt')
        self.assertEqual((entity['created_at'],entity['detonate_at']),(5,85))
        self.assertEqual(entity['cell'],{'x':4,'z':0})
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['tnt'],1)
        self.assertFalse(any(e['effect_type']=='spawn_protection' for e in world.state['players']['red_1']['life']['effects']))
        self.assertIsNone(world.state['players']['red_1']['life']['interaction'])
        invalid=self.world({'players':{'red_1':self.equipment(0,49,0,-1)}})
        send(invalid,'r0',{'red_1':[req('tnt','place_tnt',{'x':0,'z':48})]}); invalid.step()
        self.assertEqual(invalid.state['execution']['request_records']['red_1']['tnt']['result']['reason'],'PROTECTED_REGION')
        self.assertEqual(invalid.state['players']['red_1']['life']['inventory']['tnt'],2)
        self.assertTrue(any(e['effect_type']=='spawn_protection' for e in invalid.state['players']['red_1']['life']['effects']))

    def test_competing_placements_recheck_without_consuming_loser(self):
        preset={'players':{'red_1':self.equipment(4.5,0.5),'blue_1':self.equipment(4.5,0.5)}}
        world=self.world(preset)
        send(world,'r0',{'red_1':[req('r','place_tnt',{'x':4,'z':0})],
                         'blue_1':[req('b','place_tnt',{'x':4,'z':0})]})
        for _ in range(5): world.step()
        self.assertEqual(len([e for e in world.state['entities'].values() if e['kind']=='tnt']),1)
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['tnt'],1)
        self.assertEqual(world.state['players']['blue_1']['life']['inventory']['tnt'],2)
        self.assertEqual(world.state['execution']['action_outcomes']['blue_1'][0]['status'],'interrupted')

    def test_preblast_shield_and_self_damage(self):
        preset={'players':{'red_1':{'x':4.5,'z':0.5,'protection_ticks':100},
                           'blue_1':{'x':6.5,'z':0.5,'protection_ticks':0}},
                'entities':[{'kind':'tnt','player_id':'red_1','x':4,'z':0}]}
        world=self.world(preset); plan=ChangeSet.from_state(world.state)
        plan.terrain['5,0,0']={'instance_id':plan.allocate(),'kind':'wool'}; world.commit(plan)
        for _ in range(80): world.step()
        self.assertNotIn('5,0,0',world.state['terrain'])
        self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],20)
        self.assertEqual(world.state['players']['red_1']['life']['vitality']['health'],14)
        self.assertTrue(any(e['effect_type']=='spawn_protection' for e in world.state['players']['red_1']['life']['effects']))
        self.assertEqual([f['kind'] for f in world.last_facts if f['kind']=='tnt_hit'],['tnt_hit'])

    def test_same_tick_explosions_use_prior_committed_terrain(self):
        preset={'players':{'blue_1':{'x':6.5,'z':0.5,'protection_ticks':0}},
                'entities':[{'kind':'tnt','player_id':'red_1','x':4,'z':0},
                            {'kind':'tnt','player_id':'green_1','x':4,'z':1}]}
        world=self.world(preset); plan=ChangeSet.from_state(world.state)
        plan.terrain['5,0,0']={'instance_id':plan.allocate(),'kind':'wool'}; world.commit(plan)
        for _ in range(80): world.step()
        self.assertNotIn('5,0,0',world.state['terrain'])
        hits=[f['payload'] for f in world.last_facts if f['kind']=='tnt_hit' and f['payload']['target_player_id']=='blue_1']
        self.assertEqual(len(hits),1)
        self.assertEqual(hits[0]['player_id'],'green_1')
        explosions=[f for f in world.last_facts if f['kind']=='tnt_exploded']
        self.assertEqual(len(explosions),2)
        self.assertEqual(explosions[0]['payload']['player_id'],'red_1')

    def test_friendly_fire_is_blocked_but_enemies_take_damage(self):
        preset={'players':{'red_2':{'x':4.5,'z':0.5,'protection_ticks':0},
                           'blue_1':{'x':4.5,'z':1.5,'protection_ticks':0}},
                'entities':[{'kind':'tnt','player_id':'red_1','x':4,'z':0}]}
        world=self.world(preset)
        for _ in range(80): world.step()
        teammate=world.state['players']['red_2']['life']
        self.assertEqual(teammate['vitality']['health'],20)
        self.assertEqual((teammate['spatial']['knockback_x'],teammate['spatial']['knockback_z']),(0,0))
        self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],15.5)

    def test_distance_boundary_and_bed_immunity(self):
        preset={'players':{'blue_1':{'x':8.5,'z':0.5,'protection_ticks':0},
                           'green_1':{'x':6.5,'z':0.5,'protection_ticks':0}},
                'entities':[{'kind':'tnt','player_id':'red_1','x':4,'z':0}]}
        world=self.world(preset)
        for _ in range(80): world.step()
        self.assertEqual(world.state['players']['blue_1']['life']['vitality']['health'],20)
        self.assertEqual(world.state['players']['green_1']['life']['vitality']['health'],17)
        self.assertAlmostEqual(world.state['players']['green_1']['life']['spatial']['knockback_x'],0.225)
        world=self.world({'entities':[{'kind':'tnt','player_id':'red_1','x':42,'z':-1}]})
        for _ in range(80): world.step()
        self.assertEqual(world.state['teams']['blue']['bed_state']['status'],'present')

    def test_tnt_keeps_original_source_across_respawn_and_credits_new_life(self):
        preset={'players':{'red_1':{'x':0,'z':49,'health':4,'protection_ticks':0},
                           'blue_1':{'x':1,'z':49,'facing_x':-1,'facing_z':0,'protection_ticks':0},
                           'green_1':{'x':4.5,'z':1.5,'health':3,'protection_ticks':0,
                              'inventory':{'wooden_sword':1,'shears':1,'diamond':2}}},
                'entities':[{'kind':'tnt','player_id':'red_1','x':4,'z':0}]}
        world=self.world(preset); send(world,'r0',{'blue_1':[req('attack','attack',{})]})
        world.step(); self.assertEqual(world.state['players']['red_1']['life']['kind'],'respawning')
        for _ in range(79): world.step()
        red=world.state['players']['red_1']
        self.assertEqual((red['life_index'],red['life']['kind']),(2,'alive'))
        self.assertEqual(red['stats']['kills'],1)
        self.assertEqual(red['life']['inventory']['diamond'],2)
        death=next(f['payload'] for f in world.last_facts
                   if f['kind']=='player_died' and f['payload']['player_id']=='green_1')
        self.assertEqual(death['killer_id'],'red_1')

    def test_arrow_and_tnt_timers_survive_midflight_snapshot(self):
        preset={'entities':[{'kind':'tnt','player_id':'red_1','x':4,'z':0},
                            {'kind':'arrow','player_id':'blue_1','x':0,'z':10,
                             'direction_x':1,'direction_z':0}]}
        world=self.world(preset)
        for _ in range(20): world.step()
        restored=L2S4Engine.restore(world.snapshot(),self.defs)
        for _ in range(60):
            self.assertEqual(world.step(),restored.step())
            self.assertEqual(world.last_facts,restored.last_facts)
        self.assertFalse(any(e['kind'] in ('arrow','tnt') for e in world.state['entities'].values()))
        self.assertIn('tnt_exploded',[f['kind'] for f in world.last_facts])

    def test_blast_bridge_collapse_void_and_other_tnt_keeps_fuse(self):
        world=self.world({'entities':[{'kind':'tnt','player_id':'red_1','x':8,'z':0}]})
        plan=ChangeSet.from_state(world.state)
        for key,kind in (('9,-1,0','wool'),('9,0,0','end_stone'),('9,-1,1','wool'),
                         ('6,0,0','wood'),('5,0,0','wood'),('7,0,2','end_stone')):
            plan.terrain[key]={'instance_id':plan.allocate(),'kind':kind}
        for pid in ('blue_1','red_2'):
            player=deepcopy(world.state['players'][pid])
            player['life']['spatial'].update(x=9.5,z=1.5,facing_x=-1,facing_z=0)
            plan.players[pid]=player
        batch=plan.allocate(); eid=plan.allocate(); plan.entities[eid]={'entity_id':eid,'kind':'ground_item','item_key':'gold','quantity':1,
            'spatial':{'x':9.5,'z':1.5,'y':0.125},'created_at':0,'pickup_ready_at':100,'expires_at':2400,
            'source':{'kind':'preset','source_id':'training','batch_id':batch}}
        plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='expire_ground_item',
            created_at=0,execute_at=2400,phase=0,source_order=0,payload={'entity_id':eid}))
        world.commit(plan); world.step()
        plan=ChangeSet.from_state(world.state); later=plan.allocate()
        plan.entities[later]={'entity_id':later,'kind':'tnt','created_at':1,'detonate_at':81,
                             'cell':{'x':9,'z':1},'source':{'player_id':'red_1','life_index':1,'team_id':'red'}}
        plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='explode_tnt',created_at=1,
            execute_at=81,phase=45,source_order=0,payload={'entity_id':later}))
        world.commit(plan)
        for _ in range(79): world.step()
        state=world.state
        for key in ('9,-1,0','9,0,0','9,-1,1','6,0,0'): self.assertNotIn(key,state['terrain'])
        for key in ('5,0,0','7,0,2','8,-1,0'): self.assertIn(key,state['terrain'])
        self.assertNotIn(eid,state['entities'])
        self.assertIn(later,state['entities']); self.assertEqual(state['entities'][later]['detonate_at'],81)
        self.assertEqual(state['players']['blue_1']['life']['kind'],'respawning')
        self.assertEqual(next(f['payload']['reason'] for f in world.last_facts if f['kind']=='player_died'),'void')
        self.assertEqual(state['players']['red_2']['life']['kind'],'respawning')
        ally_death=next(f['payload'] for f in world.last_facts
                        if f['kind']=='player_died' and f['payload']['player_id']=='red_2')
        self.assertEqual(ally_death['reason'],'void')
        self.assertFalse(any(f['kind']=='tnt_hit' and f['payload']['target_player_id']=='red_2'
                             for f in world.last_facts))
        world.step(); self.assertNotIn(later,world.state['entities'])
        self.assertIn('tnt_exploded',[f['kind'] for f in world.last_facts])


if __name__=='__main__': unittest.main()
