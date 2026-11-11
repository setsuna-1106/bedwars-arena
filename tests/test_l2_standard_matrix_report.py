"""Audit actual short records, outcome categories and repeated input sequences."""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples' / 'l2-standard-matrix-report.py'
SPEC = importlib.util.spec_from_file_location('l2_standard_matrix_report', SCRIPT)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)
FORMAL = ROOT / 'src' / 'bedwars_arena' / 'data' / 'l2' / 'execution-limits-standard-v1.json'


class L2StandardMatrixReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = audit.matrix.make_plan((53, 71), audit.matrix.DRIVER.read_bytes())
        cls.case = next(case for case in cls.plan['cases'] if case['name'] == 's53-blue-r1')

    def short_record(self, root):
        plan = deepcopy(self.plan)
        # The public plan validator only accepts the standard 20000-tick plan;
        # this internal fixture exercises the same audit on a three-tick record.
        plan.update(episode_limit_ticks=3, snapshot_every=2, checkpoint_every=1, progress_every=1)
        output = root / 'record'
        command = [sys.executable, str(audit.matrix.DRIVER), '--limits', str(FORMAL), '--output', str(output),
                   '--seed', '53', '--focus-team', 'blue', '--seat-rotation', '1', '--episode-limit', '3',
                   '--snapshot-every', '2', '--checkpoint-every', '1', '--progress-every', '1']
        result = subprocess.run(command, cwd=root, env={**os.environ, 'OPENBLAS_NUM_THREADS': '1'},
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        return plan, output

    def test_real_short_record_is_audited_and_independently_replayed(self):
        with tempfile.TemporaryDirectory(prefix='l2-audit-') as directory:
            plan, output = self.short_record(Path(directory))
            result = audit.audit_case(plan, self.case, output, full_replay=True)
            self.assertEqual(result['outcome'], 'truncated')
            self.assertEqual(result['game']['tick'], 3)
            self.assertEqual(result['verification'], 'independent-full-replay')
            self.assertTrue(result['input_sequence_comparable'])
            self.assertEqual(result['policy_faults'], 0)
            self.assertEqual(result['attributed_beds'], [])
            fast = audit.audit_case(plan, self.case, output)
            self.assertEqual(fast['trace_sha256'], result['trace_sha256'])
            self.assertEqual(fast['verification'], 'driver-replay-and-hash')
            # Diagnostics are not part of replayed actions, but they must still
            # prevent a fault-free matrix result and be counted separately.
            trace_path = output / 'trace' / 'trace.json'
            trace = json.loads(trace_path.read_text())
            trace['startup_errors'] = {'red_1': {'reason': 'startup_error', 'detail': 'test error'}}
            trace['end_errors'] = [{'player_id': 'blue_1', 'error': 'test error'}]
            trace_path.write_text(json.dumps(trace, ensure_ascii=False, sort_keys=True, separators=(',', ':')),
                                  encoding='utf-8')
            summary_path = output / 'summary.json'
            summary = json.loads(summary_path.read_text())
            summary['trace_sha256'] = audit.file_sha256(trace_path)
            summary_path.write_text(json.dumps(summary), encoding='utf-8')
            diagnostics = audit.audit_case(plan, self.case, output, full_replay=True)
            self.assertEqual((diagnostics['policy_startup_errors'], diagnostics['policy_end_errors'],
                              diagnostics['policy_faults']), (1, 1, 2))

    def test_tampering_and_wrong_case_are_rejected(self):
        with tempfile.TemporaryDirectory(prefix='l2-audit-') as directory:
            plan, output = self.short_record(Path(directory))
            path = output / 'trace' / 'trace.json'
            original = path.read_bytes()
            path.write_bytes(original + b' ')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                audit.audit_case(plan, self.case, output)
            path.write_bytes(original)
            wrong = next(case for case in plan['cases'] if case['name'] == 's53-blue-r2')
            with self.assertRaisesRegex(ValueError, 'metadata'):
                audit.audit_case(plan, wrong, output)
            summary_path = output / 'summary.json'
            summary = json.loads(summary_path.read_text())
            del summary['trace_sha256']
            summary_path.write_text(json.dumps(summary), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'full-replay'):
                audit.audit_case(plan, self.case, output)
            self.assertEqual(audit.audit_case(plan, self.case, output, full_replay=True)['game']['tick'], 3)

    def test_sequence_groups_remove_only_match_id(self):
        def trace(match_id):
            packet = {'match_id': match_id, 'player_id': 'red_1', 'requests': [
                {'request_id': 'one', 'kind': 'move', 'payload': {'x': 1, 'z': 0}}]}
            return {'rounds': [{'observed_tick': 0, 'round_id': 'round-0',
                                'batch': [{'json': json.dumps(packet)}], 'replacements': []}]}
        first, second = trace('match-1'), trace('match-2')
        self.assertEqual(audit.input_sequence_sha256(first), audit.input_sequence_sha256(second))
        packet = json.loads(second['rounds'][0]['batch'][0]['json'])
        packet['requests'][0]['payload']['x'] = -1
        second['rounds'][0]['batch'][0]['json'] = json.dumps(packet)
        self.assertNotEqual(audit.input_sequence_sha256(first), audit.input_sequence_sha256(second))

    def test_complete_targets_faults_and_uncomparable_records_are_distinct(self):
        rows = []
        for case in self.plan['cases']:
            rows.append({'case': case['name'], 'outcome': 'game_end',
                         'game': {'result': {'kind': 'draw'}, 'failure': None, 'truncated': False},
                         'attributed_beds': [], 'policy_faults': 0, 'schedule_fault': False,
                         'input_sequence_sha256': 'same', 'input_sequence_comparable': True})
        rows[0]['attributed_beds'] = [{'player_id': 'red_1'}]
        rows[1]['outcome'] = 'elimination'
        rows[1]['game']['result'] = {'kind': 'win'}
        partial = audit.summarize(self.plan, rows[:-1])
        self.assertTrue(partial['behavior_targets_observed'])
        self.assertFalse(partial['matrix_target_met'])
        complete = audit.summarize(self.plan, rows)
        self.assertTrue(complete['matrix_target_met'])
        self.assertEqual(len(complete['input_sequence_groups'][0]['cases']), 24)
        rows[2]['game']['failure'] = {'type': 'fault'}
        rows[2]['outcome'] = 'fault'
        rows[3]['input_sequence_comparable'] = False
        faulted = audit.summarize(self.plan, rows)
        self.assertFalse(faulted['matrix_target_met'])
        self.assertEqual(faulted['outcomes']['fault'], 1)
        self.assertEqual(faulted['uncomparable_input_cases'], [rows[3]['case']])
        with self.assertRaises(ValueError):
            audit.summarize(self.plan, rows + [rows[0]])


if __name__ == '__main__':
    unittest.main()
