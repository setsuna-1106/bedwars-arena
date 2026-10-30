"""A phase-10 respawn must not change the preceding sealed round's roster."""
from copy import deepcopy
import json
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy
from test_l2_s3_engine import req


class L2RespawnRoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def test_respawn_after_closed_round_runs_and_replays_without_old_input(self):
        preset={'players':{'red_1':{'x':0,'z':0,'health':1,'protection_ticks':0},
                           'blue_1':{'x':1,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0}}}
        world=L2MatchEngine.create(self.definitions,seed=97,limits=LIMITS,match_id='respawn-round',preset=preset)
        match=L2MatchBoundary(world,episode_limit_ticks=63)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        policies['red_1']=Policy(lambda obs,n:[req('old-move','move',{'x':0,'z':1})] if n==1 else [])
        policies['blue_1']=Policy(lambda obs,n:[req('hit','attack',{})] if n==1 else [])
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000,snapshot_interval_ticks=30)
        runner.decision_step()
        life=match.state['players']['red_1']['life'];self.assertEqual(life['kind'],'respawning')
        respawn_at=life['respawn_at'];self.assertEqual(respawn_at,61)
        while match.state['tick']<respawn_at-1: runner.decision_step()
        runner.decision_step(); state=match.state;new=state['players']['red_1']
        self.assertEqual((state['tick'],new['life_index'],new['life']['kind']),(respawn_at,2,'alive'))
        self.assertIsNone(new['life']['movement'])
        self.assertNotIn('red_1',[json.loads(item['json'])['player_id']
                                  for item in runner.rounds[-1]['batch']])
        runner.run();self.assertEqual(verify_trace(runner.trace(),self.definitions,from_tick=60)['checked_ticks'],3)
        self.assertFalse(any(round_['faults'] for round_ in runner.rounds))
        self.assertIn(respawn_at,[obs['observed_tick'] for obs in policies['red_1'].seen])

    def test_incomplete_sealed_round_at_published_boundary_is_still_rejected(self):
        world=L2MatchEngine.create(self.definitions,seed=98,limits=LIMITS,match_id='missing-round')
        world.open_round('r0');state=deepcopy(world.state)
        state['execution']['round']['sealed']=True
        with self.assertRaisesRegex(ValueError,'Sealed round is missing required players'):
            validate_l2_state(state,self.definitions,boundary=True)
        with self.assertRaisesRegex(ValueError,'Required player packets are missing'): world.seal_round()


if __name__=='__main__': unittest.main()
