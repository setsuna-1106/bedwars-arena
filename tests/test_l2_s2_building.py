"""Actual tick and public-reference tests for L2 material construction."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_s2_building_engine import L2S2BuildingEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from test_l2_life import LIMITS
from test_l2_s3_engine import req, send


class L2BuildingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,preset=None):
        return L2S2BuildingEngine.create(self.defs,seed=19,limits=LIMITS,match_id='building',preset=preset)

    @staticmethod
    def player(x=3.5,z=0.5,held='shears',extra=None):
        bag={'wooden_sword':1,'shears':1}; bag.update(extra or {})
        return {'x':x,'z':z,'facing_x':1,'facing_z':0,'inventory':bag,'held_item':held}

    def add_wall(self,world,material='wool',x=5,z=0):
        plan=ChangeSet.from_state(world.state); instance=plan.allocate()
        plan.terrain[f'{x},0,{z}']={'instance_id':instance,'kind':material}; world.commit(plan)
        return instance

    def open_and_send(self,match,round_id,requests):
        match.open_round(round_id); state=match.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                  'decision_round_id':round_id,'observed_tick':state['tick'],'life_index':p['life_index'],
                  'requests':requests.get(pid,[])} for pid,p in state['players'].items() if p['life']['kind']=='alive']
        match.receive_actions_batch(packets); match.seal_round()

    @staticmethod
    def reference(obs,x=5,z=0,layer='wall'):
        cell=next(c for c in obs['visible_cells'] if c['x']==x and c['z']==z)
        return cell[layer]['reference']

    def test_wall_placement_competition_takes_four_ticks_and_one_item(self):
        p=self.player(held='wool',extra={'wool':2})
        world=self.world({'players':{'red_1':p,'blue_1':deepcopy(p)}})
        payload={'x':5,'z':0,'layer':'wall'}
        send(world,'r0',{'red_1':[req('red','place_block',payload)],
                         'blue_1':[req('blue','place_block',payload)]})
        for _ in range(4): world.step()
        self.assertNotIn('5,0,0',world.state['terrain'])
        world.step(); state=world.state
        self.assertEqual(state['terrain']['5,0,0']['kind'],'wool')
        self.assertEqual(state['players']['red_1']['life']['inventory']['wool'],1)
        self.assertEqual(state['players']['blue_1']['life']['inventory']['wool'],2)
        self.assertEqual(state['execution']['action_outcomes']['blue_1'][-1]['reason'],'TARGET_INVALIDATED')
        self.assertEqual([f['kind'] for f in world.last_facts].count('block_placed'),1)

    def test_bridge_needs_neighbor_and_protected_placement_never_consumes(self):
        p=self.player(8.5,0.5,held='end_stone',extra={'end_stone':2})
        world=self.world({'players':{'red_1':p}})
        send(world,'r0',{'red_1':[req('unsupported','place_block',{'x':10,'z':0,'layer':'bridge'})]})
        world.step()
        self.assertEqual(world.state['execution']['request_records']['red_1']['unsupported']['result']['reason'],
                         'UNSUPPORTED_BLOCK')
        send(world,'r1',{'red_1':[req('bridge','place_block',{'x':9,'z':0,'layer':'bridge'})]})
        for _ in range(5): world.step()
        self.assertEqual(world.state['terrain']['9,-1,0']['kind'],'end_stone')
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['end_stone'],1)
        p=self.player(0,49,held='wood',extra={'wood':1}); p.update(facing_x=0,facing_z=-1)
        protected=self.world({'players':{'red_1':p}})
        send(protected,'r0',{'red_1':[req('forbidden','place_block',{'x':0,'z':48,'layer':'wall'})]})
        protected.step()
        self.assertEqual(protected.state['execution']['request_records']['red_1']['forbidden']['result']['reason'],
                         'PROTECTED_REGION')
        self.assertEqual(protected.state['players']['red_1']['life']['inventory']['wood'],1)

    def test_break_public_reference_uses_independent_work_and_recovers_once(self):
        p=self.player(); world=self.world({'players':{'red_1':p,'red_2':deepcopy(p)}})
        old=self.add_wall(world); match=L2MatchBoundary(world,episode_limit_ticks=40)
        match.open_round('r0'); ref=self.reference(match.observe('red_1'))
        state=match.state; packets=[]
        for pid,player in state['players'].items():
            requests=[req('break','break_block',{'reference':ref})] if pid in ('red_1','red_2') else []
            packets.append({'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                            'observed_tick':0,'life_index':player['life_index'],'requests':requests})
        match.receive_actions_batch(packets); match.seal_round(); match.advance()
        self.assertEqual(match.state['players']['red_1']['life']['interaction']['progress'],0)
        for _ in range(19): match.advance()
        self.assertEqual(match.state['players']['red_1']['life']['interaction']['progress'],380)
        snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.defs,world_type=L2S2BuildingEngine)
        match.advance(); restored.advance(); state=match.state
        self.assertEqual(state,restored.state)
        self.assertNotIn('5,0,0',state['terrain'])
        self.assertEqual(state['players']['red_1']['life']['inventory']['wool'],1)
        self.assertNotIn('wool',state['players']['red_2']['life']['inventory'])
        self.assertEqual(state['execution']['action_outcomes']['red_2'][-1]['reason'],'TARGET_INVALIDATED')
        fact=next(f for f in world.last_facts if f['kind']=='block_broken')
        self.assertEqual(fact['payload']['instance_id'],old)
        self.assertEqual(fact['payload']['recovery'],{'received':1,'dropped':0,'destroyed':0})

    def test_work_reads_upgrade_after_previous_phase_35(self):
        players={'red_1':self.player(),'red_2':self.player(5,46,held='wooden_sword',extra={'diamond':2})}
        world=self.world({'players':players}); self.add_wall(world)
        match=L2MatchBoundary(world,episode_limit_ticks=4); match.open_round('r0')
        ref=self.reference(match.observe('red_1')); state=match.state
        packets=[]
        for pid,p in state['players'].items():
            requests=[req('break','break_block',{'reference':ref})] if pid=='red_1' else []
            packets.append({'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                            'observed_tick':0,'life_index':p['life_index'],'requests':requests})
        match.receive_actions_batch(packets); match.seal_round(); match.advance()
        self.open_and_send(match,'r1',{'red_2':[req('upgrade','buy_upgrade',
                                      {'upgrade':'maniac_miner','target_level':1})]})
        match.advance(); self.assertEqual(match.state['players']['red_1']['life']['interaction']['progress'],20)
        match.advance(); self.assertEqual(match.state['players']['red_1']['life']['interaction']['progress'],45)

    def test_stale_foreign_and_unknown_references_all_fail_identically(self):
        world=self.world({'players':{'red_1':self.player()}}); self.add_wall(world)
        match=L2MatchBoundary(world,episode_limit_ticks=4); match.open_round('r0')
        ref=self.reference(match.observe('red_1')); plan=ChangeSet.from_state(world.state)
        plan.terrain['5,0,0']={'instance_id':plan.allocate(),'kind':'wool'}; world.commit(plan)
        state=match.state
        packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('stale','break_block',{'reference':ref})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round(); match.advance()
        self.assertEqual(match.state['execution']['request_records']['red_1']['stale']['result']['reason'],'INVALID_TARGET')
        for index,ref in enumerate(('blue-r0000000000000001','red-r000000000000ffff'),1):
            self.open_and_send(match,f'r{index}',{'red_1':[req(f'bad{index}','break_block',{'reference':ref})]})
            match.advance()
            self.assertEqual(match.state['execution']['request_records']['red_1'][f'bad{index}']['result']['reason'],
                             'INVALID_TARGET')

    def test_active_break_does_not_damage_replacement_in_same_cell_after_restore(self):
        world=self.world({'players':{'red_1':self.player()}}); old=self.add_wall(world)
        match=L2MatchBoundary(world,episode_limit_ticks=6); match.open_round('r0')
        old_ref=self.reference(match.observe('red_1')); state=match.state
        packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],
                  'requests':[req('break','break_block',{'reference':old_ref})] if pid=='red_1' else []}
                 for pid,player in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round(); match.advance(); match.advance()
        action=match.state['players']['red_1']['life']['interaction']
        self.assertEqual((action['target']['instance_id'],action['progress']),(old,20))

        plan=ChangeSet.from_state(world.state); replacement=plan.allocate()
        plan.terrain['5,0,0']={'instance_id':replacement,'kind':'wool'}; world.commit(plan)
        restored=L2MatchBoundary.restore(match.snapshot(),self.defs,world_type=L2S2BuildingEngine)
        match.advance(); restored.advance(); state=match.state
        self.assertEqual(state,restored.state)
        self.assertEqual(state['terrain']['5,0,0'],{'instance_id':replacement,'kind':'wool'})
        self.assertIsNone(state['players']['red_1']['life']['interaction'])
        self.assertNotIn('wool',state['players']['red_1']['life']['inventory'])
        outcome=state['execution']['action_outcomes']['red_1'][-1]
        self.assertEqual((outcome['request_id'],outcome['status'],outcome['reason']),
                         ('break','interrupted','TARGET_INVALIDATED'))
        self.assertFalse(any(fact['kind']=='block_broken' for fact in world.last_facts))

        match.open_round('r1'); restored.open_round('r1')
        new_ref=self.reference(match.observe('red_1'))
        self.assertNotEqual(new_ref,old_ref)
        self.assertEqual(restored.observe('red_1'),match.observe('red_1'))

    def test_interrupted_break_does_not_resume_after_player_rebuilds_same_cell(self):
        players={'red_1':self.player(held='wooden_sword'),
                 'red_2':self.player(),
                 'red_3':self.player(held='wool',extra={'wool':1})}
        world=self.world({'players':players}); old=self.add_wall(world)
        match=L2MatchBoundary(world,episode_limit_ticks=30); match.open_round('r0')
        old_ref=self.reference(match.observe('red_1')); state=match.state
        packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],
                  'requests':[req('break','break_block',{'reference':old_ref})] if pid in ('red_1','red_2') else []}
                 for pid,player in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round()
        for _ in range(21): match.advance()
        self.assertNotIn('5,0,0',match.state['terrain'])
        self.assertEqual(match.state['players']['red_1']['life']['interaction']['target']['instance_id'],old)
        self.assertEqual(match.state['players']['red_2']['life']['inventory']['wool'],1)

        self.open_and_send(match,'r1',{'red_3':[req('rebuild','place_block',{'x':5,'z':0,'layer':'wall'})]})
        match.advance(); state=match.state
        self.assertEqual(state['execution']['action_outcomes']['red_1'][-1]['reason'],'TARGET_INVALIDATED')
        self.assertIsNone(state['players']['red_1']['life']['interaction'])
        restored=L2MatchBoundary.restore(match.snapshot(),self.defs,world_type=L2S2BuildingEngine)
        for _ in range(4): match.advance(); restored.advance()
        state=match.state; self.assertEqual(state,restored.state)
        new=state['terrain']['5,0,0']; self.assertEqual(new['kind'],'wool')
        self.assertNotEqual(new['instance_id'],old)
        self.assertIsNone(state['players']['red_1']['life']['interaction'])
        self.assertNotIn('wool',state['players']['red_1']['life']['inventory'])
        self.assertNotIn('wool',state['players']['red_3']['life']['inventory'])
        self.assertEqual(state['players']['red_2']['life']['inventory']['wool'],1)
        match.open_round('r2'); restored.open_round('r2')
        self.assertNotEqual(self.reference(match.observe('red_1')),old_ref)
        self.assertEqual(match.observe('red_1'),restored.observe('red_1'))

    def test_reference_that_becomes_hidden_is_rejected_at_execution(self):
        world=self.world({'players':{'red_1':self.player()}}); self.add_wall(world)
        match=L2MatchBoundary(world,episode_limit_ticks=2); match.open_round('r0')
        ref=self.reference(match.observe('red_1')); plan=ChangeSet.from_state(world.state)
        player=deepcopy(world.state['players']['red_1']); player['life']['spatial'].update(x=0,z=49)
        plan.players['red_1']=player; world.commit(plan); state=match.state
        packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('hidden','break_block',{'reference':ref})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round(); match.advance()
        self.assertEqual(match.state['execution']['request_records']['red_1']['hidden']['result']['reason'],
                         'INVALID_TARGET')
        self.assertEqual(match.state['terrain']['5,0,0']['kind'],'wool')

    def test_material_tool_work_thresholds_and_recovery(self):
        # Start real actions, then use trusted fixtures near each threshold; the
        # separate 20- and 50-tick tests exercise elapsed time without a jump.
        cases=[('wool','wooden_sword',None,80,0),('wool','shears',None,20,1),
               ('wood','wooden_sword',None,160,0),('wood','axe_1',1,60,1),('wood','axe_2',2,30,1),
               ('end_stone','wooden_sword',None,240,0),('end_stone','pickaxe_1',1,100,1),
               ('end_stone','pickaxe_2',2,50,1)]
        for material,held,tier,duration,recovered in cases:
            with self.subTest(material=material,held=held):
                extra={held:1} if held not in ('wooden_sword','shears') else {}
                p=self.player(held=held,extra=extra)
                if tier is not None: p[('axe_tier' if held.startswith('axe') else 'pickaxe_tier')]=tier
                world=self.world({'players':{'red_1':p}}); self.add_wall(world,material)
                match=L2MatchBoundary(world,episode_limit_ticks=4); match.open_round('r0')
                ref=self.reference(match.observe('red_1')); state=match.state
                packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                          'observed_tick':0,'life_index':p['life_index'],
                          'requests':[req('break','break_block',{'reference':ref})] if pid=='red_1' else []}
                         for pid,p in state['players'].items()]
                match.receive_actions_batch(packets); match.seal_round(); match.advance()
                plan=ChangeSet.from_state(world.state); player=deepcopy(world.state['players']['red_1'])
                player['life']['interaction']['progress']=duration*20-40
                plan.players['red_1']=player; world.commit(plan)
                match.advance(); self.assertIn('5,0,0',match.state['terrain'])
                match.advance(); self.assertNotIn('5,0,0',match.state['terrain'])
                fact=next(f for f in world.last_facts if f['kind']=='block_broken')
                self.assertEqual(fact['payload']['recovery']['received'],recovered)

    def test_invalid_saved_block_target_is_rejected_on_restore(self):
        world=self.world({'players':{'red_1':self.player()}}); self.add_wall(world)
        match=L2MatchBoundary(world,episode_limit_ticks=3); match.open_round('r0')
        ref=self.reference(match.observe('red_1')); state=match.state
        packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('break','break_block',{'reference':ref})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round(); match.advance()
        snapshot=match.snapshot(); snapshot['world']['state']['players']['red_1']['life']['interaction']['target']['instance_id']='fake'
        with self.assertRaisesRegex(ValueError,'block target'):
            L2MatchBoundary.restore(snapshot,self.defs,world_type=L2S2BuildingEngine)

    def test_sealed_reference_request_restores_before_first_execution(self):
        world=self.world({'players':{'red_1':self.player()}}); self.add_wall(world)
        match=L2MatchBoundary(world,episode_limit_ticks=3); match.open_round('r0')
        ref=self.reference(match.observe('red_1')); state=match.state
        packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('break','break_block',{'reference':ref})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round()
        restored=L2MatchBoundary.restore(match.snapshot(),self.defs,world_type=L2S2BuildingEngine)
        match.advance(); restored.advance()
        self.assertEqual(match.state,restored.state)
        self.assertEqual(match.state['execution']['request_records']['red_1']['break']['result']['reason'],'OK')
        self.assertEqual(match.state['players']['red_1']['life']['interaction']['progress'],0)

    def test_wall_does_not_destroy_ground_item_already_in_cell(self):
        p=self.player(held='wood',extra={'wood':1})
        world=self.world({'players':{'red_1':p},'ground_items':[{'item_key':'iron','quantity':3,'x':5.5,'z':0.5}]})
        send(world,'r0',{'red_1':[req('wall','place_block',{'x':5,'z':0,'layer':'wall'})]})
        for _ in range(5): world.step()
        self.assertEqual(world.state['terrain']['5,0,0']['kind'],'wood')
        self.assertEqual(sum(e['quantity'] for e in world.state['entities'].values()
                             if e['kind']=='ground_item' and e['item_key']=='iron'),3)

    def test_wall_around_in_flight_arrow_collides_on_next_sweep(self):
        p=self.player(held='wool',extra={'wool':1})
        preset={'players':{'red_1':p},'entities':[{'kind':'arrow','player_id':'red_1',
                  'x':0.5,'z':0.5,'direction_x':1,'direction_z':0}]}
        world=self.world(preset)
        send(world,'r0',{'red_1':[req('wall','place_block',{'x':5,'z':0,'layer':'wall'})]})
        for _ in range(5): world.step()
        self.assertEqual(world.state['terrain']['5,0,0']['kind'],'wool')
        self.assertEqual(next(e for e in world.state['entities'].values() if e['kind']=='arrow')['spatial']['x'],5.5)
        world.step()
        self.assertFalse(any(e['kind']=='arrow' for e in world.state['entities'].values()))
        collision=next(f for f in world.last_facts if f['kind']=='arrow_collided_terrain')
        self.assertEqual(collision['payload']['fraction'],0)

    def test_mining_fatigue_changes_work_rate_and_full_bag_drops_recovery(self):
        bag={'speed_potion':21,'iron':1}
        p=self.player(extra=bag); p['effects']=[{'kind':'mining_fatigue','duration_ticks':100}]
        world=self.world({'players':{'red_1':p}}); self.add_wall(world)
        match=L2MatchBoundary(world,episode_limit_ticks=52); match.open_round('r0')
        ref=self.reference(match.observe('red_1')); state=match.state
        packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('break','break_block',{'reference':ref})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round(); match.advance()
        for _ in range(49): match.advance()
        self.assertEqual(match.state['players']['red_1']['life']['interaction']['progress'],392)
        match.advance(); state=match.state
        self.assertNotIn('5,0,0',state['terrain'])
        recovery=next(f['payload']['recovery'] for f in world.last_facts if f['kind']=='block_broken')
        self.assertEqual(recovery,{'received':0,'dropped':1,'destroyed':0})
        drop=next(e for e in state['entities'].values() if e['kind']=='ground_item' and e['item_key']=='wool')
        self.assertEqual((drop['quantity'],drop['pickup_ready_at']),(1,51))

    def test_breaking_own_bridge_rechecks_support_and_destroys_unsafe_recovery(self):
        world=self.world({'players':{'red_1':self.player(8.5,0.5,extra={'speed_potion':22})}})
        plan=ChangeSet.from_state(world.state)
        plan.terrain['9,-1,0']={'instance_id':plan.allocate(),'kind':'wool'}
        player=deepcopy(world.state['players']['red_1']); player['life']['spatial']['x']=9.5
        plan.players['red_1']=player; world.commit(plan)
        match=L2MatchBoundary(world,episode_limit_ticks=22); match.open_round('r0')
        ref=self.reference(match.observe('red_1'),x=9,z=0,layer='ground'); state=match.state
        packets=[{'protocol_version':1,'match_id':'building','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('break','break_block',{'reference':ref})] if pid=='red_1' else []}
                 for pid,p in state['players'].items()]
        match.receive_actions_batch(packets); match.seal_round()
        for _ in range(21): match.advance()
        self.assertEqual(match.state['players']['red_1']['life']['kind'],'respawning')
        fact=next(f for f in world.last_facts if f['kind']=='block_broken')
        self.assertEqual(fact['payload']['recovery'],{'received':0,'dropped':0,'destroyed':1})
        self.assertNotIn('9,-1,0',match.state['terrain'])


if __name__=='__main__': unittest.main()
