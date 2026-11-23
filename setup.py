"""Keep local evidence references readable in source archives without bundling evidence."""
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.parse import unquote, urlsplit

from setuptools import setup
from setuptools.command.sdist import sdist


_TOKEN = re.compile(
    r'(?P<code>(?<!`)(?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`))'
    r'|(?P<image>!?)\[(?P<label>[^\]\n]+)\]\((?P<target>[^()\s]+)\)'
)
_FENCE = re.compile(r'^[ \t]{0,3}(`{3,}|~{3,})')


def _archive_markdown(text, document, archive_root):
    """Replace links to excluded local evidence outside code with plain references."""
    evidence_root = (archive_root / 'artifacts').resolve()
    fenced = None
    changed = 0
    output = []
    for line in text.splitlines(keepends=True):
        fence_match = _FENCE.match(line)
        if fenced is not None:
            output.append(line)
            if fence_match:
                marker = fence_match.group(1)
                if (marker[0] == fenced[0] and len(marker) >= fenced[1] and
                        not line[fence_match.end():].strip()):
                    fenced = None
            continue
        if fence_match:
            marker = fence_match.group(1)
            fenced = (marker[0], len(marker))
            output.append(line)
            continue

        def replace(match):
            nonlocal changed
            if match.group('code') is not None:
                return match.group(0)
            try:
                target = urlsplit(match.group('target').strip('<>'))
            except ValueError:
                return match.group(0)
            if target.scheme or target.netloc or not target.path:
                return match.group(0)
            resolved = (document.parent / unquote(target.path)).resolve()
            try:
                relative = resolved.relative_to(evidence_root)
            except ValueError:
                return match.group(0)
            reference = 'artifacts/' + relative.as_posix()
            if target.query:
                reference += '?' + target.query
            if target.fragment:
                reference += '#' + target.fragment
            label = ('图片 ' if match.group('image') else '') + match.group('label')
            changed += 1
            return f'{label}（本机证据未包含在源码包：`{reference}`）'

        output.append(_TOKEN.sub(replace, line))
    return ''.join(output), changed


def _replace_atomically(path, content):
    # The sdist tree may use hard links. Replacing its directory entry avoids
    # modifying an original checkout file through a shared inode.
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, temporary = tempfile.mkstemp(prefix=f'.{path.name}-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class EvidenceAwareSdist(sdist):
    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        root = Path(base_dir).resolve()
        for document in root.rglob('*.md'):
            original = document.read_bytes()
            converted, changes = _archive_markdown(original.decode('utf-8'), document, root)
            if changes:
                _replace_atomically(document, converted.encode('utf-8'))


if __name__ == '__main__':
    setup(cmdclass={'sdist': EvidenceAwareSdist})
