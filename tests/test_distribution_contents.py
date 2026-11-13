"""A source archive retains the L2 examples and test dependencies it documents."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def has_build_cli():
    # A generated build/ directory is also an importable namespace package,
    # but it does not provide the `python -m build` entry point.
    try:
        return importlib.util.find_spec('build.__main__') is not None
    except ModuleNotFoundError:
        return False


HAS_BUILD = has_build_cli()


class FileChecksTests(unittest.TestCase):
    def test_generated_artifacts_do_not_override_source_link_checks(self):
        spec = importlib.util.spec_from_file_location('project_file_check', ROOT / 'scripts' / 'check.py')
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        with tempfile.TemporaryDirectory(prefix='bedwars-links-') as directory:
            root = Path(directory)
            for name in ('src', 'scripts', 'docs', 'artifacts/generated'):
                (root / name).mkdir(parents=True)
            for name in ('README.md', 'CONTRIBUTING.md', 'bedwars_sim_research_resources.md',
                         'artifacts/README.md'):
                (root / name).write_text('# Fixture\n', encoding='utf-8')
            (root / 'pyproject.toml').write_text('[project]\nname="fixture"\n', encoding='utf-8')
            (root / 'artifacts/generated/incomplete.md').write_text('[missing](no.md)\n', encoding='utf-8')
            with patch.object(check, 'ROOT', root):
                check.check_files()
                (root / 'docs/broken.md').write_text('[missing](no.md)\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'Broken link'):
                    check.check_files()
                (root / 'docs/broken.md').unlink()
                (root / 'artifacts/README.md').write_text('[missing](no.md)\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'Broken link'):
                    check.check_files()


@unittest.skipUnless(HAS_BUILD, 'The build tool is an optional development dependency')
class SourceDistributionTests(unittest.TestCase):
    def test_built_sdist_contains_reproducible_examples_and_no_artifacts(self):
        with tempfile.TemporaryDirectory(prefix='bedwars-sdist-') as directory:
            subprocess.run([sys.executable, '-m', 'build', '--sdist', '--no-isolation', '--outdir', directory],
                           cwd=ROOT, check=True, capture_output=True, text=True, timeout=120)
            archives = list(Path(directory).glob('*.tar.gz'))
            self.assertEqual(len(archives), 1)
            with tarfile.open(archives[0]) as source:
                names = {entry.name.split('/', 1)[1] for entry in source.getmembers()
                         if entry.isfile() and '/' in entry.name}
            required = {'Makefile', 'CONTRIBUTING.md', 'scripts/check.py',
                        'examples/l2-joint-controlled.py', 'examples/l2-standard-trial.py',
                        'examples/l2-standard-matrix.py', 'examples/l2-standard-matrix-report.py',
                        'examples/l2-standard-matrix-recover.py',
                        'examples/l2-matrix-budget.py', 'tests/test_l2_matrix_budget.py',
                        'tests/test_l2_state_json_validation.py',
                        'examples/l2-builder-purchase-probe.py', 'tests/test_l2_builder_purchase_probe.py',
                        'examples/l2-builder-life-demo.py',
                        'examples/l2-bed-approach-probe.py', 'tests/test_l2_bed_approach_probe.py',
                        'examples/l2-bed-approach-window.py', 'tests/test_l2_bed_approach_window.py',
                        'tests/l2_s3_fixture.py', 'tests/viewer-smoke.cjs', 'tests/README.md',
                        'docs/l2/team-generator-presets.md', 'docs/l2/bed-approach-analysis.md',
                        'schemas/team-state-v1.schema.json',
                        'reports/2026-10-25-hypixel-bedwars-rules.md'}
            self.assertFalse(required - names, sorted(required - names))
            self.assertFalse(any(name.startswith('artifacts/') or '__pycache__/' in name or
                                 name.endswith(('.pyc', '.pyo')) for name in names))


if __name__ == '__main__':
    unittest.main()
