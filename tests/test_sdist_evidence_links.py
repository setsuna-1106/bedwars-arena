"""Exercise source archives without bundling local match evidence."""
from hashlib import sha256
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

from sdist_build_fixture import copy_source_tree, source_metadata


ROOT = Path(__file__).resolve().parents[1]


def has_build_cli():
    try:
        return importlib.util.find_spec('build.__main__') is not None
    except ModuleNotFoundError:
        return False


HAS_SETUPTOOLS = importlib.util.find_spec('setuptools') is not None
HAS_BUILD = has_build_cli()


def load_setup():
    spec = importlib.util.spec_from_file_location('l2_candidate_setup', ROOT / 'setup.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(HAS_SETUPTOOLS, 'setuptools is an optional development dependency')
class ArchiveEvidenceTests(unittest.TestCase):
    def test_only_actual_local_evidence_links_are_rewritten(self):
        setup = load_setup()
        with tempfile.TemporaryDirectory(prefix='l2-archive-links-') as temporary:
            root = Path(temporary)
            document = root / 'docs/l2/page.md'
            text = ('[证据](../../artifacts/run/proof.json)\n'
                    '![截图](../../artifacts/img.png#detail)\n'
                    '[文档](../other.md) [外链](https://example.org/artifacts/file)\n'
                    '`[代码](../../artifacts/keep.json)`\n'
                    '``[双引号代码](../../artifacts/keep2.json)``\n'
                    '```sh\n[示例](../../artifacts/keep3.json)\n```\n'
                    '~~~\n[示例](../../artifacts/keep4.json)\n~~~\n')
            result, count = setup._archive_markdown(text, document, root)
        self.assertEqual(count, 2)
        self.assertIn('证据（本机证据未包含在源码包：`artifacts/run/proof.json`）', result)
        self.assertIn('图片 截图（本机证据未包含在源码包：`artifacts/img.png#detail`）', result)
        self.assertIn('[文档](../other.md)', result)
        self.assertIn('[外链](https://example.org/artifacts/file)', result)
        self.assertIn('`[代码](../../artifacts/keep.json)`', result)
        self.assertIn('``[双引号代码](../../artifacts/keep2.json)``', result)
        self.assertIn('[示例](../../artifacts/keep3.json)', result)
        self.assertIn('[示例](../../artifacts/keep4.json)', result)

    def test_rewriting_a_hardlinked_release_file_does_not_modify_the_source(self):
        setup = load_setup()
        with tempfile.TemporaryDirectory(prefix='l2-archive-hardlink-') as temporary:
            root = Path(temporary)
            source, release = root / 'source.md', root / 'release.md'
            source.write_bytes(b'original\n')
            try:
                os.link(source, release)
            except (OSError, AttributeError) as error:
                self.skipTest(f'Hard links unavailable: {error}')
            setup._replace_atomically(release, b'archive\n')
            self.assertEqual(source.read_bytes(), b'original\n')
            self.assertEqual(release.read_bytes(), b'archive\n')
            self.assertNotEqual(source.stat().st_ino, release.stat().st_ino)

    @unittest.skipUnless(HAS_BUILD, 'The build tool is an optional development dependency')
    def test_sdist_docs_pass_offline_checks_and_wheel_keeps_candidate_code(self):
        watched = [ROOT / 'docs/l2/pc-final-entry-readiness.md',
                   ROOT / 'docs/l2/pc-matrix-execution.md']
        before = {path: sha256(path.read_bytes()).hexdigest() for path in watched}
        metadata_before = source_metadata(ROOT)
        with tempfile.TemporaryDirectory(prefix='l2-archive-full-') as temporary:
            root = Path(temporary)
            working_copy = copy_source_tree(ROOT, root / 'working-copy')
            dist = root / 'dist'
            result = subprocess.run([sys.executable, '-m', 'build', '--sdist', '--no-isolation',
                                     '--outdir', str(dist)], cwd=working_copy, capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            archive = next(dist.glob('*.tar.gz'))
            unpack = root / 'unpack'
            unpack.mkdir()
            with tarfile.open(archive) as source:
                names = {entry.name.split('/', 1)[1] for entry in source.getmembers()
                         if entry.isfile() and '/' in entry.name}
                self.assertIn('setup.py', names)
                self.assertFalse(any(name.startswith('artifacts/') for name in names))
                if hasattr(tarfile, 'data_filter'):
                    source.extractall(unpack, filter='data')
                else:
                    for member in source.getmembers():
                        target = (unpack / member.name).resolve()
                        if (unpack.resolve() not in target.parents or
                                not (member.isfile() or member.isdir())):
                            raise ValueError('Unexpected source archive member')
                    source.extractall(unpack)
            checkout = next(unpack.iterdir())
            content = (checkout / 'docs/l2/pc-final-entry-readiness.md').read_text()
            self.assertIn('本机证据未包含在源码包', content)
            self.assertIn('artifacts/', content)
            spec = importlib.util.spec_from_file_location('sdist_file_check_after', checkout / 'scripts/check.py')
            check = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(check)
            check.check_files()
            broken = checkout / 'docs/broken-test.md'
            broken.write_text('[broken](not-a-file.md)\n')
            with self.assertRaisesRegex(ValueError, 'Broken link'):
                check.check_files()
            broken.unlink()
            wheel_dir = root / 'wheel'
            wheel_result = subprocess.run([sys.executable, '-m', 'build', '--wheel', '--no-isolation',
                                           '--outdir', str(wheel_dir)], cwd=checkout,
                                          capture_output=True, text=True, timeout=120)
            self.assertEqual(wheel_result.returncode, 0, wheel_result.stderr)
            rebuilt = next(wheel_dir.glob('*.whl'))
            with zipfile.ZipFile(rebuilt) as wheel:
                wheel_files = {name.removeprefix('bedwars_arena/'): wheel.read(name)
                               for name in wheel.namelist()
                               if name.startswith('bedwars_arena/') and not name.endswith('/')}
            package = ROOT / 'src/bedwars_arena'
            source_files = {str(path.relative_to(package)): path.read_bytes() for path in package.rglob('*')
                            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc'
                            and path.name != '.DS_Store'}
            self.assertEqual(source_files, wheel_files)
        self.assertEqual(before, {path: sha256(path.read_bytes()).hexdigest() for path in watched})
        self.assertEqual(source_metadata(ROOT), metadata_before)


if __name__ == '__main__':
    unittest.main()
