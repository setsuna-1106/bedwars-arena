"""Budget reporting distinguishes settled, reserved and unknown in-flight time."""
from contextlib import redirect_stderr
from copy import deepcopy
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from test_l2_matrix_coverage_report import row


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('l2_budget_report_under_test', ROOT / 'examples/l2-matrix-budget-report.py')
report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(report)


class MatrixBudgetReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions = load_l2_definitions()
        cls.plan = report.coverage.matrix.make_plan([53, 71], report.coverage.matrix.DRIVER.read_bytes())

    def setUp(self):
        first, second = self.plan['cases'][:2]
        self.audit = report.coverage.audit_report.summarize(self.plan, [row(first, 'a' * 64)])
        self.ledger = {'kind': 'bedwars-l2-matrix-wall-budget', 'schema_version': 1,
                       'budget_seconds': 100, 'consumed_seconds': 60,
                       'attempts': [
                           {'operation': {'case': first['name'], 'kind': 'case'},
                            'reason': 'host_shutdown_upper_bound', 'elapsed_seconds': 20},
                           {'operation': {'case': second['name'], 'kind': 'recover'},
                            'reason': 'completed', 'elapsed_seconds': 40}],
                       'in_flight': {'kind': 'parallel_reservations_v1', 'reservations': [
                           {'case': first['name'], 'reserved_seconds': 10},
                           {'case': second['name'], 'reserved_seconds': 20}]}}

    def summarize(self):
        return report.summarize_budget(self.plan, self.ledger, self.audit, self.definitions)

    def test_settled_attempts_and_reservations_are_distinct(self):
        result = self.summarize()
        self.assertEqual((result['settled_seconds'], result['settled_attempt_seconds']), (60, 60))
        self.assertEqual((result['remaining_before_in_flight_seconds'], result['reserved_seconds'],
                          result['unreserved_seconds']), (40, 30, 10))
        self.assertEqual(result['by_reason']['host_shutdown_upper_bound'], {'attempts': 1, 'seconds': 20})
        self.assertEqual(result['cases'][0]['settled_seconds'], 20)
        self.assertTrue(result['cases'][0]['audited_in_snapshot'])
        self.assertFalse(result['cases'][1]['audited_in_snapshot'])
        self.assertTrue(result['cases'][1]['has_parallel_reservation'])

    def test_unattributed_settled_amount_and_budget_overrun_are_visible(self):
        self.ledger['consumed_seconds'] = 105
        result = self.summarize()
        self.assertEqual(result['settled_unattributed_seconds'], 45)
        self.assertEqual(result['budget_overrun_seconds'], 5)
        self.assertEqual(result['reservation_shortfall_seconds'], 30)
        self.assertEqual(result['unreserved_seconds'], 0)

    def test_single_in_flight_does_not_imply_zero_reservation(self):
        self.ledger['in_flight'] = {'operation': {'case': self.plan['cases'][0]['name']}}
        result = self.summarize()
        self.assertEqual(result['in_flight_kind'], 'single_or_other_in_flight')
        self.assertIsNone(result['reserved_seconds'])
        self.assertIsNone(result['unreserved_seconds'])

    def test_invalid_attempts_and_duplicate_reservations_are_rejected(self):
        cases = (
            ('over-counted', lambda value: value.update(consumed_seconds=59)),
            ('negative', lambda value: value['attempts'][0].update(elapsed_seconds=-1)),
            ('overflow', lambda value: value['attempts'][0].update(elapsed_seconds=10**1000)),
            ('unknown', lambda value: value['attempts'][0]['operation'].update(case='unknown')),
            ('duplicate', lambda value: value['in_flight']['reservations'].append(
                dict(value['in_flight']['reservations'][0]))),
        )
        for name, mutate in cases:
            ledger = deepcopy(self.ledger)
            mutate(ledger)
            with self.subTest(name=name), self.assertRaises(ValueError):
                report.summarize_budget(self.plan, ledger, self.audit, self.definitions)

    def test_cli_pins_ledger_and_audit_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory(prefix='l2-budget-report-') as directory:
            root = Path(directory)
            plan_dir = root / 'plan'
            plan = report.coverage.matrix.prepare(plan_dir, [53, 71])
            ledger = deepcopy(self.ledger)
            ledger['plan_sha256'] = sha256((plan_dir / 'matrix-plan.json').read_bytes()).hexdigest()
            audit = report.coverage.audit_report.summarize(plan, [row(plan['cases'][0], 'a' * 64)])
            ledger_path, audit_path, output = (root / name for name in ('ledger.json', 'audit.json', 'report.json'))
            ledger_path.write_text(json.dumps(ledger), encoding='utf-8')
            audit_path.write_text(json.dumps(audit), encoding='utf-8')
            ledger_hash, audit_hash = (sha256(path.read_bytes()).hexdigest() for path in (ledger_path, audit_path))
            args = [str(plan_dir), str(ledger_path), str(audit_path), '--ledger-sha256', ledger_hash,
                    '--audit-sha256', audit_hash, '--output', str(output)]
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                report.main([*args[:-1], str(output), '--audit-sha256', '0' * 64])
            self.assertFalse(output.exists())
            self.assertEqual(report.main(args), 0)
            before = output.read_bytes()
            self.assertEqual(json.loads(before)['source']['ledger_sha256'], ledger_hash)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                report.main(args)
            self.assertEqual(output.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
