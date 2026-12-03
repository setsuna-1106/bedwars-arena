"""The sparse snapshot encoder preserves canonical bytes after ledger edits."""
from hashlib import sha256
import unittest

from bedwars_arena.core._l2_data_native import owned_json_object_changes, owned_projection_batch_encoder, owned_snapshot_encoder, owned_visible_object_encoder
from bedwars_arena.replay.record import canonical
from bedwars_arena.runner.l2_match import (_PROJECTION_FIELDS, _SnapshotEncoding, _VisibleCellEncoding,
                                          _projection_hashes)


class L2SnapshotEncodingTests(unittest.TestCase):
    def test_cached_ledger_uses_canonical_order_and_exact_updates(self):
        def python_changes(current, previous):
            if previous.keys() - current.keys():
                return None
            return {key: value for key, value in current.items() if value is not previous.get(key)}

        compare = owned_json_object_changes() or python_changes
        encoder = _SnapshotEncoding()
        rows = {f'round-{index:03}': index for index in range(32)}
        appended = {**rows, 'round-040': 40, 'round-037': 37}
        inserted = {**appended, 'round-035': 35}
        replaced = {**inserted, 'round-000': -0.0}
        deleted = {key: value for key, value in replaced.items() if key != 'round-040'}
        swapped = {**deleted, 'round-061': 61}
        del swapped['round-001']
        for history in (rows, appended, inserted, replaced, deleted, swapped, swapped.copy()):
            with self.subTest(history=tuple(history)[-3:]):
                view = {'world': {'state': {'execution': {'round_history': history}}}}
                expected = canonical(view)
                self.assertEqual(encoder._encode(view, compare),
                                 (len(expected), sha256(expected).hexdigest()))

    def test_owned_projection_reuses_cells_without_changing_hash_order(self):
        encoder = _VisibleCellEncoding()
        previous = {}
        cell = {'bed': None, 'ground': {'material': 'original'}, 'wall': None, 'x': -1, 'z': 2}
        other = {**cell, 'z': 1, 'wall': {'material': 'wool', 'reference': '雪\\'}}
        fields = dict.fromkeys(_PROJECTION_FIELDS)
        fields.update(rules={'near': -0.0}, visible_cells=[cell,other], observed_tick=0,
                      action_mask={'turn':True}, team_id='red')
        for row in (fields,
                    {**fields,'visible_cells':[other,cell,other],'observed_tick':1,'action_mask':{'turn':True}},
                    {**fields,'visible_cells':[{**other,'wall':None},cell],'observed_tick':2,'action_mask':{'turn':False}},
                    {}):
            projections = {'red_1':row,'red_2':{**row}}
            expected = {pid:sha256(canonical(value)).hexdigest() for pid,value in projections.items()}
            self.assertEqual(_projection_hashes(projections,previous,cells_encoding=encoder),expected)

    def test_visible_object_native_encoding_preserves_numbers_and_fallback(self):
        encode = owned_visible_object_encoder()
        if encode is None:
            self.skipTest('requires native visible object encoder')
        rows = [
            {'kind':'arrow','reference':'visible-1','position':{'x':-0.0,'z':0.3125},
             'velocity':{'x':-2.5,'z':1e-132}},
            {'kind':'ground_item','reference':'visible-2','position':{'x':1,'z':0.5},
             'item':'wool','quantity':12},
            {'kind':'tnt','reference':'visible-3','position':{'x':0.0,'z':-0.5}},
        ]
        self.assertEqual(encode(rows),canonical(rows))
        escaped = rows + [{**rows[-1],'reference':'雪"'}]
        self.assertIsNone(encode(escaped))
        observations = {'red_1':dict.fromkeys(_PROJECTION_FIELDS) |
                         {'visible_objects':escaped,'visible_cells':[]}}
        hashes = _projection_hashes(observations,{},cells_encoding=_VisibleCellEncoding(),
                                    encode_objects=encode)
        self.assertEqual(hashes['red_1'],sha256(canonical(observations['red_1'])).hexdigest())

    def test_native_snapshot_bytes_match_canonical_after_fallback_and_row_edits(self):
        encode = owned_snapshot_encoder()
        if encode is None:
            self.skipTest('requires native snapshots')
        entities = {f'e{key:02}':{'x':key,'z':-0.0,'label':'雪🦀\n"\\'} for key in range(40)}
        tasks = [{'id':str(key),'payload':{'z':5e-324}} for key in range(32)]
        view = {'world':{'state':{'entities':entities,'execution':{'pending_tasks':tasks}}}}
        edited_entities = {key:value for key,value in entities.items() if key!='e02'}
        edited_entities['e20'] = {'x':-(2**63),'z':1e+100}
        edited_entities['é'] = {'\x00':None,'\t':False}
        edited={'world':{'state':{'entities':edited_entities,
                                 'execution':{'pending_tasks':[tasks[-1],*tasks[:-2]]}}}}
        for snapshot in (view,edited,view,{'scalar':[-0.0,2**63-1,True,'\b\f\r']}):
            exact = canonical(snapshot)
            self.assertIsNone(encode(snapshot,len(exact)-1))
            self.assertEqual(encode(snapshot,len(exact)),exact)
            self.assertIsNone(encode({'unsupported':'\ud800'},100))
            self.assertEqual(encode(snapshot,len(exact)),exact)

    def test_native_snapshot_ledger_suffix_and_reordered_insertion(self):
        encode = owned_snapshot_encoder()
        if encode is None:
            self.skipTest('requires native snapshots')
        before = {f'i{index:016x}':f'canonical message {index}' for index in range(40)}
        after = {**before,'i000000000000004b':'insert-then-sort','i000000000000004a':'earlier-tail'}
        reordered = {**after,'i0000000000000001':'replace-before-tail'}
        inserted = {'i0000000000000000a':False,**reordered}
        for ledger in (before,after,after.copy(),reordered,inserted,before):
            snapshot={'world':{'state':{'execution':{'seen_messages':ledger}}}}
            self.assertEqual(encode(snapshot,32_000),canonical(snapshot))

    def test_native_projection_batch_keeps_roster_order_and_shared_cell_bytes(self):
        encode = owned_projection_batch_encoder()
        if encode is None:
            self.skipTest('requires native projection batching')
        cells = [{'x':x,'z':-0.0,'bed':None} for x in range(32)]
        first = {'red_2':{'visible_cells':cells,'own_team':{'reference':'雪'}},
                 'red_1':{'visible_cells':cells,'own_team':None}}
        edited = {pid:{**value,'visible_cells':[*cells[1:],{'x':34,'z':-2.5}]}
                  for pid,value in reversed(tuple(first.items()))}
        for frame in (first, edited, first):
            expected = [canonical(projection) for projection in frame.values()]
            self.assertIsNone(encode(frame,max(map(len,expected))-1))
            self.assertEqual(encode(frame,max(map(len,expected))),expected)
            self.assertIsNone(encode({'bad':{'surrogate':'\ud800'}},1_000))

    def test_snapshot_collection_and_queue_deltas_keep_exact_bytes(self):
        compare = owned_json_object_changes()
        if compare is None:
            self.skipTest('requires native row preflight')
        encoder = _SnapshotEncoding()
        rows = {f'e{key:02}':{'x':key,'z':0.0} for key in range(40)}
        queued = [{'id':f't{key:02}','payload':{'x':key,'z':0.0}} for key in range(40)]
        for state in (
            {'entities': rows,'execution':{'pending_tasks': queued,'action_outcomes':{'red_1':queued}}},
            {'entities': {key:value for key,value in rows.items() if key!='e01'},
             'execution':{'pending_tasks':queued[1:],'action_outcomes':{'red_1':queued[1:]}}},
            {'entities': {**rows,'e02':{'x':2,'z':-0.0}},
             'execution':{'pending_tasks':[queued[0],*queued[:-1]],
                          'action_outcomes':{'red_1':[*queued,{'id':'雪','payload':{'z':-0.0}}]}}},
        ):
            view={'world':{'state':state}}
            expected=canonical(view)
            self.assertEqual(encoder._encode(view,compare),(len(expected),sha256(expected).hexdigest()))


if __name__ == '__main__':
    unittest.main()
