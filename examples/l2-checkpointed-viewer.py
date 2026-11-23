"""Export an audited L2 trace with durable, independently replayed viewer chunks.

The checkpoint chain is local execution evidence, not authentication against a
hostile owner of the workspace. A final HTML file is published only after the
whole trace, final boundary, expected summary and all chunks have been checked.
"""
import argparse
from copy import deepcopy
import fcntl
from hashlib import sha256
from importlib.resources import files
import json
import os
from pathlib import Path
import resource
import tempfile

import bedwars_arena.replay.l2_verify as verifier
import bedwars_arena.replay.l2_viewer as viewer


HERE = Path(__file__).resolve()
METHOD = 'checkpointed-viewer-replay-v1'
MARKER = '/*__L2_REPLAY_DATA__*/'


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(path):
    result = sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def template_path():
    return Path(str(files('bedwars_arena.replay').joinpath('l2_viewer.html')))


def binding(trace_path, summary_path):
    return {'method': METHOD, 'trace_sha256': digest(trace_path), 'summary_sha256': digest(summary_path),
            'exporter_sha256': digest(HERE), 'verifier_sha256': digest(verifier.__file__),
            'collector_sha256': digest(viewer.__file__), 'template_sha256': digest(template_path())}


def publish(path, data):
    """Atomically publish one checksummed JSON artifact without overwriting."""
    payload = encode(data)
    envelope = b'{"payload_sha256":"' + sha256(payload).hexdigest().encode('ascii') + b'","payload":' + payload + b'}\n'
    fd, temporary = tempfile.mkstemp(prefix='.l2-viewer-checkpoint-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as target:
            target.write(envelope)
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary, path)
        dirfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    finally:
        os.unlink(temporary)


def read_artifact(path):
    envelope = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(envelope, dict) or set(envelope) != {'payload_sha256', 'payload'} or
            envelope['payload_sha256'] != sha256(encode(envelope['payload'])).hexdigest()):
        raise ValueError('Corrupt viewer checkpoint payload')
    return envelope['payload']


def checkpoint_hash(trace, tick):
    entries = [item for item in trace['snapshots'] if item.get('tick') == tick]
    if len(entries) != 1:
        raise ValueError('Missing or ambiguous viewer checkpoint boundary')
    entry = entries[0]
    cursor = entry.get('frame_cursor')
    if type(cursor) is not int or not 0 < cursor <= len(trace['frames']):
        raise ValueError('Invalid viewer checkpoint cursor')
    frame = trace['frames'][cursor - 1]
    if (frame.get('tick') != tick or frame.get('round_cursor') != entry.get('round_cursor') or
            frame.get('external_cursor') != entry.get('external_cursor') or
            frame.get('match_sha256') != verifier._hash(entry['snapshot'])):
        raise ValueError('Viewer checkpoint does not match its indexed frame')
    return frame['match_sha256']


def check_frames(frames, first, last):
    if (not isinstance(frames, list) or len(frames) != last - first + 1 or
            any(not isinstance(frame, dict) or set(frame) != {'tick', 'delta', 'events', 'views'} or
                frame['tick'] != first + index for index, frame in enumerate(frames))):
        raise ValueError('Viewer checkpoint frames are not consecutive')


def load_chain(trace, expected, directory, expected_replay):
    previous, end, chunks, latest = None, 0, [], None
    for path in sorted(directory.glob('segment-*.json')):
        data = read_artifact(path)
        fields = {'kind', 'schema_version', 'binding', 'start_tick', 'end_tick', 'previous_sha256',
                  'boundary_sha256', 'frames', 'pending', 'views'}
        tick = data.get('end_tick') if isinstance(data, dict) else None
        if (not isinstance(data, dict) or set(data) != fields or data['kind'] != 'l2-viewer-segment' or
                type(data['schema_version']) is not int or data['schema_version'] != 1 or
                data['binding'] != expected or type(data['start_tick']) is not int or data['start_tick'] != end or
                type(tick) is not int or tick <= end or tick > trace['summary']['tick'] or
                path.name != f'segment-{tick:010d}.json' or data['previous_sha256'] != previous or
                data['boundary_sha256'] != checkpoint_hash(trace, tick) or
                not isinstance(data['views'], dict) or set(data['views']) != {'teams', 'players'}):
            raise ValueError('Invalid, discontinuous or mismatched viewer checkpoint')
        check_frames(data['frames'], end, tick - 1)
        check_frames([data['pending']], tick, tick)
        if data['pending']['views'] is not None:
            raise ValueError('Viewer checkpoint has already observed its next boundary')
        previous, end, latest = digest(path), tick, data
        chunks.append(path)
    final_path = directory / 'final.json'
    final = None
    if final_path.exists():
        data = read_artifact(final_path)
        fields = {'kind', 'schema_version', 'binding', 'start_tick', 'end_tick', 'previous_sha256',
                  'final_frame_sha256', 'frames', 'verification'}
        tick = trace['summary']['tick']
        if (not isinstance(data, dict) or set(data) != fields or data['kind'] != 'l2-viewer-final' or
                type(data['schema_version']) is not int or data['schema_version'] != 1 or
                data['binding'] != expected or type(data['start_tick']) is not int or data['start_tick'] != end or
                type(data['end_tick']) is not int or data['end_tick'] != tick or tick < end or
                data['previous_sha256'] != previous or not trace['frames'] or
                data['final_frame_sha256'] != trace['frames'][-1].get('match_sha256') or
                data['verification'] != expected_replay):
            raise ValueError('Invalid or incomplete final viewer checkpoint')
        check_frames(data['frames'], end, tick)
        previous, end, final = digest(final_path), tick, data
        chunks.append(final_path)
    return {'last_tick': end, 'last_sha256': previous, 'latest': latest, 'final': final, 'chunks': chunks}


class DurableCollector(viewer._Collector):
    def __init__(self, trace, checkpoint):
        super().__init__(trace)
        self.checkpoint = checkpoint

    def initial(self, state):
        super().initial(state)
        initial_world = viewer._world(self.trace['initial_snapshot']['world']['state'])
        if self.checkpoint is None:
            if self.initial_world != initial_world:
                raise ValueError('Viewer initial world does not match the trace')
            return
        if self.frames[0]['tick'] != self.checkpoint['end_tick']:
            raise ValueError('Viewer restored the wrong checkpoint')
        self.initial_world = initial_world
        self.frames = [deepcopy(self.checkpoint['pending'])]
        self.views = deepcopy(self.checkpoint['views'])


def html_safe(data):
    return data.replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e').replace(
        '\u2028', '\\u2028').replace('\u2029', '\\u2029')


def render_html(trace, verification, chunks, output, *, before_publish, space_guard):
    template = template_path().read_text(encoding='utf-8')
    if template.count(MARKER) != 1:
        raise ValueError('Invalid L2 viewer template')
    before, after = template.split(MARKER)
    payload = {'kind': 'bedwars-l2-viewer', 'schema_version': 2,
               'definition_ref': trace['definition_ref'], 'definitions': trace['definitions'],
               'summary': trace['summary'], 'verification': verification,
               'initial_world': viewer._world(trace['initial_snapshot']['world']['state'])}
    fd, temporary = tempfile.mkstemp(prefix='.l2-viewer-html-', suffix='.tmp', dir=output.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as target:
            target.write(before)
            target.write(html_safe(encode(payload).decode('utf-8')[:-1]))
            target.write(',"frames":[')
            first = True
            for path in chunks:
                if space_guard is not None:
                    space_guard()
                data = read_artifact(path)
                for frame in data['frames']:
                    if not first:
                        target.write(',')
                    target.write(html_safe(encode(frame).decode('utf-8')))
                    first = False
            target.write(']}')
            target.write(after)
            target.flush()
            os.fsync(target.fileno())
        fresh_hash = digest(temporary)
        before_publish()
        try:
            os.link(temporary, output)
        except FileExistsError:
            if output.stat().st_size != os.stat(temporary).st_size or digest(output) != fresh_hash:
                raise ValueError('Existing viewer HTML differs from the verified output')
        dirfd = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
        return fresh_hash
    finally:
        os.unlink(temporary)


def run_export(record, summary_path, output_directory, *, on_checkpoint=None, space_guard=None):
    record, summary_path = Path(record).resolve(), Path(summary_path).resolve()
    directory = Path(output_directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    trace_path = record / 'trace.json'
    with (directory / '.l2-viewer.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if space_guard is not None:
            space_guard()
        expected = binding(trace_path, summary_path)
        summary = json.loads(summary_path.read_text(encoding='utf-8'))
        trace = verifier.read_trace(record)
        game = trace['summary']
        if (binding(trace_path, summary_path) != expected or summary.get('monitor_stopped') is not False or
                summary.get('trace_sha256') != expected['trace_sha256'] or summary.get('game') != game or
                not isinstance(summary.get('replay'), dict) or game.get('start_tick') != 0 or
                trace['initial_snapshot']['world']['state']['tick'] != 0 or
                type(game.get('tick')) is not int or game['tick'] < 1):
            raise ValueError('Expected completed summary does not bind this trace')
        expected_replay = summary['replay']
        state = load_chain(trace, expected, directory, expected_replay)
        if state['final'] is None:
            start, previous, segment_start = state['last_tick'], state['last_sha256'], state['last_tick']
            collector = DurableCollector(trace, state['latest'])
            indexed = {item['tick']: item for item in trace['snapshots'] if item['tick'] > start}

            def progress(tick, checked):
                nonlocal previous, segment_start
                if tick != start + checked:
                    raise ValueError('Viewer replay did not advance continuously')
                if tick not in indexed:
                    return
                if binding(trace_path, summary_path) != expected:
                    raise ValueError('Viewer input or implementation changed during replay')
                if space_guard is not None:
                    space_guard()
                if collector.world != viewer._world(indexed[tick]['snapshot']['world']['state']):
                    raise ValueError('Viewer world differs from the verified checkpoint')
                check_frames(collector.frames, segment_start, tick)
                pending = collector.frames[-1]
                if pending['views'] is not None:
                    raise ValueError('Unexpected observations at the next viewer boundary')
                data = {'kind': 'l2-viewer-segment', 'schema_version': 1, 'binding': expected,
                        'start_tick': segment_start, 'end_tick': tick, 'previous_sha256': previous,
                        'boundary_sha256': checkpoint_hash(trace, tick), 'frames': collector.frames[:-1],
                        'pending': pending, 'views': collector.views}
                path = directory / f'segment-{tick:010d}.json'
                publish(path, data)
                previous, segment_start = digest(path), tick
                collector.frames = [pending]
                print(json.dumps({'status': 'checkpoint_verified', 'tick': tick}, ensure_ascii=False), flush=True)
                if on_checkpoint is not None:
                    on_checkpoint(tick)

            suffix = verifier._verify_trace(trace, None, from_tick=start, observer=collector,
                                            on_frame_verified=progress)
            verification = {'verified_from_tick': 0, 'final_tick': game['tick'], 'checked_ticks': game['tick'],
                            'terminated': game['terminated'], 'truncated': game['truncated'],
                            'failure_reproduced': suffix.get('failure_reproduced')}
            if (suffix.get('verified_from_tick') != start or suffix.get('final_tick') != game['tick'] or
                    suffix.get('checked_ticks') != game['tick'] - start or
                    verification != expected_replay or binding(trace_path, summary_path) != expected):
                raise ValueError('Viewer final replay or input binding differs from the completed summary')
            check_frames(collector.frames, segment_start, game['tick'])
            if space_guard is not None:
                space_guard()
            final = {'kind': 'l2-viewer-final', 'schema_version': 1, 'binding': expected,
                     'start_tick': segment_start, 'end_tick': game['tick'], 'previous_sha256': previous,
                     'final_frame_sha256': trace['frames'][-1]['match_sha256'],
                     'frames': collector.frames, 'verification': verification}
            publish(directory / 'final.json', final)
            state = load_chain(trace, expected, directory, expected_replay)
        if state['final'] is None or state['last_tick'] != game['tick']:
            raise ValueError('Viewer checkpoint chain is incomplete')
        output, report_path = directory / 'viewer.html', directory / 'result.json'
        if report_path.exists():
            report = read_artifact(report_path)
            if (report.get('binding') != expected or report.get('checkpoint_chain_sha256') != state['last_sha256'] or
                    not output.is_file() or report.get('html_sha256') != digest(output) or
                    report.get('html_bytes') != output.stat().st_size):
                raise ValueError('Published viewer result does not match its inputs or HTML')
            return report
        if binding(trace_path, summary_path) != expected:
            raise ValueError('Viewer input changed before encoding')
        if space_guard is not None:
            space_guard()
        print(json.dumps({'status': 'encoding', 'tick': game['tick']}, ensure_ascii=False), flush=True)
        def before_publish():
            if binding(trace_path, summary_path) != expected:
                raise ValueError('Viewer input changed during encoding')

        html_hash = render_html(trace, expected_replay, state['chunks'], output,
                                before_publish=before_publish, space_guard=space_guard)
        report = {'kind': 'l2-checkpointed-viewer-result', 'schema_version': 1, 'binding': expected,
                  'verification': expected_replay, 'checkpoint_chain_sha256': state['last_sha256'],
                  'checkpoint_segments': len(state['chunks']) - 1, 'html_sha256': html_hash,
                  'html_bytes': output.stat().st_size, 'html': str(output),
                  'last_process_max_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
        publish(report_path, report)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('record', type=Path)
    parser.add_argument('--expected-summary', type=Path, required=True)
    parser.add_argument('--output-directory', type=Path, required=True)
    parser.add_argument('--memory-gib', type=int, default=8)
    parser.add_argument('--space-guard-path', type=Path, action='append', default=[])
    parser.add_argument('--minimum-free-gib', type=int, default=4)
    args = parser.parse_args()
    if args.memory_gib < 1 or args.minimum_free_gib < 1:
        parser.error('memory limit and minimum free space must be positive')
    limit = args.memory_gib * 1024**3
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

    def guard_space():
        for path in (args.output_directory, *args.space_guard_path):
            info = os.statvfs(path)
            if info.f_bavail * info.f_frsize < args.minimum_free_gib * 1024**3:
                raise OSError(f'Insufficient free space for viewer export: {path}')

    result = run_export(args.record, args.expected_summary, args.output_directory, space_guard=guard_space)
    print(json.dumps({'status': 'finished', **result}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
