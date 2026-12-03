"""Batch provenance, pickup, conservative merge and expiry in the real loop."""
from copy import deepcopy
import unittest

from bedwars_arena.core._l2_data_native import scan_pickup_rows
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_generators import expire_ground, generator_attempt
from bedwars_arena.core.l2_items import create_ground, merge_ground, pickup_candidates
from bedwars_arena.core.l2_s2_building_engine import L2S2BuildingEngine
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.core.world import WorldFault
from test_l2_life import LIMITS, enter_phase


class L2GroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,preset=None):
        return L2S2BuildingEngine.create(self.defs,seed=23,limits=LIMITS,match_id='ground',preset=preset)

    def test_partial_pickup_then_same_batch_merge_and_stale_expiry(self):
        bag={'wooden_sword':1,'shears':1,'iron':58,'speed_potion':21}
        preset={'players':{'red_1':{'x':0,'z':0,'inventory':bag}},
                'ground_items':[{'item_key':'iron','quantity':70,'x':0,'z':0}]}
        world=self.world(preset); world.step()
        ground=sorted((e for e in world.state['entities'].values() if e['kind']=='ground_item'),
                      key=lambda e:e['entity_id'])
        self.assertEqual([e['quantity'] for e in ground],[58,6])
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['iron'],64)
        self.assertEqual(ground[0]['source']['batch_id'],ground[1]['source']['batch_id'])
        donor=ground[1]['entity_id']
        expiry=next(t['id'] for t in world.state['execution']['pending_tasks']
                    if t['kind']=='expire_ground_item' and t['payload']['entity_id']==donor)
        world.step(); state=world.state
        remaining=[e for e in state['entities'].values() if e['kind']=='ground_item']
        self.assertEqual(len(remaining),1); self.assertEqual(remaining[0]['quantity'],64)
        self.assertEqual(remaining[0]['entity_id'],ground[0]['entity_id'])
        self.assertIn(expiry,state['execution']['cancelled'])
        merge=next(f['payload'] for f in world.last_facts if f['kind']=='ground_items_merged')
        self.assertEqual((merge['donor_id'],merge['quantity']),(donor,6))
        restored=L2S2BuildingEngine.restore(world.snapshot(),self.defs)
        self.assertEqual(restored.state,state)
        phase=enter_phase(state,2400,0)
        task=next(ScheduledTask.from_dict(t) for t in phase['execution']['pending_tasks'] if t['id']==expiry)
        updated,facts=apply_plan(phase,expire_ground(phase,task),budget=phase['execution_limits'],
                                 validate=lambda value:validate_l2_state(value,self.defs))
        self.assertEqual(facts,())
        self.assertIn(ground[0]['entity_id'],updated['entities'])
        self.assertEqual(updated['execution']['diagnostics'][-1]['reason'],'stale_instance')

    def test_separate_batches_never_merge_even_if_all_other_fields_match(self):
        world=self.world(); plan=ChangeSet.from_state(world.state)
        for amount in (3,5):
            create_ground(plan,world.state,self.defs,tick=0,item='gold',quantity=amount,x=0,z=0,delay=100,
                          source={'kind':'preset','source_id':'training'})
        world.commit(plan)
        before=[e for e in world.state['entities'].values() if e['kind']=='ground_item']
        self.assertEqual(len({e['source']['batch_id'] for e in before}),2)
        world.step(); after=[e for e in world.state['entities'].values() if e['kind']=='ground_item']
        self.assertEqual(sorted(e['quantity'] for e in after),[3,5])
        self.assertNotIn('ground_items_merged',[f['kind'] for f in world.last_facts])

    def test_batch_fields_are_validated_and_creation_fact_keeps_provenance(self):
        preset={'ground_items':[{'item_key':'iron','quantity':70,'x':0,'z':0}]}
        world=self.world(preset); state=world.state
        items=sorted((e for e in state['entities'].values() if e['kind']=='ground_item'),key=lambda e:e['entity_id'])
        facts=[f for f in world.initial_facts if f['kind']=='ground_item_preset']
        self.assertEqual({f['payload']['batch_id'] for f in facts},{items[0]['source']['batch_id']})
        invalid=deepcopy(state); invalid['entities'][items[1]['entity_id']]['pickup_ready_at']=1
        with self.assertRaisesRegex(ValueError,'batch metadata'):
            validate_l2_state(invalid,self.defs,boundary=True)
        invalid=deepcopy(state); invalid['entities'][items[0]['entity_id']]['source']['batch_id']=[]
        with self.assertRaisesRegex(ValueError,'batch ID'):
            validate_l2_state(invalid,self.defs,boundary=True)

    def test_merge_work_limit_faults_without_mutating_its_input(self):
        preset={'ground_items':[{'item_key':'iron','quantity':70,'x':0,'z':0}]}
        state=enter_phase(self.world(preset).state,1,30); before=deepcopy(state)
        with self.assertRaisesRegex(ValueError,'Work budget exceeded'):
            merge_ground(state,self.defs,1,budget=1)
        self.assertEqual(state,before)

        limits=deepcopy(LIMITS); limits['work_items_per_tick']=13
        world=L2S2BuildingEngine.create(self.defs,seed=23,limits=limits,match_id='budget',preset=preset)
        snapshot=world.snapshot()
        with self.assertRaisesRegex(WorldFault,'Work budget exceeded'): world.step()
        self.assertEqual(world.snapshot(),snapshot)
        self.assertIsNotNone(world.fault)

    def test_twelve_seats_pick_one_stack_in_fixed_order_without_sharing(self):
        bag={'wooden_sword':1,'shears':1,'iron':63,'speed_potion':21}
        players={row['player_id']:{'x':0,'z':0,'inventory':deepcopy(bag)}
                 for row in self.defs.scenario.data['players']}
        world=self.world({'players':players,'ground_items':[{'item_key':'iron','quantity':30,'x':0,'z':0}]})
        world.step(); state=world.state
        expected=[row['player_id'] for row in self.defs.scenario.data['players']]
        picks=[f['payload'] for f in world.last_facts if f['kind']=='item_picked_up']
        self.assertEqual([pick['player_id'] for pick in picks],expected)
        self.assertTrue(all(pick['quantity']==1 for pick in picks))
        self.assertTrue(all(state['players'][pid]['life']['inventory']['iron']==64 for pid in expected))
        self.assertEqual(sum(e['quantity'] for e in state['entities'].values() if e['kind']=='ground_item'),18)

    def test_full_stack_does_not_prevent_pickup_of_a_later_item(self):
        bag={'wooden_sword':1,'shears':1,'iron':64,'gold':63,'speed_potion':20}
        preset={'players':{'red_1':{'x':0,'z':0,'inventory':bag}},
                'ground_items':[{'item_key':'iron','quantity':2,'x':0,'z':0},
                                {'item_key':'gold','quantity':2,'x':0,'z':0}]}
        world=self.world(preset);world.step();state=world.state
        self.assertEqual(state['players']['red_1']['life']['inventory']['gold'],64)
        remaining={item['item_key']:item['quantity'] for item in state['entities'].values()
                   if item['kind']=='ground_item'}
        self.assertEqual(remaining,{'iron':2,'gold':1})
        picks=[fact['payload'] for fact in world.last_facts if fact['kind']=='item_picked_up']
        self.assertEqual([(pick['player_id'],pick['item'],pick['quantity']) for pick in picks],
                         [('red_1','gold',1)])

    def test_pickup_scan_keeps_offsets_after_filtering(self):
        profile=self.defs.profile.data
        physics,ground=profile['physics'],profile['ground_items']
        x=physics['player_width']/2+ground['pickup_horizontal_expansion']
        y=physics['player_height']+ground['pickup_vertical_expansion']
        players={
            'red_1':{'life':{'kind':'respawning'}},
            'red_2':{'life':{'kind':'alive','spatial':{'x':0,'z':0}}},
        }
        quantities=[
            {'entity_id':'future','pickup_ready_at':2,'expires_at':8,
             'spatial':{'x':0,'y':0,'z':0}},
            {'entity_id':'expired','pickup_ready_at':0,'expires_at':1,
             'spatial':{'x':0,'y':0,'z':0}},
            {'entity_id':'high','pickup_ready_at':1,'expires_at':8,
             'spatial':{'x':0,'y':y+1,'z':0}},
            {'entity_id':'edge','pickup_ready_at':1,'expires_at':8,
             'spatial':{'x':x,'y':y,'z':0}},
        ]
        args=({'players':players},profile,1,list(players),quantities)
        expected=[(8,'red_2','edge')]
        self.assertEqual(list(pickup_candidates(*args)),expected)
        self.assertEqual(list(pickup_candidates(*args,_borrow_state=True)),expected)
        native=scan_pickup_rows(players,list(players),quantities,1,physics,ground)
        if native is not None:
            self.assertEqual(list(native),[7])

    def test_all_thirteen_streams_have_independent_sources_and_deadlines(self):
        profile=self.defs.profile.data
        for stream in self.defs.map.data['generators']:
            with self.subTest(generator=stream['generator_id']):
                state=self.world().state; gid=stream['generator_id']; rules=profile['generators'][stream['kind']]
                tick=rules['first_spawn_ticks']; state=enter_phase(state,tick,25)
                task=next(ScheduledTask.from_dict(t) for t in state['execution']['pending_tasks']
                          if t['kind']=='generator_spawn' and t['payload']['generator_id']==gid)
                previous=deepcopy(state['generators']); state,facts=apply_plan(
                    state,generator_attempt(state,self.defs,task),budget=LIMITS,
                    validate=lambda value:validate_l2_state(value,self.defs))
                entity=next(e for e in state['entities'].values() if e['kind']=='ground_item')
                self.assertEqual((entity['item_key'],entity['quantity'],entity['source']['source_id']),
                                 (rules['resource'],rules['quantity'],gid))
                self.assertEqual(state['generators'][gid]['next_spawn_at'],tick+rules['period_ticks'])
                self.assertTrue(all(state['generators'][other]==value for other,value in previous.items() if other!=gid))
                self.assertEqual(facts[0].to_dict()['payload']['batch_id'],entity['source']['batch_id'])

    def test_gold_lifetime_limits_base_and_forge_accumulation(self):
        # Phase-level timeline deliberately excludes pickup and other streams;
        # it does not claim that an actual 2500-tick match was simulated.
        for level,period,expected in ((0,100,24),(1,80,30),(2,60,32)):
            with self.subTest(forge=level):
                state=self.world().state
                if level: state['teams']['red']['upgrades']['forge']=level
                peak=0; checked_boundaries=set()
                for tick in range(100,2501,period):
                    state=enter_phase(state,tick,0)
                    due=[ScheduledTask.from_dict(t) for t in state['execution']['pending_tasks']
                         if t['kind']=='expire_ground_item' and t['execute_at']==tick]
                    for task in due:
                        state,_=apply_plan(state,expire_ground(state,task),budget=LIMITS,
                                           validate=lambda value:validate_l2_state(value,self.defs))
                    state=enter_phase(state,tick,25)
                    task=next(ScheduledTask.from_dict(t) for t in state['execution']['pending_tasks']
                              if t['kind']=='generator_spawn' and t['payload']['generator_id']=='north_gold')
                    self.assertEqual(task.execute_at,tick)
                    before_spawn=sum(e['quantity'] for e in state['entities'].values()
                                     if e['kind']=='ground_item' and e['source']['source_id']=='north_gold')
                    state,facts=apply_plan(state,generator_attempt(state,self.defs,task),budget=LIMITS,
                                           validate=lambda value:validate_l2_state(value,self.defs))
                    after_spawn=sum(e['quantity'] for e in state['entities'].values()
                                    if e['kind']=='ground_item' and e['source']['source_id']=='north_gold')
                    peak=max(peak,after_spawn)
                    if level==2 and tick in (1960,2020,2500):
                        # Reach the cap, skip a full attempt, then expire the
                        # first item before refilling on the same due tick.
                        boundary={1960:(31,32,1,2020),2020:(32,32,0,2080),2500:(31,32,1,2560)}[tick]
                        self.assertEqual((before_spawn,after_spawn,len(facts),
                                          state['generators']['north_gold']['next_spawn_at']),boundary)
                        checked_boundaries.add(tick)
                self.assertEqual(peak,expected)
                if level==2: self.assertEqual(checked_boundaries,{1960,2020,2500})


if __name__=='__main__': unittest.main()
