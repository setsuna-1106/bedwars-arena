"""Real L2 tick tests for the S2 shop and team-chest dependency chain."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_s2_economy_engine import L2S2EconomyEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from test_l2_life import LIMITS
from test_l2_s3_engine import req, send


class L2EconomyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self, players=None, containers=None):
        preset={'players':players or {},'containers':containers or {}}
        return L2S2EconomyEngine.create(self.defs,seed=13,limits=LIMITS,match_id='economy',preset=preset)

    @staticmethod
    def player(x=5,z=46,inventory=None,**kwargs):
        return {'x':x,'z':z,'inventory':inventory or {'wooden_sword':1,'shears':1},**kwargs}

    def apply(self,world,kind,payload,rid=None,pid='red_1'):
        tick=world.state['tick']; rid=rid or f'{kind}{tick}'
        send(world,f'r{tick}',{pid:[req(rid,kind,payload)]}); world.step()
        return world.state['execution']['request_records'][pid][rid]['result']['reason']

    def test_catalog_purchases_and_tool_armor_progression(self):
        bag={'wooden_sword':1,'shears':1,'iron':80,'gold':60,'emerald':12}
        world=self.world({'red_1':self.player(inventory=bag)})
        for product in ('wool','wood','end_stone','axe_1','axe_2','pickaxe_1','pickaxe_2',
                        'armor_1','armor_2','iron_sword','diamond_sword','bow','arrow','tnt',
                        'golden_apple','speed_potion','invisibility_potion'):
            with self.subTest(product=product):
                self.assertEqual(self.apply(world,'buy',{'product':product}),'OK')
        player=world.state['players']['red_1']; inventory=player['life']['inventory']
        self.assertEqual(player['progression'],{'armor_tier':2,'shears_unlocked':True,'axe_tier':2,'pickaxe_tier':2})
        self.assertEqual({key:inventory[key] for key in ('wool','wood','end_stone','arrow')},
                         {'wool':16,'wood':16,'end_stone':12,'arrow':8})
        self.assertNotIn('axe_1',inventory); self.assertNotIn('pickaxe_1',inventory)
        self.assertNotIn('wooden_sword',inventory); self.assertNotIn('iron_sword',inventory)
        self.assertEqual(inventory['diamond_sword'],1)
        self.assertEqual(self.apply(world,'buy',{'product':'axe_2'}),'TARGET_LEVEL_CHANGED')
        self.assertEqual(self.apply(world,'buy',{'product':'iron_sword'}),'ALREADY_OWNED')
        self.assertEqual(self.apply(world,'buy',{'product':'bow'}),'ALREADY_OWNED')

    def test_purchase_capacity_and_held_replacement_are_atomic(self):
        bag={'wooden_sword':1,'shears':1,'gold':8,'speed_potion':21}
        world=self.world({'red_1':self.player(inventory=bag)})
        before=deepcopy(world.state['players']['red_1'])
        self.assertEqual(self.apply(world,'buy',{'product':'wool'}),'INSUFFICIENT_RESOURCES')
        self.assertEqual(self.apply(world,'buy',{'product':'golden_apple'}),'INVENTORY_FULL')
        self.assertEqual(world.state['players']['red_1']['life']['inventory'],before['life']['inventory'])
        send(world,'attack',{'red_1':[req('attack','attack',{})]}); world.step()
        self.assertEqual(self.apply(world,'buy',{'product':'iron_sword'}),'OK')
        life=world.state['players']['red_1']['life']
        self.assertIsNone(life['held_item']); self.assertIsNone(life['interaction'])
        self.assertEqual(life['inventory']['gold'],1)
        self.assertEqual(world.state['execution']['action_outcomes']['red_1'][-1]['reason'],'HELD_ITEM_CHANGED')

    def test_same_tick_personal_tool_purchases_are_independent_and_not_charged_twice(self):
        bag={'wooden_sword':1,'shears':1,'iron':20}
        short={'wooden_sword':1,'shears':1,'iron':9}
        world=self.world({'red_1':self.player(inventory=bag),
                          'red_2':self.player(inventory=bag),
                          'red_3':self.player(inventory=short)})
        purchase={'product':'pickaxe_1'}
        send(world,'r0',{'red_1':[req('one','buy',purchase)],
                         'red_2':[req('two','buy',purchase)],
                         'red_3':[req('short','buy',purchase)]})
        world.step(); state=world.state
        records=state['execution']['request_records']
        self.assertEqual(records['red_1']['one']['result']['reason'],'OK')
        self.assertEqual(records['red_2']['two']['result']['reason'],'OK')
        self.assertEqual(records['red_3']['short']['result']['reason'],'INSUFFICIENT_RESOURCES')
        for pid in ('red_1','red_2'):
            player=state['players'][pid]
            self.assertEqual(player['progression']['pickaxe_tier'],1)
            self.assertEqual(player['life']['inventory']['pickaxe_1'],1)
            self.assertEqual(player['life']['inventory']['iron'],10)
        third=state['players']['red_3']
        self.assertIsNone(third['progression']['pickaxe_tier'])
        self.assertEqual(third['life']['inventory']['iron'],9)
        self.assertNotIn('pickaxe_1',third['life']['inventory'])
        purchases=[fact['payload'] for fact in world.last_facts if fact['kind']=='item_purchased']
        self.assertEqual([(item['player_id'],item['cost']) for item in purchases],
                         [('red_1',10),('red_2',10)])
        send(world,'r1',{'red_1':[req('again-one','buy',purchase),req('again-two','buy',purchase)],
                         'red_2':[req('already-owned','buy',purchase)]})
        world.step(); state=world.state; records=state['execution']['request_records']
        self.assertEqual(records['red_1']['again-one']['result']['reason'],'GROUP_LIMIT')
        self.assertEqual(records['red_1']['again-two']['result']['reason'],'GROUP_LIMIT')
        self.assertEqual(records['red_2']['already-owned']['result']['reason'],'TARGET_LEVEL_CHANGED')
        for pid in ('red_1','red_2'):
            self.assertEqual(state['players'][pid]['life']['inventory']['iron'],10)
            self.assertEqual(state['players'][pid]['life']['inventory']['pickaxe_1'],1)
        self.assertNotIn('item_purchased',[fact['kind'] for fact in world.last_facts])
        restored=L2S2EconomyEngine.restore(world.snapshot(),self.defs)
        world.step(); restored.step()
        self.assertEqual(world.state,restored.state)

    def test_new_purchase_cannot_be_selected_earlier_in_same_tick(self):
        bag={'wooden_sword':1,'shears':1,'iron':4}; world=self.world({'red_1':self.player(inventory=bag)})
        send(world,'r0',{'red_1':[req('select','select_item',{'item':'wool'}),req('buy','buy',{'product':'wool'})]})
        world.step(); state=world.state
        self.assertEqual(state['execution']['request_records']['red_1']['select']['result']['reason'],'ITEM_NOT_HELD')
        self.assertEqual(state['execution']['request_records']['red_1']['buy']['result']['reason'],'OK')
        self.assertEqual(state['players']['red_1']['life']['held_item'],'wooden_sword')
        self.assertEqual(self.apply(world,'select_item',{'item':'wool'}),'OK')
        self.assertEqual(world.state['players']['red_1']['life']['held_item'],'wool')

    def test_team_chest_fixed_order_partial_and_no_early_purchase(self):
        bag={'wooden_sword':1,'shears':1,'speed_potion':21,'iron':63}
        players={pid:self.player(-5,46,bag) for pid in ('red_1','red_2','red_3')}
        world=self.world(players,{'red':{'iron':5}})
        transfer={'team_id':'red','direction':'withdraw','item':'iron','quantity':5}
        send(world,'r0',{'red_1':[req('one','chest_transfer',transfer),req('buy','buy',{'product':'wool'})],
                         'red_2':[req('two','chest_transfer',transfer)],
                         'red_3':[req('three','chest_transfer',transfer)]})
        world.step(); state=world.state
        self.assertEqual(state['execution']['request_records']['red_1']['buy']['result']['reason'],'OUT_OF_RANGE')
        self.assertEqual(state['players']['red_1']['life']['inventory']['iron'],64)
        self.assertEqual(state['players']['red_2']['life']['inventory']['iron'],64)
        self.assertEqual(state['players']['red_3']['life']['inventory']['iron'],64)
        self.assertEqual(state['containers']['red']['inventory']['iron'],2)
        self.assertEqual([f['payload']['quantity'] for f in world.last_facts if f['kind']=='chest_transfer'],[1,1,1])
        self.assertIsNone(state['players']['red_1']['life']['interaction'])
        restored=L2S2EconomyEngine.restore(world.snapshot(),self.defs)
        self.assertEqual(restored.state,state)

    def test_chest_permission_follows_elimination_and_is_checked_twice(self):
        world=self.world({'blue_1':self.player(-5,46)}, {'red':{'gold':4}})
        transfer={'team_id':'red','direction':'withdraw','item':'gold','quantity':4}
        self.assertEqual(self.apply(world,'chest_transfer',transfer,pid='blue_1'),'INVALID_TARGET')
        self.assertEqual(world.state['containers']['red']['inventory'],{'gold':4})
        plan=ChangeSet.from_state(world.state)
        for pid in ('red_1','red_2','red_3'):
            player=deepcopy(world.state['players'][pid])
            player['life']={'kind':'eliminated','eliminated_at':world.state['tick'],'reason':'final_death'}
            plan.players[pid]=player
        world.commit(plan)
        self.assertEqual(self.apply(world,'chest_transfer',transfer,pid='blue_1'),'OK')
        self.assertEqual(world.state['players']['blue_1']['life']['inventory']['gold'],4)
        self.assertEqual(world.state['containers']['red']['inventory'],{})

    def test_chest_rechecks_range_after_movement_and_preserves_source(self):
        world=self.world({'red_1':self.player(-3.1,46)}, {'red':{'iron':8}})
        transfer={'team_id':'red','direction':'withdraw','item':'iron','quantity':8}
        send(world,'r0',{'red_1':[req('walk','move',{'x':1,'z':0}),
                                req('chest','chest_transfer',transfer)]})
        world.step(); state=world.state
        self.assertEqual(state['execution']['request_records']['red_1']['chest']['result']['reason'],'OK')
        self.assertEqual(state['execution']['action_outcomes']['red_1'][-1]['reason'],'TARGET_INVALIDATED')
        self.assertEqual(state['containers']['red']['inventory'],{'iron':8})
        self.assertNotIn('iron',state['players']['red_1']['life']['inventory'])

    def test_chest_observation_stops_outside_range_and_updates_on_return(self):
        bag={'wooden_sword':1,'shears':1,'iron':3}
        world=self.world({'red_1':self.player(-3.1,46),
                          'red_2':self.player(-5,46,bag)}, {'red':{'iron':7}})
        match=L2MatchBoundary(world,episode_limit_ticks=4)

        def advance(boundary,round_id,requests):
            state=boundary.state
            packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                      'decision_round_id':round_id,'observed_tick':state['tick'],
                      'life_index':player['life_index'],'requests':requests.get(pid,[])}
                     for pid,player in state['players'].items() if player['life']['kind']=='alive']
            boundary.receive_actions_batch(packets); boundary.seal_round(); boundary.advance()

        match.open_round('r0'); initial=match.observe('red_1')
        self.assertEqual(initial['accessible_chests'],[{'team_id':'red','inventory':{'iron':7}}])
        self.assertTrue(initial['action_mask']['actions']['chest_transfer'])
        deposit={'team_id':'red','direction':'deposit','item':'iron','quantity':3}
        advance(match,'r0',{'red_1':[req('away','move',{'x':1,'z':0})],
                            'red_2':[req('deposit','chest_transfer',deposit)]})
        self.assertEqual(match.state['containers']['red']['inventory'],{'iron':10})
        snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.defs,world_type=L2S2EconomyEngine)
        match.open_round('r1'); restored.open_round('r1')
        away=match.observe('red_1'); nearby=match.observe('red_2')
        self.assertEqual(away,restored.observe('red_1'))
        self.assertEqual(nearby,restored.observe('red_2'))
        self.assertEqual(away['accessible_chests'],[])
        self.assertFalse(away['action_mask']['actions']['chest_transfer'])
        self.assertEqual(nearby['accessible_chests'],[{'team_id':'red','inventory':{'iron':10}}])
        self.assertEqual(initial['accessible_chests'],[{'team_id':'red','inventory':{'iron':7}}])
        returning={'red_1':[req('back','move',{'x':-1,'z':0})]}
        advance(match,'r1',returning); advance(restored,'r1',returning)
        self.assertEqual(match.snapshot(),restored.snapshot())
        match.open_round('r2'); restored.open_round('r2')
        returned=match.observe('red_1')
        self.assertEqual(returned,restored.observe('red_1'))
        self.assertEqual(returned['accessible_chests'],[{'team_id':'red','inventory':{'iron':10}}])
        self.assertTrue(returned['action_mask']['actions']['chest_transfer'])
        self.assertEqual(away['accessible_chests'],[])

    def test_drop_resource_delay_and_held_item_change(self):
        bag={'wooden_sword':1,'shears':1,'diamond':70}
        world=self.world({'red_1':self.player(0,49,bag,held_item='diamond')})
        self.assertEqual(self.apply(world,'drop_resource',{'resource':'diamond','quantity':70}),'OK')
        state=world.state; entities=[e for e in state['entities'].values() if e['kind']=='ground_item']
        self.assertEqual(sorted(e['quantity'] for e in entities),[6,64])
        self.assertTrue(all(e['pickup_ready_at']==21 and e['source']['kind']=='player_drop' for e in entities))
        self.assertIsNone(state['players']['red_1']['life']['held_item'])
        for _ in range(19): world.step()
        self.assertNotIn('diamond',world.state['players']['red_1']['life']['inventory'])
        world.step()
        self.assertEqual(world.state['players']['red_1']['life']['inventory']['diamond'],70)

    def test_drop_does_not_interrupt_hand_independent_chest_transfer(self):
        bag={'wooden_sword':1,'shears':1,'gold':5}
        world=self.world({'red_1':self.player(-5,46,bag,held_item='gold')}, {'red':{'iron':6}})
        transfer={'team_id':'red','direction':'withdraw','item':'iron','quantity':6}
        send(world,'r0',{'red_1':[req('drop','drop_resource',{'resource':'gold','quantity':5}),
                                req('chest','chest_transfer',transfer)]})
        world.step(); state=world.state
        self.assertIsNone(state['players']['red_1']['life']['held_item'])
        self.assertEqual(state['players']['red_1']['life']['inventory']['iron'],6)
        self.assertEqual(state['containers']['red']['inventory'],{})
        self.assertEqual(state['execution']['action_outcomes']['red_1'][-1]['reason'],'COMPLETED')

    def test_action_mask_is_derived_from_own_observation(self):
        world=self.world({'red_1':self.player(-5,46,{'wooden_sword':1,'shears':1,'iron':2})})
        match=L2MatchBoundary(world,episode_limit_ticks=2); match.open_round('r0')
        mask=match.observe('red_1')['action_mask']['actions']
        self.assertTrue(mask['chest_transfer']); self.assertTrue(mask['drop_resource'])
        self.assertFalse(mask['buy']); self.assertFalse(mask['break_block'])


if __name__=='__main__': unittest.main()
