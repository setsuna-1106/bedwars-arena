"""Check regeneration and damage ordering in the complete L2 match engine."""
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary


class L2MatchRegenerationTests(unittest.TestCase):
    def test_heal_before_damage_reschedules_and_survives_match_restore(self):
        definitions = load_l2_definitions()
        preset = {'players': {
            'red_1': {'x': 0, 'z': 0, 'facing_x': 1, 'facing_z': 0, 'protection_ticks': 0},
            'blue_1': {'x': 1, 'z': 0, 'facing_x': -1, 'facing_z': 0,
                       'protection_ticks': 0, 'health': 14},
        }}
        world = L2MatchEngine.create(definitions, seed=41, limits=load_formal_l2_limits(),
                                     match_id='l2-regeneration-order', preset=preset)
        match = L2MatchBoundary(world, episode_limit_ticks=161)

        def submit(round_id, requests):
            match.open_round(round_id)
            state = match.state
            packets = [{'protocol_version': 1, 'match_id': state['match_id'], 'player_id': pid,
                        'decision_round_id': round_id, 'observed_tick': state['tick'],
                        'life_index': player['life_index'], 'requests': requests.get(pid, [])}
                       for pid, player in state['players'].items() if player['life']['kind'] == 'alive']
            receipts = match.receive_actions_batch(packets)
            self.assertTrue(all(not receipt['packet_errors'] for receipt in receipts))
            match.seal_round()

        for _ in range(79):
            match.advance()
        self.assertEqual(match.state['players']['blue_1']['life']['vitality']['health'], 14)
        submit('attack-at-80', {'red_1': [{'request_id': 'attack', 'kind': 'attack', 'payload': {}}]})
        match.advance()
        events = [event for event in world.last_facts if event['kind'] in ('natural_heal', 'melee_hit')]
        self.assertEqual([(event['kind'], event['phase']) for event in events],
                         [('natural_heal', 55), ('melee_hit', 60)])
        self.assertEqual(events[0]['payload']['player_id'], 'blue_1')
        self.assertEqual(events[1]['payload']['target_player_id'], 'blue_1')
        life = match.state['players']['blue_1']['life']
        self.assertEqual(life['vitality'], {'health': 11, 'absorption': 0})
        self.assertEqual(life['regeneration']['next_trigger_at'], 160)

        submit('cancel-attack', {'red_1': [{'request_id': 'cancel', 'kind': 'cancel',
                                            'payload': {'channel': 'interaction'}}]})
        for _ in range(79):
            match.advance()
        self.assertEqual(match.state['tick'], 159)
        self.assertEqual(match.state['players']['blue_1']['life']['vitality']['health'], 11)
        self.assertEqual(match.state['players']['blue_1']['life']['regeneration']['next_trigger_at'], 160)

        saved = match.snapshot()
        restored = L2MatchBoundary.restore(saved, definitions, world_type=L2MatchEngine)
        self.assertEqual(match.advance(), restored.advance())
        self.assertEqual(match.snapshot(), restored.snapshot())
        self.assertEqual(world.last_facts, restored._world.last_facts)
        life = match.state['players']['blue_1']['life']
        self.assertEqual(life['vitality'], {'health': 12, 'absorption': 0})
        self.assertEqual(life['regeneration']['next_trigger_at'], 240)
        heals = [event for event in world.last_facts if event['kind'] == 'natural_heal'
                 and event['payload']['player_id'] == 'blue_1']
        self.assertEqual([(event['happened_at'], event['payload']['amount']) for event in heals], [(160, 1)])
        self.assertFalse(any(event['kind'] == 'melee_hit' for event in world.last_facts))

        match.open_round('observe-after-restore')
        restored.open_round('observe-after-restore')
        for player in definitions.scenario.data['players']:
            pid = player['player_id']
            self.assertEqual(match.observe(pid), restored.observe(pid))


if __name__ == '__main__':
    unittest.main()
