"""Fast state JSON checks retain the canonical encoder's acceptance boundary."""
from copy import deepcopy
import random
import unittest
from unittest.mock import patch

from bedwars_arena.core import l2_state
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.scheduler import _json
from bedwars_arena.core.time import MAX_SAFE_INTEGER


class OddString(str):
    def __lt__(self, other):
        raise TypeError('custom key ordering is not serializable')


def result(function, value):
    try:
        function(value)
        return None
    except (TypeError, ValueError, RecursionError) as error:
        return type(error), str(error)


class L2StateJsonValidationTests(unittest.TestCase):
    def test_canonical_acceptance_and_errors_match_for_valid_and_invalid_values(self):
        deep = None
        for _ in range(140):
            deep = [deep]
        cycle = []
        cycle.append(cycle)
        cases = [None, True, False, 0, -MAX_SAFE_INTEGER, MAX_SAFE_INTEGER,
                 -0.0, 1e-300, 1e300, '中文\ud800', {'z': [1, None, {'a': False}]},
                 deep, MAX_SAFE_INTEGER + 1, -MAX_SAFE_INTEGER - 1, float('nan'),
                 float('inf'), -float('inf'), {'a': float('nan')}, {1: 'invalid'},
                 {'a': (1, 2)}, {'a': object()}, {'z': 0, OddString('a'): 1}, cycle]
        self.assertIs(result(_json, {'z': 0, OddString('a'): 1})[0], TypeError)
        for value in cases:
            with self.subTest(value=repr(value)[:100]):
                old = result(_json, value)
                new = result(l2_state._validate_state_json, value)
                # Recursive error text may differ because the fallback has an
                # additional stack frame; all other errors retain the message.
                if old and old[0] is RecursionError:
                    self.assertIsNotNone(new)
                    self.assertIs(new[0], RecursionError)
                else:
                    self.assertEqual(new, old)

    def test_random_plain_values_and_subclasses_preserve_existing_behavior(self):
        rng = random.Random(5177)
        atoms = [None, True, False, 0, -1, MAX_SAFE_INTEGER, -0.0, 0.25, 'a', '雪']

        def value(depth):
            if depth == 0 or rng.random() < 0.5:
                return rng.choice(atoms)
            if rng.random() < 0.5:
                return [value(depth - 1) for _ in range(rng.randrange(5))]
            return {f'k{index}': value(depth - 1) for index in range(rng.randrange(5))}

        for _ in range(300):
            sample = value(5)
            before = deepcopy(sample)
            self.assertIsNone(result(_json, sample))
            self.assertIsNone(result(l2_state._validate_state_json, sample))
            self.assertEqual(sample, before)

        class CustomList(list):
            pass

        samples = [CustomList([1, 2]), {OddString('z'): 1}, {'z': 0, OddString('a'): 1}]
        for sample in samples:
            with self.subTest(sample=sample), patch.object(l2_state, '_json', wraps=_json) as canonical:
                expected = result(_json, sample)
                self.assertEqual(result(l2_state._validate_state_json, sample), expected)
                canonical.assert_called_once_with(sample)

    def test_complete_boundary_rejects_invalid_diagnostic_json(self):
        definitions = load_l2_definitions()
        limits = {'schema_version': 1, 'purpose': 'temporary_test', 'active_scheduled_tasks': 512,
                  'pending_intents': 512, 'ground_entities': 128, 'other_entities': 128,
                  'seen_messages_and_requests': 50000, 'work_items_per_tick': 2048,
                  'input_bytes_per_player_per_round': 4096, 'public_references_per_team': 4096,
                  'pending_feedback_per_player': 1024}
        state = l2_state.L2Boundary.create(definitions, seed=53, limits=limits).state
        l2_state.validate_l2_state(state, definitions, boundary=True)
        for invalid in (float('nan'), MAX_SAFE_INTEGER + 1, {1: 'invalid'}, ('tuple',)):
            state['execution']['diagnostics'] = [{'nested': [invalid]}]
            with self.subTest(invalid=repr(invalid)), self.assertRaises(ValueError):
                l2_state.validate_l2_state(state, definitions, boundary=True)


if __name__ == '__main__':
    unittest.main()
