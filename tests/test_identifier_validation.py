"""Identifier validation retains its public and world-state boundaries."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import validate_l2_state
from bedwars_arena.core.time import identifier
from test_l2_life import LIMITS


class IdentifierValidationTests(unittest.TestCase):
    def test_unicode_lengths_and_every_ascii_control(self):
        for value in ('猫', 'é\u0301', '\x7f', 'x' * 128):
            with self.subTest(value=value):self.assertEqual(identifier(value), value)
        for control in map(chr, range(32)):
            with self.subTest(code=ord(control)), self.assertRaisesRegex(ValueError, 'control characters'):
                identifier('a' + control + 'z')
        for value in ('', 'x' * 129, None, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):identifier(value)

    def test_string_subclass_iteration_is_preserved(self):
        class ControlIteration(str):
            def __iter__(self):return iter('\x00')
        with self.assertRaisesRegex(ValueError, 'control characters'):
            identifier(ControlIteration('visible'))

    def test_invalid_and_duplicate_terrain_instance_ids_are_rejected(self):
        definitions=load_l2_definitions()
        original=L2MatchEngine.create(definitions,seed=269,limits=LIMITS,match_id='id-validation').state
        keys=list(original['terrain'])
        for value in ('', 'i000000000000000\n', 'i000000000000000G',
                      'i' + 'f' * 16, original['terrain'][keys[1]]['instance_id']):
            state=deepcopy(original);state['terrain'][keys[0]]['instance_id']=value
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_l2_state(state,definitions,boundary=True)


if __name__=='__main__':unittest.main()
