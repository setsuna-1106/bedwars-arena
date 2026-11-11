"""L2 PPO single-frame information and legal request adapter."""
from copy import deepcopy
import importlib.util
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.transactions import ChangeSet
from bedwars_arena.interfaces.l2_actions import request_error
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy

HAS_NUMPY=importlib.util.find_spec('numpy') is not None
if HAS_NUMPY:
    import numpy as np
    from bedwars_arena.training.l2_encoding import ACTIONS, FEATURE_SIZE, action_mask, decode_action, encode_observation

@unittest.skipUnless(HAS_NUMPY,'NumPy is an optional training dependency')
class L2TrainingEncodingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def world(self,preset=None):
        return L2MatchEngine.create(self.definitions,seed=91,limits=LIMITS,match_id='l2-ppo-encoding',preset=preset)

    def observation(self,world,pid='red_1'):
        match=L2MatchBoundary(world,episode_limit_ticks=3);match.open_round('round-0')
        return match.observe(pid)

    def test_feature_shape_and_hidden_changes_do_not_change_features_or_mask(self):
        plain=self.world();hidden=self.world();plan=ChangeSet.from_state(hidden.state)
        player=deepcopy(hidden.state['players']['blue_1'])
        player['life']['inventory']['diamond']=13;plan.players['blue_1']=player
        team=deepcopy(hidden.state['teams']['blue'])
        team['trap_queue'].append({'trap_id':plan.allocate(),'trap_type':'reveal','purchased_by':'blue_1','purchased_at':0})
        plan.teams['blue']=team;hidden.commit(plan)
        a=self.observation(plain);b=self.observation(hidden)
        self.assertEqual(a,b);x=encode_observation(a);y=encode_observation(b)
        self.assertEqual(x.shape,(FEATURE_SIZE,));self.assertTrue(np.isfinite(x).all())
        np.testing.assert_array_equal(x,y);np.testing.assert_array_equal(action_mask(a),action_mask(b))

    def test_valid_observations_cover_l2_action_families_without_private_targets(self):
        rich={'wooden_sword':1,'shears':1,'iron':64,'gold':32,'diamond':8,'emerald':8,
              'wool':16,'wood':16,'end_stone':12,'bow':1,'arrow':8,'tnt':1,
              'golden_apple':1,'speed_potion':1,'invisibility_potion':1}
        preset={'players':{'red_1':{'x':5,'z':46,'held_item':'shears','inventory':rich},
                           'red_2':{'x':-5,'z':46,'inventory':rich},
                           'red_3':{'x':38.5,'z':-.5,'held_item':'shears'},
                           'blue_1':{'x':6,'z':46,'protection_ticks':0}},
                'containers':{'red':{'iron':7,'wool':8}}}
        world=self.world(preset);plan=ChangeSet.from_state(world.state)
        plan.terrain['6,0,44']={'instance_id':plan.allocate(),'kind':'wool'};world.commit(plan)
        match=L2MatchBoundary(world,episode_limit_ticks=3);match.open_round('round-0')
        observations=[match.observe(pid) for pid in ('red_1','red_2','red_3')]
        for item in ('wool','tnt','bow','golden_apple','speed_potion','invisibility_potion'):
            where={'x':3.5,'z':36.5} if item=='wool' else {'x':0,'z':0}
            bag={'wooden_sword':1,'shears':1,item:8 if item in ('wool','arrow') else 1}
            if item=='bow': bag['arrow']=8
            variant=self.world({'players':{'red_1':{**where,'held_item':item,'inventory':bag}}})
            observations.append(self.observation(variant))
        seen=set()
        for obs in observations:
            mask=action_mask(obs);self.assertEqual(mask.shape,(len(ACTIONS),));self.assertTrue(mask[0])
            for index,available in enumerate(mask):
                if not available or ACTIONS[index][0] in seen: continue
                action=ACTIONS[index];requests=decode_action(obs,index)
                for request in requests: self.assertIsNone(request_error(request),request)
                if action[0]=='break_block':
                    reference=requests[-1]['payload']['reference'];self.assertTrue(reference.startswith('red-r'))
                seen.add(action[0])
        self.assertEqual(seen,{'hold','cancel','move','turn','select','attack','shoot','consume','break_bed',
                               'break_block','place_block','place_tnt','buy','buy_upgrade','buy_trap',
                               'drop_resource','chest_transfer'})

    def test_decoded_buy_and_chest_transfer_execute_in_real_engine(self):
        bag={'wooden_sword':1,'shears':1,'iron':8}
        preset={'players':{'red_1':{'x':5,'z':46,'inventory':bag},'red_2':{'x':-5,'z':46,'inventory':bag}},
                'containers':{'red':{'iron':7}}}
        match=L2MatchBoundary(self.world(preset),episode_limit_ticks=1)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        buy=ACTIONS.index(('buy','wool')); deposit=ACTIONS.index(('chest_transfer',0,'deposit','iron','one'))
        policies['red_1']=Policy(lambda obs,n:decode_action(obs,buy))
        policies['red_2']=Policy(lambda obs,n:decode_action(obs,deposit))
        runner=L2MatchRunner(match,policies,soft_timeout_ms=5000);runner.run()
        self.assertEqual(match.state['players']['red_1']['life']['inventory']['wool'],16)
        self.assertEqual(match.state['containers']['red']['inventory']['iron'],8)
        self.assertFalse(runner.rounds[0]['faults'])

    def test_terminal_observation_has_only_hold_and_still_encodes(self):
        match=L2MatchBoundary(self.world(),episode_limit_ticks=1)
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        L2MatchRunner(match,policies,soft_timeout_ms=5000).run();obs=match.observe('red_1')
        self.assertFalse(obs['action_required']);self.assertEqual(int(action_mask(obs).sum()),1)
        self.assertEqual(decode_action(obs,0),[]);self.assertEqual(encode_observation(obs).shape,(FEATURE_SIZE,))
        with self.assertRaises(ValueError): decode_action(obs,ACTIONS.index(('move',1,0)))


if __name__=='__main__': unittest.main()
