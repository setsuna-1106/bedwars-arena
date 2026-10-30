"""L2 boundary construction and atomic restoration; no gameplay ticks."""

from copy import deepcopy
import random
import unittest

from bedwars_arena.core.definitions import _overlap
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import L2Boundary, _ground_supported, live_damage_target, validate_l2_state
from bedwars_arena.core.transactions import ChangeSet


LIMITS = {'schema_version':1, 'purpose':'temporary_test', 'active_scheduled_tasks':512,
          'pending_intents':512, 'ground_entities':128, 'other_entities':128,
          'seen_messages_and_requests':50000, 'work_items_per_tick':2048,
          'input_bytes_per_player_per_round':4096, 'public_references_per_team':4096,
          'pending_feedback_per_player':1024}


class L2BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions = load_l2_definitions()

    def world(self,preset=None,limits=None):
        return L2Boundary.create(self.definitions,seed=101,match_id='s1-test',
                                 limits=LIMITS if limits is None else limits,preset=preset)

    def test_initial_timers_roster_and_snapshot(self):
        world = self.world(); state = world.state
        self.assertEqual((len(state['players']),len(state['teams']),len(state['terrain']),
                          len(state['generators']),len(state['containers'])), (12,4,2020,13,4))
        self.assertEqual(len(state['execution']['pending_tasks']),39)
        self.assertTrue(all(p['life']['regeneration']['next_trigger_at'] == 80 for p in state['players'].values()))
        self.assertEqual(len(world.initial_facts),12)
        snap = world.snapshot(); restored = L2Boundary.restore(snap,self.definitions)
        self.assertEqual(restored.state,state)
        snap['state']['players']['red_1']['life']['vitality']['health'] = 1
        self.assertEqual(world.state['players']['red_1']['life']['vitality']['health'],20)
        facts = world.initial_facts; facts[0]['payload'].clear()
        self.assertTrue(world.initial_facts[0]['payload'])

    def test_preset_types_and_entity_schedules_round_trip(self):
        world = self.world({'source':'test-preset','beds':{'blue':False},
                            'containers':{'red':{'iron':10,'wool':3}},
                            'players':{'red_1':{'health':12,'absorption':3,
                                'effects':[{'kind':'absorption','duration_ticks':500},
                                           {'kind':'invisibility','duration_ticks':50},
                                           {'kind':'speed','duration_ticks':600}]}},
                            'ground_items':[{'item_key':'iron','quantity':65,'x':0,'z':0}],
                            'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':10,
                                         'direction_x':1,'direction_z':0},
                                        {'kind':'tnt','player_id':'blue_1','x':1,'z':1}]})
        state = world.state
        self.assertEqual(state['teams']['blue']['bed_state']['status'],'destroyed')
        self.assertEqual(state['containers']['red']['inventory'],{'iron':10,'wool':3})
        self.assertEqual(sorted(entity['kind'] for entity in state['entities'].values()),
                         ['arrow','ground_item','ground_item','tnt'])
        self.assertEqual(len(world.initial_facts),16)
        speed=next(effect for effect in state['players']['red_1']['life']['effects']
                   if effect['effect_type']=='speed')
        self.assertEqual(speed['level'],1)
        self.assertEqual(L2Boundary.restore(world.snapshot(),self.definitions).state,state)
        tampered = world.snapshot()
        arrow = next(e for e in tampered['state']['entities'].values() if e['kind']=='arrow')
        arrow['source']['life_index'] = 2
        with self.assertRaisesRegex(ValueError,'future'):
            L2Boundary.restore(tampered,self.definitions)

    def test_transaction_updates_chest_atomically_and_rejects_invalid(self):
        world = self.world(); before = world.snapshot()
        plan = ChangeSet.from_state(world.state)
        plan.containers['red'] = {'team_id':'red','inventory':{'iron':64}}
        world.commit(plan)
        self.assertEqual(world.state['containers']['red']['inventory'],{'iron':64})
        after = world.snapshot()
        bad = ChangeSet.from_state(world.state)
        bad.containers['red'] = {'team_id':'red','inventory':{'diamond_sword':1}}
        with self.assertRaisesRegex(ValueError,'cannot be stored'):
            world.commit(bad)
        self.assertEqual(world.snapshot(),after)
        with self.assertRaisesRegex(ValueError,'Stale'):
            world.commit(plan)
        self.assertNotEqual(before,after)

    def test_malformed_preset_and_snapshot_rejected(self):
        with self.assertRaisesRegex(ValueError,'Explicit'):
            self.world(limits={})
        with self.assertRaisesRegex(ValueError,'temporary_test'):
            self.world(limits={**LIMITS,'purpose':'formal'})
        with self.assertRaisesRegex(ValueError,'Absorption'):
            self.world({'players':{'red_1':{'absorption':1}}})
        with self.assertRaisesRegex(ValueError,'body'):
            self.world({'players':{'red_1':{'x':60}}})
        with self.assertRaisesRegex(ValueError,'Invalid preset independent entity'):
            self.world({'entities':[{'kind':'unknown','player_id':'red_1'}]})
        with self.assertRaisesRegex(ValueError,'TNT position'):
            self.world({'entities':[{'kind':'tnt','player_id':'red_1','x':0,'z':0}]})
        world = self.world(); snap = world.snapshot()
        snap['runtime']['code_sha256'] = 'wrong'
        with self.assertRaisesRegex(ValueError,'runtime'):
            L2Boundary.restore(snap,self.definitions)
        snap = world.snapshot(); snap['state']['execution']['pending_tasks'].clear()
        with self.assertRaisesRegex(ValueError,'missing schedule'):
            L2Boundary.restore(snap,self.definitions)
        snap = world.snapshot(); snap['state']['execution']['rng_states'] = None
        with self.assertRaisesRegex(ValueError,'RNG streams'):
            L2Boundary.restore(snap,self.definitions)

    def test_low_capacity_fails_without_publishing(self):
        limits = deepcopy(LIMITS); limits['active_scheduled_tasks'] = 38
        with self.assertRaisesRegex(ValueError,'budget exceeded'):
            self.world(limits=limits)

    def test_local_ground_support_matches_rectangle_overlap(self):
        cells={(-2,-1),(-1,-1),(0,0),(3,4)}
        cases=[(-1,0,-1,0),(1,2,0,1),(-2,-1,0,1),(-0.1,0.1,-0.1,0.1),
               (-1.0,-0.5,-1.0,-0.5),(2.5,3.0,4.0,5.0),(3.0,3.1,4.0,4.1)]
        rng=random.Random(731)
        for _ in range(1000):
            x,z=rng.uniform(-5,5),rng.uniform(-5,5)
            cases.append((x,x+rng.uniform(0.01,2),z,z+rng.uniform(0.01,2)))
        for body in cases:
            expected=any(_overlap(body,(x,x+1,z,z+1)) for x,z in cells)
            self.assertEqual(_ground_supported(body,cells),expected,body)

    def test_cancelled_entity_expiry_is_not_a_matching_schedule(self):
        world=self.world({'ground_items':[{'item_key':'iron','quantity':1,'x':1,'z':1},
                                          {'item_key':'iron','quantity':1,'x':2,'z':1}]})
        state=world.state;entities=list(state['entities'])
        tasks=[task for task in state['execution']['pending_tasks']
               if task['kind']=='expire_ground_item' and task['payload']['entity_id'] in entities]
        self.assertEqual(len(tasks),2)
        validate_l2_state(state,self.definitions,boundary=True)
        state['execution']['cancelled'].append(tasks[0]['id'])
        with self.assertRaisesRegex(ValueError,'Entity missing matching schedule'):
            validate_l2_state(state,self.definitions,boundary=True)

    def test_delayed_damage_keeps_original_source_and_target_life(self):
        world = self.world({'entities':[{'kind':'arrow','player_id':'red_1','x':0,'z':10,
                                         'direction_x':1,'direction_z':0}]})
        state = world.state
        arrow_id = next(iter(state['entities']))
        payload = {'source':{'player_id':'red_1','life_index':1,'team_id':'red','entity_id':arrow_id,'entity_created_at':0},
                   'target':{'player_id':'blue_1','life_index':1},'mechanism':'arrow',
                   'amount':4,'knockback_x':0.2,'knockback_z':0}
        self.assertEqual(live_damage_target(payload,state),'blue_1')
        del state['entities'][arrow_id]
        state['players']['red_1']['life'] = {'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
        self.assertEqual(live_damage_target(payload,state),'blue_1')
        state['players']['blue_1']['life_index'] = 2
        self.assertIsNone(live_damage_target(payload,state))


if __name__ == '__main__':
    unittest.main()
