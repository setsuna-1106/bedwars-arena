"""S5 paired-world visibility, masks, feedback and snapshot isolation."""
from copy import deepcopy
import json
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_s5_engine import L2S5Engine
from bedwars_arena.core.l2_s4_engine import L2S4Engine
from bedwars_arena.core.l2_state import L2Boundary
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_feedback import public_reason
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary, L2ObservationFrame
from bedwars_arena.interfaces.l2_public_refs import PublicReferenceState
from test_l2_life import LIMITS


class L2S5VisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,preset=None):
        return L2S5Engine.create(self.defs,seed=81,limits=LIMITS,match_id='s5-visibility',preset=preset)

    def match(self,world): return L2MatchBoundary(world,episode_limit_ticks=100)

    def seal(self,match,round_id,requests=None):
        requests=requests or {}; state=match.state
        packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                  'decision_round_id':round_id,'observed_tick':state['tick'],'life_index':player['life_index'],
                  'requests':requests.get(pid,[])} for pid,player in state['players'].items()
                 if player['life']['kind']=='alive']
        match.receive_actions_batch(packets); match.seal_round()

    def test_hidden_enemy_and_entity_do_not_change_observation_refs_or_mask(self):
        visible={'kind':'arrow','player_id':'blue_1','x':0,'z':46,'direction_x':1,'direction_z':0}
        first={'players':{'blue_1':{'x':0,'z':-46}},'entities':[visible]}
        second={'players':{'blue_1':{'x':1,'z':-46,
                 'inventory':{'wooden_sword':1,'shears':1,'diamond':64}}},
                'entities':[{'kind':'tnt','player_id':'green_1','x':3,'z':-44},visible]}
        a=self.match(self.world(first)); b=self.match(self.world(second))
        a.open_round('r0'); b.open_round('r0')
        obs_a=a.observe('red_1'); obs_b=b.observe('red_1')
        self.assertEqual(obs_a,obs_b)
        self.assertEqual(obs_a['action_mask'],obs_b['action_mask'])
        self.assertTrue(obs_a['action_mask']['actions']['attack'])
        self.assertEqual(len(obs_a['visible_objects']),1)
        self.assertNotIn('blue_1',json.dumps(obs_a['visible_objects']))
        self.assertNotIn('source',obs_a['visible_objects'][0])

    def test_hidden_enemy_trap_queue_cannot_change_opponent_mask_or_observation(self):
        plain=self.world(); hidden=self.world(); plan=ChangeSet.from_state(hidden.state)
        team=deepcopy(hidden.state['teams']['blue'])
        team['trap_queue'].append({'trap_id':plan.allocate(),'trap_type':'reveal',
                                   'purchased_by':'blue_1','purchased_at':0})
        plan.teams['blue']=team; hidden.commit(plan)
        a=self.match(plain); b=self.match(hidden); a.open_round('r0'); b.open_round('r0')
        self.assertEqual(a.observe('red_1'),b.observe('red_1'))
        self.assertEqual(a.observe('red_1')['action_mask'],b.observe('red_1')['action_mask'])
        self.assertEqual(b.observe('blue_1')['own_team']['traps'],['reveal'])

    def test_hidden_chest_contents_do_not_change_opponent_observation(self):
        plain=self.match(self.world())
        hidden=self.match(self.world({'containers':{'blue':{'iron':27,'gold':9}}}))
        plain.open_round('r0'); hidden.open_round('r0')
        self.assertEqual(plain.observe('red_1'),hidden.observe('red_1'))

    def test_reveal_alarm_is_anonymous_and_round_snapshot_reproduces_feedback(self):
        shopper={'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'diamond':2}}
        intruder={'x':-8,'z':37,'protection_ticks':0,
                  'effects':[{'kind':'invisibility','duration_ticks':100}]}
        world=self.world({'players':{'red_1':shopper,'blue_1':intruder}}); match=self.match(world)
        match.open_round('r0'); first=match.observe('red_1')
        self.assertTrue(first['action_mask']['actions']['buy_trap'])
        self.assertNotIn('blue_1',[enemy['player_id'] for enemy in first['visible_enemies']])
        request={'request_id':'trap','kind':'buy_trap','payload':{'trap_type':'reveal','max_cost':1}}
        self.seal(match,'r0',{'red_1':[request]}); self.assertEqual(match.advance()['tick'],1)
        self.assertFalse(any(e['effect_type']=='invisibility' for e in world.state['players']['blue_1']['life']['effects']))
        match.open_round('r1'); red=match.observe('red_1'); blue=match.observe('blue_1')
        alarms=red['feedback']['trap_alarms']
        self.assertEqual(alarms,[{'team_id':'red','trap_type':'reveal','tick':1}])
        self.assertEqual(blue['feedback']['trap_alarms'],[])
        self.assertNotIn('blue_1',json.dumps(alarms))
        self.assertNotIn('blue_1',[enemy['player_id'] for enemy in red['visible_enemies']])
        self.seal(match,'r1'); snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.defs,world_type=L2S5Engine)
        for pid in world.state['players']:
            self.assertEqual(match.observe(pid),restored.observe(pid))
        self.assertEqual(restored.observe('red_1')['feedback']['trap_alarms'],alarms)

    def test_live_reference_recheck_hides_lost_and_unknown_targets(self):
        world=self.world({'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':46}]})
        match=self.match(world); match.open_round('r0')
        ref=match.observe('red_1')['visible_objects'][0]['reference']
        self.assertIsNotNone(match.resolve_target('red_1',ref))
        plan=ChangeSet.from_state(world.state)
        for pid in ('red_1','red_2','red_3'):
            player=deepcopy(world.state['players'][pid]); player['life']['spatial'].update(x=0,z=-49)
            plan.players[pid]=player
        world.commit(plan)
        self.assertIsNone(match.resolve_target('red_1',ref))
        self.assertIsNone(match.resolve_target('red_1','red-rffffffffffffffff'))
        self.assertIsNone(match.resolve_target('blue_1',ref))
        self.assertEqual({public_reason(x) for x in ('TARGET_GONE','TARGET_CHANGED','TARGET_HIDDEN',
                         'UNKNOWN_REFERENCE','STALE_REFERENCE','OCCLUDED','TARGET_INVALIDATED')},{'INVALID_TARGET'})

    def test_reveal_does_not_see_through_wall(self):
        shopper={'x':5,'z':46,'inventory':{'wooden_sword':1,'shears':1,'diamond':2}}
        intruder={'x':4,'z':46.5,'effects':[{'kind':'invisibility','duration_ticks':100}]}
        world=self.world({'players':{'red_1':shopper,'blue_1':intruder}})
        # Buy before adding the wall; place the intruder outside the original base
        # until both the trap and the intended sight line are ready.
        plan=ChangeSet.from_state(world.state); player=deepcopy(world.state['players']['blue_1'])
        player['life']['spatial'].update(x=49,z=0); plan.players['blue_1']=player; world.commit(plan)
        match=self.match(world); match.open_round('r0')
        request={'request_id':'trap','kind':'buy_trap','payload':{'trap_type':'reveal','max_cost':1}}
        self.seal(match,'r0',{'red_1':[request]}); match.advance()
        plan=ChangeSet.from_state(world.state)
        plan.terrain['2,0,46']={'instance_id':plan.allocate(),'kind':'wool'}
        for pid in ('red_1','red_2','red_3'):
            player=deepcopy(world.state['players'][pid]); player['life']['spatial'].update(x=0,z=46.5)
            plan.players[pid]=player
        player=deepcopy(world.state['players']['blue_1']); player['life']['spatial'].update(x=4,z=46.5)
        plan.players['blue_1']=player; world.commit(plan)
        match.open_round('r1'); self.seal(match,'r1'); match.advance(); match.open_round('r2')
        red=match.observe('red_1')
        self.assertEqual(red['feedback']['trap_alarms'],[{'team_id':'red','trap_type':'reveal','tick':2}])
        self.assertNotIn('blue_1',[enemy['player_id'] for enemy in red['visible_enemies']])
        self.assertFalse(any(e['effect_type']=='invisibility' for e in world.state['players']['blue_1']['life']['effects']))
        self.assertEqual(next(c for c in red['visible_cells'] if (c['x'],c['z'])==(2,46))['wall']['material'],'wool')

    def test_destroyed_bed_updates_occlusion(self):
        players={f'red_{i}':{'x':0.5,'z':42} for i in (1,2,3)}
        players['blue_1']={'x':0.5,'z':39}
        world=self.world({'players':players}); match=self.match(world); match.open_round('r0')
        before=match.observe('red_1')
        self.assertEqual(next(c for c in before['visible_cells'] if (c['x'],c['z'])==(0,40))['bed'],'red')
        self.assertNotIn('blue_1',[p['player_id'] for p in before['visible_enemies']])
        self.seal(match,'r0'); match.advance()
        plan=ChangeSet.from_state(world.state); team=deepcopy(world.state['teams']['red'])
        team['bed_state']={'status':'destroyed','destroyed_at':world.state['tick']}
        plan.teams['red']=team; world.commit(plan); match.open_round('r1')
        after=match.observe('red_1')
        self.assertIsNone(next(c for c in after['visible_cells'] if (c['x'],c['z'])==(0,40))['bed'])
        self.assertIn('blue_1',[p['player_id'] for p in after['visible_enemies']])

    def test_all_players_and_visible_arrow_tnt_restore_same_observations(self):
        preset={'entities':[{'kind':'arrow','player_id':'blue_1','x':0,'z':46,
                             'direction_x':1,'direction_z':0},
                            {'kind':'tnt','player_id':'green_1','x':3,'z':46}]}
        world=self.world(preset); match=self.match(world); match.open_round('r0')
        objects=match.observe('red_1')['visible_objects']
        self.assertEqual({o['kind'] for o in objects},{'arrow','tnt'})
        self.assertTrue(all('source' not in obj for obj in objects))
        self.seal(match,'r0'); match.advance(); match.open_round('r1'); self.seal(match,'r1')
        snapshot=match.snapshot()
        for wrong_type in (L2Boundary,L2S4Engine):
            with self.assertRaisesRegex(ValueError,'engine mismatch'):
                L2MatchBoundary.restore(snapshot,self.defs,world_type=wrong_type)
            with self.assertRaisesRegex(ValueError,'engine mismatch'):
                wrong_type.restore(snapshot['world'],self.defs)
        restored=L2MatchBoundary.restore(snapshot,self.defs,world_type=L2S5Engine)
        for pid in world.state['players']:
            self.assertEqual(match.observe(pid),restored.observe(pid))

    def test_mask_does_not_infer_hidden_targets_and_only_uses_enabled_actions(self):
        world=self.world(); match=self.match(world); match.open_round('r0')
        obs=match.observe('red_1'); mask=obs['action_mask']
        self.assertEqual(mask['semantics'],'known_information_only')
        self.assertTrue(mask['actions']['attack'])
        self.assertFalse(mask['actions']['shoot'])
        self.assertFalse(mask['actions']['buy'])
        self.assertFalse(mask['actions']['place_block'])
        frame=L2ObservationFrame(self.defs,world.state,PublicReferenceState(self.defs,world.state),'r2')
        self.assertFalse(frame.observe('red_1')['action_mask']['actions']['attack'])


if __name__=='__main__': unittest.main()
