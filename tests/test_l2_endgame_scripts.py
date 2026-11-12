"""Fixed scripts pursue opponents after beds are gone using authorized observations."""
from copy import deepcopy
import unittest

from bedwars_arena.agents.l2_scripts import BedDefender, ToolRaider, make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS


class Idle:
    name='endgame-idle';version='1'
    def act(self,observation):return []


class L2EndgameScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def world(self,preset):
        return L2MatchEngine.create(self.definitions,seed=53,limits=LIMITS,match_id='endgame-script',preset=preset)

    def eliminate(self,world,players):
        plan=ChangeSet.from_state(world.state)
        for pid in players:
            player=deepcopy(world.state['players'][pid])
            player['life']={'kind':'eliminated','eliminated_at':0,'reason':'final_death'}
            plan.players[pid]=player
        world.commit(plan)

    def test_defender_seeks_visible_opponent_and_wins_after_beds_destroyed(self):
        preset={'beds':dict.fromkeys(('red','blue','green','yellow'),False),'players':{
            'red_2':{'x':0.5,'z':0.5,'facing_x':1,'facing_z':0,'protection_ticks':0},
            'blue_1':{'x':6.5,'z':0.5,'health':4,'protection_ticks':0}}}
        world=self.world(preset)
        self.eliminate(world,['red_1','red_3','blue_2','blue_3']+
                             [f'{team}_{i}' for team in ('green','yellow') for i in (1,2,3)])
        match=L2MatchBoundary(world,episode_limit_ticks=80)
        policies={row['player_id']:Idle() for row in self.definitions.scenario.data['players']}
        policies['red_2']=BedDefender()
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=20)
        result=runner.run()
        self.assertTrue(result['terminated'])
        self.assertFalse(result['truncated'])
        self.assertEqual((result['result']['kind'],result['result']['winner_team_id'],result['result']['reason']),
                         ('win','red','elimination'))
        self.assertEqual(match.state['players']['blue_1']['life']['kind'],'eliminated')
        self.assertFalse(any(row['faults'] for row in runner.rounds))
        replay=verify_trace(runner.trace(),self.definitions)
        self.assertEqual(replay['checked_ticks'],result['tick'])

    def test_raider_keeps_seeking_when_only_own_bed_remains(self):
        bag={'wooden_sword':1,'shears':1,'pickaxe_1':1}
        preset={'beds':{'blue':False,'green':False,'yellow':False},'players':{
            'red_1':{'x':0.5,'z':0.5,'inventory':bag,'pickaxe_tier':1,'protection_ticks':0}}}
        world=self.world(preset);match=L2MatchBoundary(world,episode_limit_ticks=2);match.open_round('r0')
        requests=ToolRaider().act(match.observe('red_1'))
        self.assertTrue(any(request['kind']=='move' for request in requests),requests)

    def test_hidden_enemy_positions_do_not_change_endgame_decision(self):
        beds=dict.fromkeys(('red','blue','green','yellow'),False)
        def observe(blue_x):
            preset={'beds':beds,'players':{
                'red_2':{'x':0.5,'z':0.5,'protection_ticks':0},
                'blue_1':{'x':blue_x,'z':0.5,'protection_ticks':0}}}
            match=L2MatchBoundary(self.world(preset),episode_limit_ticks=2);match.open_round('r0')
            return match.observe('red_2')
        first=observe(40.5);second=observe(45.5)
        self.assertEqual(first,second)
        left=BedDefender().act(first);right=BedDefender().act(second)
        self.assertEqual(left,right)
        self.assertTrue(any(request['kind']=='move' for request in left))

    def test_public_team_elimination_changes_the_base_pursuit(self):
        preset={'beds':dict.fromkeys(('red','blue','green','yellow'),False),'players':{
            'red_2':{'x':2.5,'z':-3.5,'protection_ticks':0}}}
        def decision(blue_eliminated):
            world=self.world(preset)
            if blue_eliminated:self.eliminate(world,[f'blue_{i}' for i in (1,2,3)])
            match=L2MatchBoundary(world,episode_limit_ticks=2);match.open_round('r0')
            observation=match.observe('red_2')
            self.assertEqual(observation['visible_enemies'],[])
            self.assertEqual(next(team for team in observation['teams'] if team['team_id']=='blue')['eliminated'],
                             blue_eliminated)
            return next(request['payload'] for request in BedDefender().act(observation)
                        if request['kind']=='move')
        self.assertEqual(decision(False),{'x':1,'z':0})
        self.assertEqual(decision(True),{'x':0,'z':-1})

    def test_prior_policy_version_cannot_restore_into_new_sessions(self):
        world=self.world({});match=L2MatchBoundary(world,episode_limit_ticks=2)
        policies=make_l2_script_policies(self.definitions)
        self.assertEqual({policy.name:policy.version for policy in policies.values()},
                         {'l2-economy-builder':'1.2','l2-bed-defender':'1.1','l2-tool-raider':'1.1'})
        runner=L2MatchRunner(match,policies,soft_timeout_ms=10000)
        checkpoint=runner.checkpoint();checkpoint['runner']['identities']['red_1']['version']='1.1'
        checkpoint['sessions']['red_1']['identity']['version']='1.1'
        with self.assertRaisesRegex(ValueError,'policy identity mismatch'):
            L2MatchRunner.restore_checkpoint(checkpoint,self.definitions,make_l2_script_policies(self.definitions))


if __name__=='__main__':unittest.main()
