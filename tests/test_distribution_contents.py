"""A source archive retains the L2 examples and test dependencies it documents."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from sdist_build_fixture import copy_source_tree, source_metadata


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

    def test_clean_checkout_can_explicitly_omit_only_missing_local_evidence(self):
        spec = importlib.util.spec_from_file_location('project_file_check_clean', ROOT / 'scripts' / 'check.py')
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        with tempfile.TemporaryDirectory(prefix='bedwars-clean-links-') as directory:
            root = Path(directory)
            for name in ('src', 'scripts', 'docs', 'artifacts'):
                (root / name).mkdir(parents=True)
            for name in ('README.md', 'CONTRIBUTING.md', 'bedwars_sim_research_resources.md',
                         'artifacts/README.md'):
                (root / name).write_text('# Fixture\n', encoding='utf-8')
            (root / 'pyproject.toml').write_text('[project]\nname="fixture"\n', encoding='utf-8')
            document = root / 'docs/page.md'
            document.write_text('[evidence](../artifacts/run/result.json)\n', encoding='utf-8')
            with patch.object(check, 'ROOT', root):
                with self.assertRaisesRegex(ValueError, 'Broken link'):
                    check.check_files()
                self.assertEqual(check.check_files(without_local_evidence=True), 1)
                document.write_text('[missing](missing.md)\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'Broken link'):
                    check.check_files(without_local_evidence=True)
                document.write_text('# Fixture\n', encoding='utf-8')
                (root / 'artifacts/README.md').write_text('[missing](missing.md)\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'Broken link'):
                    check.check_files(without_local_evidence=True)
                (root / 'artifacts/README.md').unlink()
                document.write_text('[readme](../artifacts/README.md)\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'Broken link'):
                    check.check_files(without_local_evidence=True)


class SourceCopyTests(unittest.TestCase):
    def test_copy_preserves_source_and_omits_generated_metadata(self):
        with tempfile.TemporaryDirectory(prefix='bedwars-copy-') as directory:
            root = Path(directory)
            source = root / 'source'
            package = source / 'src/bedwars_arena'
            metadata = source / 'src/bedwars_arena.egg-info'
            package.mkdir(parents=True); metadata.mkdir()
            original = package / '__init__.py'; original.write_text('original\n')
            (metadata / 'PKG-INFO').write_text('keep this metadata\n')
            before = source_metadata(source)
            copied = copy_source_tree(source, root / 'copy')
            duplicate = copied / 'src/bedwars_arena/__init__.py'
            self.assertFalse(os.path.samefile(original, duplicate))
            self.assertFalse((copied / 'src/bedwars_arena.egg-info').exists())
            duplicate.write_text('changed only in the copy\n')
            self.assertEqual(original.read_text(), 'original\n')
            self.assertEqual(source_metadata(source), before)

    def test_copy_rejects_symlinks_before_running_a_build(self):
        with tempfile.TemporaryDirectory(prefix='bedwars-copy-link-') as directory:
            root = Path(directory); source = root / 'source'
            (source / 'docs').mkdir(parents=True)
            outside = root / 'outside.md'; outside.write_text('untouched\n')
            try:
                (source / 'docs/link.md').symlink_to(outside)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f'Symlinks unavailable: {error}')
            with self.assertRaisesRegex(ValueError, 'symlink'):
                copy_source_tree(source, root / 'copy')
            self.assertEqual(outside.read_text(), 'untouched\n')


@unittest.skipUnless(HAS_BUILD, 'The build tool is an optional development dependency')
class SourceDistributionTests(unittest.TestCase):
    def test_built_sdist_contains_reproducible_examples_and_no_artifacts(self):
        metadata_before = source_metadata(ROOT)
        with tempfile.TemporaryDirectory(prefix='bedwars-sdist-') as directory:
            root = Path(directory)
            checkout = copy_source_tree(ROOT, root / 'checkout')
            dist = root / 'dist'
            subprocess.run([sys.executable, '-m', 'build', '--sdist', '--no-isolation', '--outdir', str(dist)],
                           cwd=checkout, check=True, capture_output=True, text=True, timeout=120)
            archives = list(dist.glob('*.tar.gz'))
            self.assertEqual(len(archives), 1)
            with tarfile.open(archives[0]) as source:
                names = {entry.name.split('/', 1)[1] for entry in source.getmembers()
                         if entry.isfile() and '/' in entry.name}
            required = {'Makefile', 'CONTRIBUTING.md', 'scripts/check.py',
                        'examples/l2-joint-controlled.py', 'examples/l2-standard-trial.py',
                        'examples/l2-standard-matrix.py', 'examples/l2-standard-matrix-report.py',
                        'examples/l2-matrix-coverage-report.py', 'tests/test_l2_matrix_coverage_report.py',
                        'examples/l2-matrix-budget-report.py', 'tests/test_l2_matrix_budget_report.py',
                        'src/bedwars_arena/runner/l2_run.py', 'tests/test_l2_run_entry.py',
                        'tests/test_l2_legacy_replay_bridge.py',
                        'examples/l2-standard-matrix-recover.py',
                        'examples/l2-matrix-budget.py', 'tests/test_l2_matrix_budget.py',
                        'tests/test_l2_state_json_validation.py',
                        'examples/l2-builder-purchase-probe.py', 'tests/test_l2_builder_purchase_probe.py',
                        'examples/l2-builder-life-demo.py',
                        'examples/l2-bed-approach-probe.py', 'tests/test_l2_bed_approach_probe.py',
                        'examples/l2-bed-approach-window.py', 'tests/test_l2_bed_approach_window.py',
                        'tests/l2_s3_fixture.py', 'tests/sdist_build_fixture.py', 'tests/viewer-smoke.cjs', 'tests/README.md',
                        'docs/l2/team-generator-presets.md', 'docs/l2/bed-approach-analysis.md',
                        'schemas/team-state-v1.schema.json',
                        'reports/2026-10-25-hypixel-bedwars-rules.md'}
            self.assertFalse(required - names, sorted(required - names))
            self.assertFalse(any(name.startswith('artifacts/') or '__pycache__/' in name or
                                 name.endswith(('.pyc', '.pyo')) for name in names))
        self.assertEqual(source_metadata(ROOT), metadata_before)


if __name__ == '__main__':
    unittest.main()
