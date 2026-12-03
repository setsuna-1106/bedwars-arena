"""Internal read sharing must not expose or mutate published observations."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.definitions import load_l1_definitions
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import L2Boundary, load_formal_l2_limits
from bedwars_arena.core.world import WorldEngine, WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary, L2ObservationFrame
from bedwars_arena.interfaces.l2_public_refs import PublicReferenceState
from bedwars_arena.runner import l2_match
from test_l2_life import LIMITS


class L2BoundaryIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def test_borrowed_frame_survives_input_and_tick_without_aliasing_public_data(self):
        world=L2MatchEngine.create(self.definitions,seed=112,limits=LIMITS,match_id='isolation')
        match=L2MatchBoundary(world,episode_limit_ticks=3);match.open_round('r0')
        frame=match._frame;before=frame.observe('red_1');untouched=deepcopy(before)
        before['teammates'][0]['inventory']['iron']=999
        before['action_mask']['actions'].clear(); before['feedback']['hit_events'].append({'tick':-1})
        ground=next(cell['ground'] for cell in before['visible_cells'] if cell['ground'] is not None)
        ground['material']='wool'
        before['visible_cells'].clear();before['rules']['combat']['max_hp']=1
        detached=match.state;detached['players']['red_1']['life']['inventory']['iron']=999
        self.assertEqual(frame.observe('red_1'),untouched)
        self.assertNotIn('iron',match.state['players']['red_1']['life']['inventory'])
        state=match.state
        packets=[{'protocol_version':1,'match_id':'isolation','player_id':pid,'decision_round_id':'r0',
                  'observed_tick':0,'life_index':player['life_index'],
                  'requests':[{'request_id':'move','kind':'move','payload':{'x':1,'z':0}}] if pid=='red_1' else []}
                 for pid,player in state['players'].items()]
        match.receive_actions_batch(packets);match.seal_round();match.advance()
        self.assertEqual(frame.observe('red_1'),untouched)
        detached = match.snapshot()
        detached['world']['state']['terrain'].clear()
        self.assertEqual(match.snapshot()['world']['state']['terrain'], state['terrain'])
        match.open_round('r1');after=match.observe('red_1')
        self.assertIs(match._frame._profile,frame._profile)
        self.assertIs(match._frame._visibility.map,frame._visibility.map)
        self.assertAlmostEqual(after['teammates'][0]['position']['x'],0.2)
        self.assertNotEqual(after,untouched)

    def test_stock_borrowing_keeps_wrapped_and_overridden_policies_detached(self):
        world=L2MatchEngine.create(self.definitions,seed=112,limits=load_formal_l2_limits(),
                                   match_id='stock-isolation')
        match=L2MatchBoundary(world,episode_limit_ticks=2)
        policies=make_l2_script_policies(self.definitions)

        def mutate(observation):
            observation['visible_cells'].clear()
            observation['teammates'][0]['inventory'].clear()
            observation['action_mask']['actions'].clear(); observation['feedback']['hit_events'].clear()
            observation['rules']['combat']['max_hp']=1
            return []

        class WrappedPolicy:
            name=policies['red_1'].name
            version=policies['red_1'].version
            act=staticmethod(mutate)

        policies['red_1']=WrappedPolicy()
        policies['red_2']._decide=lambda observation,me,requests:mutate(observation)
        runner=l2_match.L2MatchRunner(match,policies,soft_timeout_ms=10000)
        state=match._published_state()
        match.open_round('round-0')
        observations,borrowed=runner._round_observations()
        before=deepcopy(observations)
        self.assertTrue(borrowed)
        with patch.object(l2_match,'copy_l2_projection',wraps=l2_match.copy_l2_projection) as detach:
            runner._collect_round(state,observations,_borrowed=borrowed)
        self.assertEqual(detach.call_count,2)
        self.assertEqual(observations,before)
        self.assertEqual(runner.rounds[-1]['faults'],{})

    def test_direct_frame_and_boundary_without_tick_engine_remain_detached(self):
        world=L2Boundary.create(self.definitions,seed=113,limits=LIMITS,match_id='boundary-only')
        state=world.state;refs=PublicReferenceState(self.definitions,state)
        frame=L2ObservationFrame(self.definitions,state,refs,'direct')
        original=frame.observe('red_1');state['players']['red_1']['life']['inventory']['iron']=123
        self.assertEqual(frame.observe('red_1'),original)
        match=L2MatchBoundary(world,episode_limit_ticks=2);match.open_round('r0')
        self.assertEqual(match.observe('red_1')['observed_tick'],0)
        self.assertNotIn('iron',match.observe('red_1')['teammates'][0]['inventory'])

    def test_failed_round_transitions_preserve_old_boundaries(self):
        worlds=[WorldEngine.create(load_l1_definitions(),seed=114,match_id='round-l1'),
                L2MatchEngine.create(self.definitions,seed=114,limits=LIMITS,match_id='round-l2'),
                L2Boundary.create(self.definitions,seed=114,limits=LIMITS,match_id='round-boundary')]
        for world in worlds:
            with self.subTest(world=type(world).__name__):
                advancing=type(world) is L2MatchEngine
                failure=WorldFault if advancing else ValueError
                def validation_failure():
                    if type(world) is L2Boundary:
                        return patch('bedwars_arena.core.l2_state.validate_l2_state',side_effect=ValueError('injected'))
                    return patch.object(world,'_validate_boundary',side_effect=ValueError('injected'))
                old=world._state;before=deepcopy(old)
                with validation_failure(), self.assertRaisesRegex(failure,'injected'):
                    world.open_round('r0')
                self.assertEqual(world._state,before);self.assertEqual(world.state,before)
                if advancing:
                    with self.assertRaises(WorldFault): world.open_round('r0')
                    world=L2MatchEngine.restore(world.snapshot(),self.definitions)
                world.open_round('r0');self.assertEqual(old,before)
                state=world.state
                packets=[{'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                          'decision_round_id':'r0','observed_tick':state['tick'],
                          'life_index':player['life_index'],'requests':[]}
                         for pid,player in state['players'].items()]
                world.receive_actions_batch(packets)
                old=world._state;before=deepcopy(old)
                with validation_failure(), self.assertRaisesRegex(failure,'injected'):
                    world.seal_round()
                self.assertEqual(world._state,before);self.assertEqual(world.state,before)
                if advancing:
                    with self.assertRaises(WorldFault): world.seal_round()
                    world=L2MatchEngine.restore(world.snapshot(),self.definitions)
                world.seal_round();self.assertEqual(old,before)
                self.assertTrue(world.state['execution']['round']['sealed'])


if __name__=='__main__': unittest.main()
