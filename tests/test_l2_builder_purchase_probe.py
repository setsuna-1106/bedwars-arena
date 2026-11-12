"""Builder purchase counts have an explicit time and attribution boundary."""
import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('l2_builder_purchase_probe',
                                              ROOT / 'examples' / 'l2-builder-purchase-probe.py')
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


def event(tick, kind, player, **payload):
    return {'happened_at': tick, 'kind': kind, 'payload': {'player_id': player, **payload}}


class L2BuilderPurchaseProbeTests(unittest.TestCase):
    def test_counts_only_the_recorded_builder_purchases_after_its_last_placement(self):
        frames = [
            {'tick': 1, 'events': [event(1, 'item_purchased', 'red_1', product='wool',
                                          currency='iron', cost=4, quantity=16),
                                   event(1, 'block_placed', 'red_1', layer='bridge', item='wool')]},
            {'tick': 2, 'events': [event(2, 'player_died', 'red_1'),
                                   event(2, 'item_purchased', 'red_1', product='wool',
                                         currency='iron', cost=4, quantity=16),
                                   event(2, 'item_purchased', 'blue_1', product='wool',
                                         currency='iron', cost=4, quantity=16)]},
            {'tick': 3, 'events': [event(3, 'item_purchased', 'red_1', product='wool',
                                          currency='iron', cost=4, quantity=16)]},
            {'tick': 4, 'events': [event(4, 'item_purchased', 'red_1', product='wool',
                                          currency='iron', cost=4, quantity=16)]},
        ]
        result = probe.summarize(frames, ['red_1', 'blue_1'], before_tick=4)
        red, blue = result['builders']
        self.assertEqual((red['placements'], red['last_placement_tick'], red['wool_purchases']), (1, 1, 3))
        self.assertEqual(red['placement_types'], {'bridge:wool': 1})
        self.assertEqual((red['purchases_after_last_placement'], red['iron_spent_after_last_placement'],
                          red['wool_bought_after_last_placement'], red['deaths_after_last_placement']), (2, 8, 32, 1))
        self.assertIsNone(blue['last_placement_tick'])
        self.assertEqual(blue['purchases_after_last_placement'], 0)

    def test_bad_frame_timing_and_unverified_audits_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'contiguous'):
            probe.summarize([{'tick': 2, 'events': []}], ['red_1'], before_tick=3)
        with self.assertRaisesRegex(ValueError, 'different frame'):
            probe.summarize([{'tick': 1, 'events': [event(2, 'block_placed', 'red_1')]}],
                            ['red_1'], before_tick=3)
        with self.assertRaisesRegex(ValueError, 'audit'):
            probe.probe(Path('unused'), {}, {})


if __name__ == '__main__':
    unittest.main()
