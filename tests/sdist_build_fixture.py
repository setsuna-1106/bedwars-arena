"""Create a disposable, independent source tree for packaging tests."""
from hashlib import sha256
import os
from pathlib import Path
import shutil


DIRECTORIES = ('src', 'tests', 'scripts', 'examples', 'docs', 'reports', 'configs', 'maps', 'schemas', 'web')
ROOT_FILES = ('README.md', 'CONTRIBUTING.md', 'MANIFEST.in', 'Makefile', 'pyproject.toml',
              'setup.py', 'setup.cfg', 'bedwars_sim_research_resources.md')


def copy_source_tree(source, destination):
    """Copy distribution inputs without links to the developer's checkout."""
    source = Path(source).resolve(strict=True)
    destination = Path(destination).resolve()
    if source == destination or source in destination.parents:
        raise ValueError('The disposable source must be outside the checkout')
    destination.mkdir(parents=True, exist_ok=False)
    for name in ROOT_FILES:
        item = source / name
        if item.is_symlink():
            raise ValueError(f'Source file is a symlink: {name}')
        if item.is_file():
            shutil.copy2(item, destination / name)
    ignored = shutil.ignore_patterns('__pycache__', '.pytest_cache', '.mypy_cache',
                                     '*.pyc', '*.pyo', '*.egg-info', '.DS_Store')
    for name in DIRECTORIES:
        item = source / name
        if item.is_symlink():
            raise ValueError(f'Source directory is a symlink: {name}')
        if not item.is_dir():
            continue
        target = destination / name
        shutil.copytree(item, target, symlinks=True, ignore=ignored)
        if any(path.is_symlink() for path in target.rglob('*')):
            raise ValueError(f'Source tree contains a symlink: {name}')
    return destination


def source_metadata(root):
    """Capture generated source metadata without following links."""
    directory = Path(root) / 'src/bedwars_arena.egg-info'
    if directory.is_symlink():
        return {'': ('symlink', os.readlink(directory))}
    if not directory.exists():
        return None
    result = {}
    for path in directory.rglob('*'):
        name = str(path.relative_to(directory))
        if path.is_symlink():
            result[name] = ('symlink', os.readlink(path))
        elif path.is_file():
            result[name] = ('sha256', sha256(path.read_bytes()).hexdigest())
    return result
