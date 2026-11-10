"""A whole authorized observation frame has a recoverable geometry budget."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.core.world import WorldFault
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_geometry_limit import geometry_limits
from test_l2_runner import Policy


def observation_limits():
    return {**geometry_limits(),'schema_version':6,'observation_geometry_work_per_round':100000000}


class L2ObservationGeometryLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.definitions=load_l2_definitions()

    def match(self,limits=None,*,episode_limit=3,preset=None):
        world=L2MatchEngine.create(self.definitions,seed=157,limits=limits or observation_limits(),
                                   match_id='observation-geometry',preset=preset)
        return L2MatchBoundary(world,episode_limit_ticks=episode_limit)

    def policies(self):
        return {row['player_id']:Policy() for row in self.definitions.scenario.data['players']}

    def seal(self,match):
        state=match.state;round_id=state['execution']['round']['id']
        packets=[]
        for pid,player in state['players'].items():
            requests=([{'request_id':'turn','kind':'turn','payload':{'x':1,'z':0}}]
                      if pid=='red_1' else [])
            packets.append({'protocol_version':1,'match_id':state['match_id'],'player_id':pid,
                'decision_round_id':round_id,'observed_tick':state['tick'],
                'life_index':player['life_index'],'requests':requests})
        match.receive_actions_batch(packets);match.seal_round()

    def test_schema_is_explicit_and_formal_remains_closed(self):
        limits=observation_limits();self.assertEqual(validate_limits(limits),limits)
        cases=[]
        missing=deepcopy(limits);del missing['observation_geometry_work_per_round'];cases.append(missing)
        boolean=deepcopy(limits);boolean['observation_geometry_work_per_round']=True;cases.append(boolean)
        negative=deepcopy(limits);negative['observation_geometry_work_per_round']=-1;cases.append(negative)
        formal=deepcopy(limits);formal['purpose']='formal';cases.append(formal)
        for candidate in cases:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):validate_limits(candidate)

    def test_eager_frame_matches_lazy_frame_and_returns_detached_observations(self):
        lazy,eager=self.match(geometry_limits()),self.match()
        lazy.open_round('r0');eager.open_round('r0')
        for pid in eager.state['players']:
            self.assertEqual(lazy.observe(pid),eager.observe(pid))
        before=eager.observe('red_1');changed=eager.observe('red_1')
        changed['teammates'].clear();changed['visible_cells'].clear()
        self.assertEqual(eager.observe('red_1'),before)
        self.assertGreater(eager._last_observation_geometry['total'],0)

    def test_exact_limit_restores_a_sealed_frame_with_public_references(self):
        preset={'players':{'red_1':{'x':0,'z':0}},
                'ground_items':[{'item_key':'iron','quantity':1,'x':0,'z':0}]}
        probe=self.match(preset=preset);probe.open_round('r0')
        required=probe._last_observation_geometry['total']
        self.assertGreater(len(probe._references.data['teams']['red']['instances']),0)
        limits=observation_limits();limits['observation_geometry_work_per_round']=required
        match=self.match(limits,preset=preset);match.open_round('r0')
        first={pid:match.observe(pid) for pid in match.state['players']};self.seal(match)
        snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.definitions,world_type=L2MatchEngine)
        self.assertEqual(restored._last_observation_geometry['total'],required)
        self.assertEqual({pid:restored.observe(pid) for pid in restored.state['players']},first)
        self.assertEqual(restored.snapshot(),snapshot)

    def test_opening_limit_fault_keeps_boundary_and_replays(self):
        probe=self.match();probe.open_round('r0')
        limits=observation_limits();limits['observation_geometry_work_per_round']=probe._last_observation_geometry['total']-1
        match=self.match(limits);runner=L2MatchRunner(match,self.policies(),soft_timeout_ms=10000)
        with self.assertRaisesRegex(WorldFault,'geometry work budget exceeded'):runner.decision_step()
        trace=runner.trace()
        self.assertEqual(trace['summary']['failure']['stage'],'round_open')
        self.assertEqual(trace['final_snapshot'],trace['initial_snapshot'])
        self.assertTrue(verify_trace(trace,self.definitions)['failure_reproduced'])

    def test_terminal_frame_is_cached_and_recoverable(self):
        preset={'players':{'red_1':{'x':-3.3,'z':0}},
                'ground_items':[{'item_key':'iron','quantity':1,'x':8.8,'z':0}]}
        def make_runner(limits=None):
            match=self.match(limits,episode_limit=1,preset=preset);policies=self.policies()
            policies['red_1']=Policy(lambda _obs,_n:[{'request_id':'move','kind':'move','payload':{'x':1,'z':0}}])
            return match,L2MatchRunner(match,policies,soft_timeout_ms=10000)
        probe,trial=make_runner();trial.run();opening_work=probe._last_observation_geometry['total']
        self.assertEqual(len(probe._references.data['teams']['red']['instances']),0)
        probe.observe('red_1');terminal_work=probe._last_observation_geometry['total']
        self.assertEqual(len(probe._references.data['teams']['red']['instances']),1)
        limits=observation_limits();limits['observation_geometry_work_per_round']=max(opening_work,terminal_work)
        match,runner=make_runner(limits);runner.run()
        self.assertTrue(runner.truncated)
        first=match.observe('red_1');self.assertFalse(first['action_required'])
        snapshot=match.snapshot()
        restored=L2MatchBoundary.restore(snapshot,self.definitions,world_type=L2MatchEngine)
        self.assertEqual(restored.observe('red_1'),first)
        self.assertEqual(restored._last_observation_geometry['total'],terminal_work)
        self.assertEqual(restored.snapshot(),snapshot)


if __name__=='__main__':unittest.main()
