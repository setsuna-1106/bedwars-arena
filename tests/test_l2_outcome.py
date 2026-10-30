"""L2 natural results and schedule boundaries in the shared phase engine."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.messages import ScheduledTask
from bedwars_arena.core.transactions import ChangeSet, apply_plan
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from test_l2_life import LIMITS, enter_phase
from test_l2_s3_engine import req, send


class L2OutcomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.defs=load_l2_definitions()

    def world(self,preset=None):
        return L2MatchEngine.create(self.defs,seed=29,limits=LIMITS,match_id='outcome',preset=preset)

    @staticmethod
    def eliminate(world,player_ids):
        plan=ChangeSet.from_state(world.state)
        for pid in player_ids:
            player=deepcopy(world.state['players'][pid])
            player['life']={'kind':'eliminated','eliminated_at':world.state['tick'],'reason':'final_death'}
            plan.players[pid]=player
        world.commit(plan)

    def test_four_to_one_and_waiting_players_are_contenders(self):
        world=self.world({'beds':{'red':False,'blue':False,'green':False,'yellow':False}})
        for tick,team in enumerate(('yellow','green','blue'),1):
            self.eliminate(world,[f'{team}_{i}' for i in range(1,4)])
            world.step(); result=world.state['result']
            if tick<3: self.assertIsNone(result)
        self.assertEqual(result,{'kind':'win','winner_team_id':'red','reason':'elimination',
                                 'tick':3,'leaders':['red'],'scores':{}})
        with self.assertRaisesRegex(ValueError,'Finished'): world.step()
        self.assertEqual(L2MatchEngine.restore(world.snapshot(),self.defs).state,world.state)

        preset={'beds':{'red':False,'green':False,'yellow':False},'players':{
            'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0},
            'blue_1':{'x':1,'z':0,'health':1,'protection_ticks':0}}}
        world=self.world(preset)
        self.eliminate(world,[f'{team}_{i}' for team in ('green','yellow') for i in range(1,4)]+
                       ['red_2','red_3','blue_2','blue_3'])
        send(world,'r0',{'red_1':[req('attack','attack',{})]}); world.step()
        self.assertEqual(world.state['players']['blue_1']['life']['kind'],'respawning')
        self.assertIsNone(world.state['result'])

    def test_simultaneous_final_deaths_and_limit_publish_final_observation(self):
        preset={'beds':{'red':False,'blue':False,'green':False,'yellow':False},'players':{
            'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'health':1,'protection_ticks':0},
            'blue_1':{'x':1,'z':0,'facing_x':-1,'facing_z':0,'health':1,'protection_ticks':0}}}
        world=self.world(preset)
        self.eliminate(world,[f'{team}_{i}' for team in ('green','yellow') for i in range(1,4)]+
                       ['red_2','red_3','blue_2','blue_3'])
        match=L2MatchBoundary(world,episode_limit_ticks=1); match.open_round('r0'); state=match.state
        packets=[{'protocol_version':1,'match_id':'outcome','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':p['life_index'],
                  'requests':[req('attack','attack',{})] if pid in ('red_1','blue_1') else []}
                 for pid,p in state['players'].items() if p['life']['kind']=='alive']
        match.receive_actions_batch(packets); match.seal_round()
        self.assertEqual(match.advance(),{'tick':1,'terminated':True,'truncated':True})
        self.assertEqual(match.state['result']['reason'],'mutual_elimination')
        self.assertEqual(match.state['result']['kind'],'draw')
        observation=match.observe('red_1')
        self.assertEqual(observation['world_result'],match.state['result'])
        self.assertFalse(observation['action_required'])
        self.assertFalse(observation['action_mask']['hold'])
        self.assertFalse(any(observation['action_mask']['actions'].values()))
        with self.assertRaisesRegex(ValueError,'Finished'): match.open_round('r1')
        restored=L2MatchBoundary.restore(match.snapshot(),self.defs,world_type=L2MatchEngine)
        self.assertEqual(restored.observe('red_1'),observation)
        with self.assertRaisesRegex(ValueError,'finished'): restored.advance()

    def test_truncation_keeps_world_result_empty_and_disables_actions(self):
        match=L2MatchBoundary(self.world(),episode_limit_ticks=1)
        self.assertEqual(match.advance(),{'tick':1,'terminated':False,'truncated':True})
        obs=match.observe('red_1')
        self.assertIsNone(obs['world_result']); self.assertFalse(obs['action_required'])
        self.assertFalse(obs['action_mask']['hold'])
        self.assertFalse(any(obs['action_mask']['actions'].values()))
        restored=L2MatchBoundary.restore(match.snapshot(),self.defs,world_type=L2MatchEngine)
        self.assertEqual(restored.observe('red_1'),obs)
        with self.assertRaisesRegex(ValueError,'Finished'): restored.open_round('next')

    def boundary_before(self,tick,preset=None):
        """Synthetic checkpoint with unrelated timers deferred; not a long match."""
        state=enter_phase(self.world(preset).state,tick,0)
        if tick>self.defs.profile.data['schedule']['global_bed_destruction_tick']:
            state['execution']['pending_tasks']=[t for t in state['execution']['pending_tasks']
                                                 if t['kind']!='global_bed_destruction']
            for team in state['teams'].values():
                team['bed_state']={'status':'destroyed','destroyed_at':12000}
        state['tick']=tick-1; state['execution']['cursor']={'tick':tick-1,'phase':90}
        return state

    def test_player_bed_break_precedes_global_beds_and_final_death(self):
        players={
            'red_1':{'x':38.5,'z':-0.5,'facing_x':1,'facing_z':0,'protection_ticks':0},
            'red_2':{'x':38.5,'z':1.5,'facing_x':1,'facing_z':0,'protection_ticks':0},
            'blue_1':{'x':39.5,'z':1.5,'health':1,'protection_ticks':0}}
        state=self.boundary_before(12000,{'players':players}); plan=ChangeSet.from_state(state)
        breaker=deepcopy(state['players']['red_1']); payload={'team_id':'blue'}
        breaker['life']['interaction']={'action_id':plan.allocate(),'kind':'break_bed','target':payload,
                                       'params':payload,'started_at':11960,'progress':39,'phase':'active'}
        attacker=deepcopy(state['players']['red_2'])
        attacker['life']['interaction']={'action_id':plan.allocate(),'kind':'attack','target':{},'params':{},
                                         'started_at':11999,'progress':0,'phase':'active'}
        plan.players.update(red_1=breaker,red_2=attacker)
        state,_=apply_plan(state,plan,budget=LIMITS,validate=lambda value:validate_l2_state(value,self.defs,boundary=True))
        world=L2MatchEngine(self.defs,state); world.step(); after=world.state
        self.assertTrue(all(team['bed_state']['status']=='destroyed' for team in after['teams'].values()))
        self.assertEqual(after['execution']['attributed_beds']['red'],1)
        self.assertEqual(after['players']['blue_1']['life']['kind'],'eliminated')
        facts=world.last_facts
        self.assertEqual(sum(f['kind']=='bed_destroyed' and f['payload']['team_id']=='blue' for f in facts),1)
        self.assertEqual(sum(f['kind']=='bed_destroyed_globally' for f in facts),3)
        self.assertTrue(next(f for f in facts if f['kind']=='player_died' and f['payload']['player_id']=='blue_1')['payload']['final'])
        self.assertIsNone(after['result'])

    def test_game_end_records_tied_leaders_and_comparison(self):
        state=self.boundary_before(18000)
        state['execution']['attributed_beds'].update(red=1,blue=1)
        world=L2MatchEngine(self.defs,state); world.step(); result=world.state['result']
        self.assertEqual((result['kind'],result['reason'],result['tick']),('draw','game_end',18000))
        self.assertEqual(result['leaders'],['red','blue'])
        self.assertEqual(result['scores']['red'],{'remaining_players':3,'attributed_beds':1})
        self.assertEqual(result['scores']['green'],{'remaining_players':3,'attributed_beds':0})
        self.assertEqual(sum(f['kind']=='match_finished' for f in world.last_facts),1)
        bad=world.state; bad['result']['leaders']=['green']
        with self.assertRaisesRegex(ValueError,'result does not match'):
            validate_l2_state(bad,self.defs,boundary=True)

    def test_game_end_prefers_players_to_beds_and_natural_result_takes_precedence(self):
        state=self.boundary_before(18000)
        state['players']['red_1']['life']={'kind':'eliminated','eliminated_at':17999,'reason':'final_death'}
        state['execution']['attributed_beds'].update(red=2,blue=1)
        world=L2MatchEngine(self.defs,state); world.step(); result=world.state['result']
        self.assertEqual((result['kind'],result['winner_team_id'],result['leaders']),('win','blue',['blue']))
        self.assertEqual(result['scores']['red']['remaining_players'],2)

        state=self.boundary_before(18000)
        for team in ('blue','green','yellow'):
            for index in range(1,4):
                state['players'][f'{team}_{index}']['life']={'kind':'eliminated','eliminated_at':17999,'reason':'final_death'}
        world=L2MatchEngine(self.defs,state); world.step()
        self.assertEqual((world.state['result']['reason'],world.state['result']['winner_team_id']),('elimination','red'))
        self.assertEqual(sum(f['kind']=='match_finished' for f in world.last_facts),1)
        self.assertTrue(any(d['reason']=='already_decided' for d in world.state['execution']['diagnostics']))

    def test_restore_rejects_missing_mandatory_schedule(self):
        for kind in ('global_bed_destruction','game_end'):
            with self.subTest(kind=kind):
                snapshot=self.world().snapshot()
                snapshot['state']['execution']['pending_tasks']=[t for t in snapshot['state']['execution']['pending_tasks']
                                                                  if t['kind']!=kind]
                with self.assertRaisesRegex(ValueError,'Missing mandatory L2 schedule task'):
                    L2MatchEngine.restore(snapshot,self.defs)

    def test_early_or_duplicate_schedule_cannot_be_inserted(self):
        for kind,phase,when in (('global_bed_destruction',50,1),('game_end',90,18000)):
            with self.subTest(kind=kind):
                world=self.world(); plan=ChangeSet.from_state(world.state)
                plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind=kind,created_at=0,
                    execute_at=when,phase=phase,source_order=0,payload={}))
                with self.assertRaisesRegex(ValueError,'Invalid mandatory L2 schedule task'):
                    world.commit(plan)


if __name__=='__main__': unittest.main()
