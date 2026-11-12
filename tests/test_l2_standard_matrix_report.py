"""Audit actual short records, outcome categories and repeated input sequences."""
from copy import deepcopy
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples' / 'l2-standard-matrix-report.py'
SPEC = importlib.util.spec_from_file_location('l2_standard_matrix_report', SCRIPT)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)
RECOVERY_SPEC = importlib.util.spec_from_file_location(
    'l2_standard_matrix_recover', ROOT / 'examples' / 'l2-standard-matrix-recover.py')
recovery = importlib.util.module_from_spec(RECOVERY_SPEC)
RECOVERY_SPEC.loader.exec_module(recovery)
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

    def test_actual_replacement_packets_are_counted_separately(self):
        spec = importlib.util.spec_from_file_location('l2_matrix_trial_fallback', audit.matrix.DRIVER)
        driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(driver)
        factory = driver.make_l2_script_policies

        def broken_policies(*args, **kwargs):
            policies = factory(*args, **kwargs)
            policies['red_1'].act = lambda obs: [{'request_id': 'bad', 'kind': 'turn',
                                                   'payload': {'x': object(), 'z': 0}}]
            return policies

        with tempfile.TemporaryDirectory(prefix='l2-audit-fallback-') as directory:
            root = Path(directory)
            plan = deepcopy(self.plan)
            plan.update(episode_limit_ticks=3, snapshot_every=2, checkpoint_every=1, progress_every=1)
            output = root / 'record'
            argv = [str(audit.matrix.DRIVER), '--limits', str(FORMAL), '--output', str(output),
                    '--seed', '53', '--focus-team', 'blue', '--seat-rotation', '1', '--episode-limit', '3',
                    '--snapshot-every', '2', '--checkpoint-every', '1', '--progress-every', '1']
            with patch.object(driver, 'make_l2_script_policies', side_effect=broken_policies), \
                    patch.object(sys, 'argv', argv), redirect_stdout(io.StringIO()):
                self.assertEqual(driver.main(), 0)
            report = audit.audit_case(plan, self.case, output, full_replay=True)
            self.assertEqual((report['policy_decision_faults'], report['replacement_packets']), (3, 3))
            self.assertFalse(report['input_sequence_comparable'])

    def test_interrupted_finalization_can_replay_without_overwriting_original(self):
        with tempfile.TemporaryDirectory(prefix='l2-audit-recover-') as directory:
            plan, output = self.short_record(Path(directory))
            summary_path = output / 'summary.json'
            original_summary = summary_path.read_bytes()
            original = json.loads(original_summary)
            trace_path = output / 'trace' / 'trace.json'
            original_trace = audit.file_sha256(trace_path)
            # The existing driver summary is left intact even if this operation
            # is used to independently recover an interrupted replay.
            with redirect_stdout(io.StringIO()):
                result = recovery.recover(plan, self.case, output, progress_every=1)
            recovered = json.loads((output / 'recovered-summary.json').read_text())
            self.assertEqual(summary_path.read_bytes(), original_summary)
            self.assertEqual(audit.file_sha256(trace_path), original_trace)
            self.assertEqual(recovered['replay'], original['replay'])
            self.assertEqual(recovered['game'], original['game'])
            self.assertEqual(recovered['events'], original['events'])
            self.assertEqual(result['outcome'], 'truncated')
            self.assertEqual(result['verification'], 'recovered-replay-and-hash')
            with self.assertRaises(FileExistsError):
                recovery.recover(plan, self.case, output)
            # A recovered record is opt-in and can be aggregated without a
            # driver's completed summary being present.
            summary_path.unlink()
            with patch.object(audit.matrix, 'validated_plan', return_value=plan), redirect_stdout(io.StringIO()) as text:
                self.assertEqual(audit.main(['unused-plan', '--recovered-record',
                                             f'{self.case["name"]}={output}']), 0)
            aggregate = json.loads(text.getvalue())
            self.assertEqual(aggregate['audited_cases'], 1)
            self.assertFalse(aggregate['matrix_target_met'])
            self.assertEqual(aggregate['cases'][0]['verification'], 'recovered-replay-and-hash')

    def test_recovery_rejects_wrong_case_changed_and_invalid_traces(self):
        with tempfile.TemporaryDirectory(prefix='l2-audit-recover-guard-') as directory:
            plan, output = self.short_record(Path(directory))
            wrong = next(case for case in plan['cases'] if case['name'] == 's53-blue-r2')
            with patch.object(recovery, 'verify_trace', side_effect=AssertionError('unexpected replay')):
                with self.assertRaisesRegex(ValueError, 'metadata'):
                    recovery.recover(plan, wrong, output)
            trace_path = output / 'trace' / 'trace.json'
            original = trace_path.read_bytes()
            real_verify = recovery.verify_trace

            def change_after_replay(*args, **kwargs):
                result = real_verify(*args, **kwargs)
                trace_path.write_bytes(original + b' ')
                return result

            with patch.object(recovery, 'verify_trace', side_effect=change_after_replay), \
                    redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'changed during'):
                recovery.recover(plan, self.case, output)
            self.assertFalse((output / 'recovered-summary.json').exists())
            bad = json.loads(original)
            bad['frames'][0]['match_sha256'] = '0' * 64
            trace_path.write_text(json.dumps(bad), encoding='utf-8')
            with redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
                recovery.recover(plan, self.case, output)
            self.assertFalse((output / 'recovered-summary.json').exists())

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
                         'attributed_beds': [], 'policy_faults': 0, 'replacement_packets': 0, 'schedule_fault': False,
                         'input_sequence_sha256': 'same', 'input_sequence_comparable': True})
        rows[0]['attributed_beds'] = [{'player_id': 'red_1'}]
        rows[1]['outcome'] = 'elimination'
        rows[1]['game']['result'] = {'kind': 'win'}
        partial = audit.summarize(self.plan, rows[:-1])
        self.assertTrue(partial['behavior_targets_observed'])
        self.assertFalse(partial['matrix_target_met'])
        complete = audit.summarize(self.plan, rows)
        self.assertEqual(complete['schema_version'], 2)
        self.assertTrue(complete['matrix_target_met'])
        self.assertEqual(len(complete['input_sequence_groups'][0]['cases']), 24)
        rows[4]['replacement_packets'] = 1
        replacement_only = audit.summarize(self.plan, rows)
        self.assertEqual(replacement_only['replacement_packets'], 1)
        self.assertEqual(replacement_only['replacement_cases'], [rows[4]['case']])
        self.assertEqual(replacement_only['policy_faults'], 0)
        self.assertFalse(replacement_only['matrix_target_met'])
        rows[4]['replacement_packets'] = 0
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
