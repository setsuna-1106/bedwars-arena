"""The matrix coverage report must not inflate repeated cases into evidence."""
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


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('l2_coverage_under_test', ROOT / 'examples/l2-matrix-coverage-report.py')
coverage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(coverage)


def row(case, sequence, *, winner=None):
    outcome = 'elimination' if winner else 'mutual_elimination'
    result = {'kind': 'win' if winner else 'draw', 'winner_team_id': winner, 'reason': outcome}
    return {'case': case['name'], 'seed': case['seed'], 'focus_team': case['focus_team'],
            'seat_rotation': case['seat_rotation'], 'outcome': outcome,
            'game': {'failure': None, 'truncated': False, 'result': result},
            'attributed_beds': [], 'policy_faults': 0, 'replacement_packets': 0,
            'schedule_fault': False, 'input_sequence_comparable': True,
            'input_sequence_sha256': sequence}


class MatrixCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions = load_l2_definitions()
        cls.plan = coverage.matrix.make_plan([53, 71], coverage.matrix.DRIVER.read_bytes())

    def test_coverage_keeps_case_outcomes_even_when_recorded_inputs_match(self):
        first, other_seed = self.plan['cases'][0], self.plan['cases'][12]
        rows = [row(first, 'a' * 64, winner='blue'), row(other_seed, 'a' * 64)]
        audit = coverage.audit_report.summarize(self.plan, rows)
        result = coverage.summarize_coverage(self.plan, audit, self.definitions)
        self.assertEqual((result['expected_cases'], result['audited_cases'], result['complete']), (24, 2, False))
        self.assertFalse(result['matrix_target_met'])
        self.assertEqual(len(result['role_assignment_groups']), 9)
        baseline = next(group for group in result['role_assignment_groups'] if first['name'] in group['planned_cases'])
        self.assertEqual((len(baseline['planned_cases']), len(baseline['audited_cases'])), (8, 2))
        self.assertEqual(len(result['input_sequence_groups']), 1)
        group = result['input_sequence_groups'][0]
        self.assertEqual(group['seeds'], [53, 71])
        self.assertEqual([item['outcome'] for item in group['outcomes']], ['elimination', 'mutual_elimination'])
        self.assertEqual([item['winner'] for item in group['outcomes']], ['blue', None])
        blue = next(item for item in result['winners_by_team'] if item['team_id'] == 'blue')
        self.assertEqual((blue['wins'], blue['win_input_groups']), (1, 1))
        self.assertFalse(result['player_order_varied_in_plan'])
        self.assertEqual(result['scenario_player_order'][0]['player_id'], 'red_1')
        self.assertEqual(result['scenario_player_order'][-1]['player_id'], 'yellow_3')

    def test_uncomparable_inputs_are_not_grouped(self):
        item = row(self.plan['cases'][0], 'b' * 64, winner='yellow')
        item['input_sequence_comparable'] = False
        audit = coverage.audit_report.summarize(self.plan, [item])
        result = coverage.summarize_coverage(self.plan, audit, self.definitions)
        self.assertEqual(result['input_sequence_groups'], [])
        self.assertEqual(result['uncomparable_input_cases'], [item['case']])
        yellow = next(value for value in result['winners_by_team'] if value['team_id'] == 'yellow')
        self.assertEqual((yellow['wins'], yellow['win_input_groups']), (1, 0))

    def test_inconsistent_audit_case_configuration_and_outcome_are_rejected(self):
        item = row(self.plan['cases'][0], 'a' * 64, winner='blue')
        audit = coverage.audit_report.summarize(self.plan, [item])
        altered = deepcopy(audit)
        altered['outcomes'] = {'game_end': 1}
        with self.assertRaisesRegex(ValueError, 'totals'):
            coverage.summarize_coverage(self.plan, altered, self.definitions)
        altered_row = deepcopy(item)
        altered_row['seed'] = 71
        altered = coverage.audit_report.summarize(self.plan, [altered_row])
        with self.assertRaisesRegex(ValueError, 'configuration'):
            coverage.summarize_coverage(self.plan, altered, self.definitions)
        altered_row = deepcopy(item)
        altered_row['game']['result']['winner_team_id'] = 'unknown'
        altered = coverage.audit_report.summarize(self.plan, [altered_row])
        with self.assertRaisesRegex(ValueError, 'team result'):
            coverage.summarize_coverage(self.plan, altered, self.definitions)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            coverage.audit_report.summarize(self.plan, [item, item])

    def test_output_requires_a_matching_audit_hash_and_is_never_overwritten(self):
        with tempfile.TemporaryDirectory(prefix='l2-matrix-coverage-') as directory:
            root = Path(directory)
            plan_dir = root / 'plan'
            plan = coverage.matrix.prepare(plan_dir, [53, 71])
            audit = coverage.audit_report.summarize(plan, [row(plan['cases'][0], 'c' * 64)])
            audit_path = root / 'audit.json'
            audit_path.write_text(json.dumps(audit), encoding='utf-8')
            output = root / 'report.json'
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                coverage.main([str(plan_dir), str(audit_path), '--audit-sha256', '0' * 64, '--output', str(output)])
            self.assertFalse(output.exists())
            digest = sha256(audit_path.read_bytes()).hexdigest()
            self.assertEqual(coverage.main([str(plan_dir), str(audit_path), '--audit-sha256', digest,
                                            '--output', str(output)]), 0)
            before = output.read_bytes()
            self.assertEqual(json.loads(before)['source']['audit_sha256'], digest)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                coverage.main([str(plan_dir), str(audit_path), '--audit-sha256', digest, '--output', str(output)])
            self.assertEqual(output.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
