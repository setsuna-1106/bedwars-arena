"""Fast state JSON checks retain the canonical encoder's acceptance boundary."""
from copy import deepcopy
import random
import unittest
from unittest.mock import patch

from bedwars_arena.core import l2_state
from bedwars_arena.core.geometry_work import geometry_work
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

    def test_changed_paths_keep_depth_and_scalar_checks(self):
        nested = -0.0
        for _ in range(127):
            nested = [nested]
        previous = {'branch': nested, 'counter': MAX_SAFE_INTEGER}
        self.assertTrue(l2_state._validate_state_json(previous))
        self.assertTrue(l2_state._validate_state_json({**previous, 'counter': False}, previous))

        too_deep = {**previous, 'branch': {'nested': nested}}
        with patch.object(l2_state, '_json', wraps=_json) as canonical:
            self.assertFalse(l2_state._validate_state_json(too_deep, previous))
            canonical.assert_called_once_with(too_deep)

        for counter in (1 << 100, float('-inf')):
            with self.subTest(counter=counter), self.assertRaises(ValueError):
                l2_state._validate_state_json({**previous, 'counter': counter}, previous)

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


    def test_owned_state_reuse_checks_changed_paths_and_cross_references(self):
        definitions = load_l2_definitions()
        state = l2_state.L2Boundary.create(
            definitions, seed=53, limits=l2_state.load_formal_l2_limits()).state
        cache = l2_state._L2ValidationCache()
        l2_state.validate_l2_state(state, definitions, boundary=True, _cache=cache)

        execution = {**state['execution'], 'diagnostics': [{'nested': [float('nan')]}]}
        with self.assertRaisesRegex(ValueError, 'Payload must contain JSON values'):
            l2_state.validate_l2_state({**state, 'execution': execution}, definitions,
                                       boundary=True, _cache=cache)

        cell, block = next(iter(state['terrain'].items()))
        player = deepcopy(state['players']['red_1'])
        player['life']['regeneration']['schedule_id'] = block['instance_id']
        players = {**state['players'], 'red_1': player}
        with self.assertRaisesRegex(ValueError, 'Duplicate or unallocated instance ID'):
            l2_state.validate_l2_state({**state, 'players': players}, definitions,
                                       boundary=True, _cache=cache)

        terrain = {**state['terrain'], cell: {**block, 'kind': 'wool'}}
        with self.assertRaisesRegex(ValueError, 'Original island terrain must remain intact'):
            l2_state.validate_l2_state({**state, 'terrain': terrain}, definitions,
                                       boundary=True, _cache=cache)

    def test_owned_terrain_reuse_charges_the_same_work_at_and_below_the_limit(self):
        definitions = load_l2_definitions()
        state = l2_state.L2Boundary.create(
            definitions, seed=53, limits=l2_state.load_formal_l2_limits()).state
        cache = l2_state._L2ValidationCache()
        with geometry_work(state['execution_limits']['geometry_work_per_tick'], revision=3) as cold:
            l2_state.validate_l2_state(state, definitions, boundary=True, _cache=cache)
        with geometry_work(cold.total, revision=3) as warm:
            l2_state.validate_l2_state(state, definitions, boundary=True, _cache=cache)
        self.assertEqual(cold.counts, warm.counts)

        limit = cold.counts['validation_original_cells'] + len(state['terrain']) // 2
        with geometry_work(limit, revision=3) as cold, self.assertRaisesRegex(ValueError, 'geometry work budget'):
            l2_state.validate_l2_state(state, definitions, boundary=True)
        with geometry_work(limit, revision=3) as warm, self.assertRaisesRegex(ValueError, 'geometry work budget'):
            l2_state.validate_l2_state(state, definitions, boundary=True, _cache=cache)
        self.assertEqual(cold.report(), warm.report())

    def test_terrain_scan_preserves_placement_order_and_fallback_diagnostics(self):
        island = {'min_x': -1, 'max_x': 1, 'min_z': 0, 'max_z': 1}
        map_data = {'terrain': {'islands': [{'bounds': island}]}}
        bounds = (-2, 2, -2, 2)
        terrain = {
            '0,0,-1': {'instance_id': 'i0000000000000003', 'kind': 'wood'},
            '-1,-1,0': {'instance_id': 'i0000000000000001', 'kind': 'original'},
            '0,-1,0': {'instance_id': 'i0000000000000002', 'kind': 'original'},
            '0,-1,-1': {'instance_id': 'i0000000000000004', 'kind': 'wool'},
        }

        def validate(candidate, used=()):
            instances = set(used)
            proof = l2_state._validate_terrain(
                candidate, map_data, bounds, instances, 5, None, plain_json=True)
            self.assertEqual(instances, set(used))
            return proof

        with patch.object(l2_state, 'scan_terrain', return_value=None):
            with geometry_work(6) as python_work:
                expected = validate(terrain)
        with geometry_work(6) as native_work:
            self.assertEqual(validate(terrain), expected)
        self.assertEqual(native_work.report(), python_work.report())
        self.assertEqual(expected.placed, [(0, 0, -1), (0, -1, -1)])

        for key, error in (('0,0,01', 'Invalid terrain coordinate'),
                           ('-0,0,-1', 'Terrain outside L2 map'),
                           ('0,0,2', 'Terrain outside L2 map')):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, error):
                validate({**terrain, key: terrain['0,0,-1']})
        with self.assertRaisesRegex(ValueError, 'Duplicate or unallocated instance ID'):
            validate(terrain, {'i0000000000000002'})


if __name__ == '__main__':
    unittest.main()
