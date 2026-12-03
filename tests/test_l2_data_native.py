"""Engine JSON copies preserve Python types, aliases and public isolation."""
from copy import deepcopy
import sys
import unittest
from unittest.mock import patch

from bedwars_arena.agents import l2_scripts
from bedwars_arena.core._l2_data_native import (copy_l2_json, copy_l2_projection, encode_projection_cells,
                                               json_utf8_size, visible_route, _projection_kernels)
from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.replay.record import canonical


class L2JsonCopyTests(unittest.TestCase):
    def test_nested_copy_preserves_order_aliases_and_scalar_encodings(self):
        shared = [{'name': '雪', 'number': -0.0, 'empty': None, 'ok': True}]
        source = {'z': shared, 'a': [shared, False, 42]}
        detached = copy_l2_json(source)
        self.assertEqual(canonical(detached), canonical(source))
        self.assertEqual(list(detached), list(source))
        self.assertEqual(list(detached['z'][0]), list(source['z'][0]))
        self.assertIs(detached['a'][0], detached['z'])
        detached['z'][0].clear()
        detached['a'].append('extra')
        self.assertEqual(source['z'][0]['name'], '雪')
        self.assertEqual(len(source['a']), 3)

    def test_custom_values_and_cycles_retain_deepcopy_behavior(self):
        class CopyHook:
            def __deepcopy__(self, memo):
                return ['custom']

        self.assertEqual(copy_l2_json({'hook': CopyHook()}), {'hook': ['custom']})
        source = []
        source.append({'cycle': source})
        detached = copy_l2_json(source)
        self.assertIs(detached[0]['cycle'], detached)
        self.assertIsNot(detached, source)

    @unittest.skipUnless(hasattr(sys, 'getrefcount'), 'CPython reference counts required')
    def test_temporary_copies_release_references(self):
        token = str(object())
        source = {'values': [token, {'same': token}]}
        before = sys.getrefcount(token)
        for _ in range(100):
            self.assertEqual(copy_l2_json(source), deepcopy(source))
        self.assertEqual(sys.getrefcount(token), before)

    def test_capacity_size_matches_canonical_utf8_and_retains_encoding_errors(self):
        text = ''.join(map(chr, range(32))) + '雪é🙂"\\'
        shared = [-0.0, 1e200, 5e-324, -2**63, 2**63 - 1, True, False, None, text]
        value = {text: [0, shared], 'a': shared}
        size = len(canonical(value))
        self.assertEqual(_bytes(value), size)
        if _projection_kernels() is not None:
            self.assertEqual(json_utf8_size(value), size)

        class StringSubclass(str):
            pass

        for unusual in (2**100, {"long": '雪' * 32769}, {"tuple": (1, 2)}, {StringSubclass('key'): 1}):
            self.assertIsNone(json_utf8_size(unusual))
            self.assertEqual(_bytes(unusual), len(canonical(unusual)))
        for invalid, error in (({'text': '\ud800'}, UnicodeEncodeError), ({'n': float('inf')}, ValueError),
                               ({'a': 1, 2: 3}, TypeError)):
            self.assertIsNone(json_utf8_size(invalid))
            with self.assertRaises(error):
                _bytes(invalid)
        self.assertEqual(_bytes(value), size)

    def test_owned_projection_detaches_each_cell_and_matches_canonical_encoding(self):
        cells=[{'x':-2,'z':1,'ground':{'material':'original'},'wall':None,'bed':None},
               {'x':-1,'z':1,'ground':{'material':'original'},'wall':None,'bed':'yellow'}]
        projection={'visible_cells':cells,'other':{'signed_zero':-0.0}}
        encoded=encode_projection_cells(cells)
        if _projection_kernels() is not None:self.assertEqual(encoded,canonical(cells))
        detached=copy_l2_projection(projection)
        self.assertEqual(canonical(detached),canonical(projection))
        detached['visible_cells'][0]['ground']['material']='changed'
        self.assertEqual(detached['visible_cells'][1]['ground']['material'],'original')
        self.assertEqual(cells[0]['ground']['material'],'original')
        cells[0]['wall']={'material':'wool','reference':'red-r0000000000000001'}
        cells[1]['ground']={'material':'end_stone','reference':None}
        if _projection_kernels() is not None:
            self.assertEqual(encode_projection_cells(cells), canonical(cells))
        cells[0]['wall']['reference'] = 'test"\\escaping'
        self.assertIsNone(encode_projection_cells(cells))

    def test_visible_routes_keep_neighbor_order_ties_and_unknown_cells(self):
        cells=[{'x':x,'z':z,'ground':{'material':'original'},'wall':None,'bed':None}
               for x,z in ((0,0),(0,-1),(1,0),(1,-1),(2,-1),(2,0),(-4,0))]
        observation={'visible_cells':cells}
        for start,target in (((0,0),(2.5,-0.5)),((0,0),(2.0,0.0)),((0,0),(-4.5,0.5)),
                             ((-1,0),(0.5,0.5)),((0,0),(2.4,0.5))):
            with self.subTest(start=start,target=target):
                position=dict(zip(('x','z'),start))
                with patch.object(l2_scripts,'visible_route',return_value=(False,None)):
                    expected=l2_scripts._visible_route(observation,position,target)
                self.assertEqual(l2_scripts._visible_route(observation,position,target),expected)
        if _projection_kernels() is not None:
            self.assertEqual(visible_route(cells,(0,0),(2.5,-0.5)),(True,(0,-1)))
            self.assertEqual(visible_route(cells,(0,0),(2.4,0.5)),(False,None))


if __name__ == '__main__':
    unittest.main()
