"""L2 visibility, information isolation and opaque-reference recovery."""

from copy import deepcopy
import json
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import L2Boundary
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary, L2ObservationFrame
from bedwars_arena.interfaces.l2_feedback import public_reason
from bedwars_arena.interfaces.l2_public_refs import PublicReferenceState


LIMITS = {'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':512,
          'pending_intents':512,'ground_entities':128,'other_entities':128,
          'seen_messages_and_requests':50000,'work_items_per_tick':2048,
          'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
          'pending_feedback_per_player':1024}


class VisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def world(self,preset=None,limits=None):
        return L2Boundary.create(self.definitions,seed=101,match_id='visibility',
                                 limits=LIMITS if limits is None else limits,preset=preset)

    def frame(self,world,refs=None):
        return L2ObservationFrame(self.definitions,world.state,
            refs or PublicReferenceState(self.definitions,world.state),'r0')

    def wall_world(self):
        players={f'red_{index}':{'x':0,'z':46.5} for index in (1,2,3)}
        players['blue_1']={'x':4,'z':46.5}
        world=self.world({'players':players})
        plan=ChangeSet.from_state(world.state); block_id=plan.allocate()
        plan.terrain['2,0,46']={'instance_id':block_id,'kind':'wool'}
        world.commit(plan)
        return world,block_id

    def test_wall_is_visible_but_enemy_behind_it_is_hidden(self):
        world,block_id=self.wall_world();frame=self.frame(world)
        red=frame.observe('red_1');blue=frame.observe('blue_1')
        cell=next(cell for cell in red['visible_cells'] if (cell['x'],cell['z'])==(2,46))
        self.assertEqual(cell['wall']['material'],'wool')
        self.assertNotIn('blue_1',[enemy['player_id'] for enemy in red['visible_enemies']])
        self.assertNotIn('red_1',[enemy['player_id'] for enemy in blue['visible_enemies']])
        self.assertNotIn(block_id,json.dumps(red))
        red_reference=cell['wall']['reference']
        blue_reference=next(cell for cell in blue['visible_cells'] if (cell['x'],cell['z'])==(2,46))['wall']['reference']
        self.assertNotEqual(red_reference,blue_reference)
        self.assertEqual(frame.resolve_target('red',red_reference),block_id)
        self.assertIsNone(frame.resolve_target('blue',red_reference))
        self.assertIsNone(frame.resolve_target('red','red-rffffffffffffffff'))

    def test_invisibility_and_public_enemy_fields(self):
        base={'players':{'blue_1':{'x':0,'z':46}}}
        visible=self.frame(self.world(base)).observe('red_1')
        enemy=next(player for player in visible['visible_enemies'] if player['player_id']=='blue_1')
        self.assertNotIn('inventory',enemy)
        self.assertNotIn('cooldowns',enemy)
        self.assertNotIn('life_index',enemy)
        hidden=deepcopy(base)
        hidden['players']['blue_1']['effects']=[{'kind':'invisibility','duration_ticks':100}]
        hidden_view=self.frame(self.world(hidden)).observe('red_1')
        self.assertNotIn('blue_1',[player['player_id'] for player in hidden_view['visible_enemies']])

    def test_radius_boundary_and_shared_team_visibility(self):
        players={f'red_{index}':{'x':-6,'z':45} for index in (1,2,3)}
        players['blue_1']={'x':6,'z':45}
        at_boundary=self.frame(self.world({'players':players})).observe('red_1')
        self.assertIn('blue_1',[player['player_id'] for player in at_boundary['visible_enemies']])
        players['blue_1']['x']=6.01
        outside=self.frame(self.world({'players':players})).observe('red_1')
        self.assertNotIn('blue_1',[player['player_id'] for player in outside['visible_enemies']])
        players['red_2']={'x':6,'z':46}
        shared=self.frame(self.world({'players':players})).observe('red_1')
        self.assertIn('blue_1',[player['player_id'] for player in shared['visible_enemies']])

    def test_respawning_teammate_stops_contributing_shared_vision(self):
        players={'red_1':{'x':-6,'z':45},'red_2':{'x':6,'z':46},
                 'red_3':{'x':-6,'z':45},'blue_1':{'x':6.01,'z':45}}
        world=self.world({'players':players})
        before=self.frame(world).observe('red_1')
        self.assertIn('blue_1',[player['player_id'] for player in before['visible_enemies']])
        plan=ChangeSet.from_state(world.state); player=deepcopy(world.state['players']['red_2'])
        player['life']={'kind':'respawning','died_at':0,'respawn_at':60}
        plan.players['red_2']=player
        plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='respawn',created_at=0,
            execute_at=60,phase=10,source_order=1,
            payload={'player_id':'red_2','life_index':1,'respawn_at':60}))
        world.commit(plan); after=self.frame(world).observe('red_1')
        self.assertNotIn('blue_1',[player['player_id'] for player in after['visible_enemies']])
        self.assertEqual(next(team for team in after['teams'] if team['team_id']=='red')['remaining_players'],3)

    def test_public_target_failures_do_not_reveal_hidden_state(self):
        self.assertEqual({public_reason(reason) for reason in
                          ('TARGET_GONE','TARGET_CHANGED','TARGET_HIDDEN','UNKNOWN_REFERENCE',
                           'STALE_REFERENCE','OCCLUDED','INVALID_TARGET')}, {'INVALID_TARGET'})
        self.assertEqual(public_reason('secret-internal-reason'),'FAILED')

    def test_hidden_objects_do_not_change_team_observation_or_refs(self):
        plain=self.world()
        hidden=self.world({'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':0}]})
        first=self.frame(plain);second=self.frame(hidden)
        self.assertEqual(first.observe('red_1'),second.observe('red_1'))
        self.assertEqual(first.references.data['teams']['red'],second.references.data['teams']['red'])

    def test_observations_are_detached_from_world_and_each_other(self):
        world=self.world();frame=self.frame(world)
        first=frame.observe('red_1');other=frame.observe('red_2')
        first['teammates'][0]['inventory'].clear()
        first['static_map']['teams'].clear()
        first['visible_cells'].clear()
        self.assertTrue(other['static_map']['teams'])
        self.assertTrue(frame.observe('red_1')['visible_cells'])
        self.assertTrue(world.state['players']['red_1']['life']['inventory'])

    def test_visible_arrow_references_do_not_depend_on_internal_creation_order(self):
        arrows=[{'kind':'arrow','player_id':'red_1','x':0,'z':46,'direction_x':1,'direction_z':0},
                {'kind':'arrow','player_id':'red_2','x':0,'z':46,'direction_x':-1,'direction_z':0}]
        first=self.frame(self.world({'entities':arrows})).observe('red_1')
        second=self.frame(self.world({'entities':list(reversed(arrows))})).observe('red_1')
        self.assertEqual(first,second)
        self.assertEqual(len(first['visible_objects']),2)

    def test_chest_inventory_is_individual_and_permission_checked(self):
        world=self.world({'players':{'red_3':{'x':-5,'z':47},'blue_1':{'x':-5,'z':47}},
                          'containers':{'red':{'iron':7,'wood':2}}})
        frame=self.frame(world)
        self.assertEqual(frame.observe('red_1')['accessible_chests'],[])
        self.assertEqual(frame.observe('red_3')['accessible_chests'],
                         [{'team_id':'red','inventory':{'iron':7,'wood':2}}])
        self.assertEqual(frame.observe('blue_1')['accessible_chests'],[])

    def test_same_instance_reappears_and_replacement_gets_new_reference(self):
        world,block_id=self.wall_world(); first=self.frame(world)
        ref=next(cell for cell in first.observe('red_1')['visible_cells']
                 if (cell['x'],cell['z'])==(2,46))['wall']['reference']
        plan=ChangeSet.from_state(world.state)
        for pid in ('red_1','red_2','red_3'):
            player=world.state['players'][pid]
            player['life']['spatial'].update(x=0,z=-49)
            plan.players[pid]=player
        world.commit(plan);hidden=self.frame(world,first.references)
        self.assertIsNone(hidden.resolve_target('red',ref))
        plan=ChangeSet.from_state(world.state)
        for pid in ('red_1','red_2','red_3'):
            player=world.state['players'][pid]
            player['life']['spatial'].update(x=0,z=46.5)
            plan.players[pid]=player
        world.commit(plan);again=self.frame(world,hidden.references)
        self.assertEqual(again.resolve_target('red',ref),block_id)
        plan=ChangeSet.from_state(world.state);new_id=plan.allocate()
        plan.terrain['2,0,46']={'instance_id':new_id,'kind':'wool'}
        world.commit(plan);replacement=self.frame(world,again.references)
        new_ref=next(cell for cell in replacement.observe('red_1')['visible_cells']
                     if (cell['x'],cell['z'])==(2,46))['wall']['reference']
        self.assertNotEqual(new_ref,ref)
        self.assertIsNone(replacement.resolve_target('red',ref))
        self.assertEqual(replacement.resolve_target('red',new_ref),new_id)

    def test_waiting_team_has_no_view_and_reference_limit_is_atomic(self):
        world=self.world();plan=ChangeSet.from_state(world.state)
        for order,pid in enumerate(('red_1','red_2','red_3')):
            player=world.state['players'][pid]
            player['life']={'kind':'respawning','died_at':0,'respawn_at':60}
            plan.players[pid]=player
            plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='respawn',created_at=0,
                execute_at=60,phase=10,source_order=order,
                payload={'player_id':pid,'life_index':1,'respawn_at':60}))
        world.commit(plan);view=self.frame(world).observe('red_1')
        self.assertEqual(view['visible_cells'],[])
        self.assertEqual(view['visible_objects'],[])
        limits={**LIMITS,'public_references_per_team':1}
        world=self.world({'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':46},
                                           {'item_key':'gold','quantity':1,'x':1,'z':46}]},limits)
        match=L2MatchBoundary(world,episode_limit_ticks=10);before=match.state
        with self.assertRaisesRegex(ValueError,'reference capacity'):
            match.open_round('r0')
        self.assertEqual(match.state,before)

    def test_reference_assignment_independent_of_observation_order_and_restore(self):
        world,block_id=self.wall_world(); match=L2MatchBoundary(world,episode_limit_ticks=10)
        match.open_round('r0')
        blue=match.observe('blue_1');red=match.observe('red_1')
        other,other_id=self.wall_world();reverse=L2MatchBoundary(other,episode_limit_ticks=10)
        reverse.open_round('r0')
        self.assertEqual(red,reverse.observe('red_1'))
        self.assertEqual(blue,reverse.observe('blue_1'))
        self.assertEqual(block_id,other_id)
        for pid in match.state['players']:
            match.receive_actions({'protocol_version':1,'match_id':'visibility','player_id':pid,
                                   'decision_round_id':'r0','observed_tick':0,'life_index':1,'requests':[]})
        match.seal_round();snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.definitions)
        self.assertEqual(restored.observe('red_1'),red)
        self.assertEqual(restored.observe('blue_1'),blue)
        invalid=deepcopy(snapshot)
        invalid['public_references']['teams']['red']={'next':1,'instances':{}}
        with self.assertRaisesRegex(ValueError,'missing visible'):
            L2MatchBoundary.restore(invalid,self.definitions)
        invalid=deepcopy(snapshot)
        original=next(block['instance_id'] for block in invalid['world']['state']['terrain'].values()
                      if block['kind']=='original')
        row=invalid['public_references']['teams']['red']
        row['instances'][original]=f"red-r{row['next']:016x}"; row['next']+=1
        with self.assertRaisesRegex(ValueError,'non-visible'):
            L2MatchBoundary.restore(invalid,self.definitions)


if __name__ == '__main__': unittest.main()
