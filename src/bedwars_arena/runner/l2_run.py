"""L2 command implementation for standard matches and short diagnostics.

This module lives in an isolated candidate package, not the installed matrix
environment. Diagnostic runs are explicitly bounded and never count as matrix
evidence. A later release must review the gate, runtime identity and results.
"""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.l2_state import load_formal_l2_limits
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.record import canonical, decode_packet
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


_STANDARD_L2_AVAILABLE = True
_MAX_DIAGNOSTIC_TICKS = 8


def _digest(path):
    hasher = sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


def _atomic_json(path, value):
    fd, temporary = tempfile.mkstemp(prefix=f'.{path.name}-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name == 'posix':
            directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class _StopRequest:
    def __init__(self):
        self.signal = None

    def handler(self, number, _frame):
        if self.signal is None:
            self.signal = number


class _ReplayInterrupted(Exception):
    pass


class _StandardPolicyPrefixVerifier:
    """Reproduce standard policy decisions during the existing prefix replay."""

    def __init__(self, runner, checkpoint):
        self.runner = runner
        self.rows = checkpoint['runner']['rounds']
        self.sessions = checkpoint['sessions']
        self.index = 0
        if checkpoint['runner']['startup_errors']:
            raise ValueError('A standard L2 checkpoint has policy startup faults')
        if any(error.get('reason') != 'startup_soft_timeout' for error in runner._startup_errors.values()):
            raise ValueError('Could not initialize the standard policies for prefix verification')

    def initial(self, _state):
        pass

    def frame(self, _state, _frame):
        pass

    def observations(self, tick, observations):
        if self.index >= len(self.rows):
            raise ValueError('Checkpoint has unexpected standard policy decisions')
        row = self.rows[self.index]
        if (not isinstance(row, dict) or row.get('round_id') != f'round-{tick}' or
                row.get('faults') or row.get('replacements') or not isinstance(row.get('batch'), list)):
            raise ValueError('Checkpoint has invalid standard policy decisions')
        active = [pid for pid in self.runner.roster if observations[pid]['action_required']]
        if len(row['batch']) != len(active):
            raise ValueError('Checkpoint has invalid standard policy decisions')
        for pid, encoded in zip(active, row['batch']):
            packet = decode_packet(encoded)
            expected = self.runner.policies[pid].act(deepcopy(observations[pid]))
            if (not isinstance(packet, dict) or packet.get('player_id') != pid or
                    not isinstance(expected, list) or
                    canonical(packet.get('requests')) != canonical(expected)):
                raise ValueError(f'Checkpoint differs from standard policy decisions: {pid}')
        self.index += 1

    def verify_sessions(self):
        if self.index != len(self.rows):
            raise ValueError('Checkpoint has unverified standard policy decisions')
        for pid in self.runner.roster:
            if canonical(self.runner.policies[pid].save_session()) != canonical(self.sessions[pid]['state']):
                raise ValueError(f'Checkpoint differs from the standard policy session: {pid}')


@contextmanager
def _signals_at_boundaries():
    request = _StopRequest()
    old = {}
    try:
        for number in (signal.SIGINT, signal.SIGTERM):
            old[number] = signal.signal(number, request.handler)
        yield request
    finally:
        for number, handler in old.items():
            signal.signal(number, handler)


def _integer(value, label, minimum, maximum=None):
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ValueError(f'Invalid {label}')
    return value


def _read_json(path):
    with Path(path).open(encoding='utf-8') as stream:
        return json.load(stream)


def _prepare(*, diagnostic, output, seed, episode_limit_ticks, decision_interval,
             snapshot_every, checkpoint_every, progress_every, soft_timeout_ms,
             focus_team, seat_rotation, profile_path, map_path, scenario_path,
             limits_path, preset_path, resume, stop_after):
    if type(diagnostic) is not bool:
        raise ValueError('The diagnostic flag must be boolean')
    if not diagnostic and not _STANDARD_L2_AVAILABLE:
        raise ValueError('The formal L2 entry is not released')
    _integer(seed, 'seed', 0, 2**64 - 1)
    _integer(episode_limit_ticks, 'episode limit', 1, 20000)
    if diagnostic and episode_limit_ticks > _MAX_DIAGNOSTIC_TICKS:
        raise ValueError('Staged diagnostic runs are limited to eight ticks')
    if not diagnostic and episode_limit_ticks != 20000:
        raise ValueError('A standard L2 run requires the 20000-tick external limit')
    _integer(decision_interval, 'decision interval', 1)
    _integer(snapshot_every, 'snapshot interval', 1)
    _integer(checkpoint_every, 'checkpoint interval', 1)
    _integer(progress_every, 'progress interval', 0)
    _integer(soft_timeout_ms, 'soft timeout', 1)
    _integer(seat_rotation, 'seat rotation', 0, 2)
    if focus_team is None and seat_rotation:
        raise ValueError('A seat rotation requires a focus team')
    if stop_after is not None:
        _integer(stop_after, 'stop boundary', 1, episode_limit_ticks - 1)
        if stop_after % decision_interval:
            raise ValueError('The stop boundary must be a decision boundary')
    if resume is not None and preset_path is not None:
        raise ValueError('A checkpoint already includes its initial preset')
    if not diagnostic and any(value is not None for value in
                              (preset_path, limits_path, profile_path, map_path, scenario_path)):
        raise ValueError('A standard run requires the registered definitions, capacity and initial state')
    output = Path(output)
    if os.path.lexists(output):
        raise FileExistsError(f'Output already exists: {output}')
    limits = load_formal_l2_limits() if limits_path is None else _read_json(limits_path)
    if not isinstance(limits, dict):
        raise ValueError('Execution limits must be a JSON object')
    if limits_path is not None and limits.get('purpose') != 'temporary_test':
        raise ValueError('Explicit diagnostic limits must be temporary_test capacity')
    definitions = load_l2_definitions(profile_path=profile_path, map_path=map_path,
                                      scenario_path=scenario_path)
    teams = [row['team_id'] for row in definitions.map.data['teams']]
    if focus_team is not None and focus_team not in teams:
        raise ValueError('Unknown focus team')
    base = ('builder', 'defender', 'raider')
    rotated = base[seat_rotation:] + base[:seat_rotation]
    roles = {team: (rotated if team == focus_team else base) for team in teams}
    policies = make_l2_script_policies(definitions, roles_by_team=roles)
    preset_raw = None if preset_path is None else Path(preset_path).read_bytes()
    preset = None if preset_raw is None else json.loads(preset_raw)
    preset_sha = None if preset_raw is None else sha256(preset_raw).hexdigest()
    resume_sha = None
    if resume is None:
        world = L2MatchEngine.create(definitions, seed=seed, limits=limits, preset=preset,
                                     match_id=f'l2-cli-{seed}')
        boundary = L2MatchBoundary(world, episode_limit_ticks=episode_limit_ticks,
                                   decision_interval=decision_interval)
        runner = L2MatchRunner(boundary, policies, soft_timeout_ms=soft_timeout_ms,
                               snapshot_interval_ticks=snapshot_every)
    else:
        raw = Path(resume).read_bytes()
        resume_sha = sha256(raw).hexdigest()
        checkpoint = json.loads(raw)
        state = checkpoint['match']['world']['state']
        episode = checkpoint['match']['episode']
        identities = {pid: {'name': policy.name, 'version': policy.version} for pid, policy in policies.items()}
        if (state['execution_limits'] != limits or state['match_id'] != f'l2-cli-{seed}' or
                int(state['execution']['rng_seed_hex'], 16) != seed or
                episode != {'start_tick': 0, 'limit_ticks': episode_limit_ticks,
                            'decision_interval': decision_interval} or
                checkpoint['runner']['identities'] != identities or
                checkpoint['runner']['soft_timeout_ms'] != soft_timeout_ms or
                checkpoint['runner']['snapshot_interval_ticks'] != snapshot_every or any(
                    checkpoint['sessions'][pid]['state'].get('builder_id') != policy.builder_id
                    for pid, policy in policies.items())):
            raise ValueError('Checkpoint differs from the requested L2 configuration')
        prefix_verifier = None
        if not diagnostic:
            if checkpoint['runner']['external_inputs'] != []:
                raise ValueError('A standard L2 checkpoint cannot contain external inputs')
            standard_world = L2MatchEngine.create(definitions, seed=seed, limits=limits,
                                                  match_id=f'l2-cli-{seed}')
            standard_boundary = L2MatchBoundary(standard_world, episode_limit_ticks=episode_limit_ticks,
                                                decision_interval=decision_interval)
            standard_initial = standard_boundary.snapshot()
            if canonical(checkpoint['runner']['initial_snapshot']) != canonical(standard_initial):
                raise ValueError('Checkpoint does not have the standard initial boundary')
            verification_runner = L2MatchRunner(standard_boundary, deepcopy(policies),
                                                soft_timeout_ms=soft_timeout_ms,
                                                snapshot_interval_ticks=snapshot_every)
            prefix_verifier = _StandardPolicyPrefixVerifier(verification_runner, checkpoint)
        # This verifies the complete saved prefix and runtime before restoring sessions.
        runner = L2MatchRunner.restore_checkpoint(checkpoint, definitions, policies,
                                                  _prefix_verifier=prefix_verifier)
    if stop_after is not None and stop_after <= runner.summary()['tick']:
        raise ValueError('The stop boundary is not after the checkpoint')
    return output, definitions, limits, roles, runner, resume_sha, preset_sha


def run_l2(*, output, diagnostic=False, seed=53, episode_limit_ticks=20000,
           decision_interval=1, snapshot_every=500, checkpoint_every=500,
           progress_every=0, soft_timeout_ms=10000, focus_team=None, seat_rotation=0,
           profile_path=None, map_path=None, scenario_path=None, limits_path=None,
           preset_path=None, resume=None, stop_after=None):
    """Run an L2 match, checkpoint at boundaries and verify the trace."""
    config = dict(diagnostic=diagnostic, output=output, seed=seed, episode_limit_ticks=episode_limit_ticks,
                  decision_interval=decision_interval, snapshot_every=snapshot_every,
                  checkpoint_every=checkpoint_every, progress_every=progress_every,
                  soft_timeout_ms=soft_timeout_ms, focus_team=focus_team, seat_rotation=seat_rotation,
                  profile_path=profile_path, map_path=map_path, scenario_path=scenario_path,
                  limits_path=limits_path, preset_path=preset_path, resume=resume, stop_after=stop_after)
    root, definitions, limits, roles, runner, resume_sha, preset_sha = _prepare(**config)
    root.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    metadata = {'kind': 'l2-run-entry', 'schema_version': 1,
                'purpose': 'diagnostic' if diagnostic else 'standard', 'runtime': runtime_info(),
                'definitions': definitions.hashes, 'limits': limits, 'seed': seed,
                'episode_limit_ticks': episode_limit_ticks, 'decision_interval': decision_interval,
                'snapshot_every': snapshot_every, 'checkpoint_every': checkpoint_every,
                'soft_timeout_ms': soft_timeout_ms, 'focus_team': focus_team, 'seat_rotation': seat_rotation,
                'roles_by_team': roles, 'policies': runner.identities,
                'preset_sha256': preset_sha,
                'resume_sha256': resume_sha, 'resume_from': str(Path(resume).resolve()) if resume else None}
    _atomic_json(root / 'metadata.json', metadata)

    def result(state, **extra):
        value = {'kind': 'l2-run-result', 'schema_version': 1, 'state': state,
                 'game': runner.summary(), 'output': str(root.resolve()),
                 'elapsed_seconds': round(time.monotonic() - started, 6), **extra}
        _atomic_json(root / 'summary.json', value)
        return value

    def checkpoint():
        path = root / 'checkpoint.json'
        _atomic_json(path, runner.checkpoint())
        return {'path': str(path.resolve()), 'sha256': _digest(path)}

    def report_progress(tick):
        if progress_every:
            print(f'L2 tick {tick}', file=sys.stderr, flush=True)

    next_checkpoint = (runner.summary()['tick'] // checkpoint_every + 1) * checkpoint_every
    next_progress = ((runner.summary()['tick'] // progress_every + 1) * progress_every
                     if progress_every else None)
    failure = None
    with _signals_at_boundaries() as requested:
        while not (runner.terminated or runner.truncated or runner.failure is not None):
            if requested.signal is not None:
                saved = checkpoint()
                return result('interrupted', signal=requested.signal, checkpoint=saved), 128 + requested.signal
            try:
                runner.decision_step()
            except Exception as error:
                if runner.failure is None:
                    result('error', error={'type': type(error).__name__, 'message': str(error)})
                    raise
                failure = {'type': type(error).__name__, 'message': str(error)}
                break
            game = runner.summary()
            tick = game['tick']
            if next_progress is not None and tick >= next_progress:
                report_progress(tick)
                next_progress = (tick // progress_every + 1) * progress_every
            schedule = definitions.profile.data['schedule']['game_end_tick']
            if not diagnostic and (tick > schedule or (tick >= schedule and not game['terminated'])):
                if runner.terminated or runner.truncated:
                    trace_dir = runner.write_trace(root / 'trace')
                    return result('schedule_fault', checkpoint=None, trace=str(trace_dir.resolve()),
                                  trace_sha256=_digest(trace_dir / 'trace.json')), 1
                return result('schedule_fault', checkpoint=checkpoint()), 1
            if runner.terminated or runner.truncated:
                break
            if requested.signal is not None or (stop_after is not None and tick >= stop_after):
                saved = checkpoint()
                if requested.signal is not None:
                    return result('interrupted', signal=requested.signal, checkpoint=saved), 128 + requested.signal
                return result('stopped', checkpoint=saved), 0
            if tick >= next_checkpoint:
                try:
                    checkpoint()
                except Exception as error:
                    if runner.failure is None:
                        result('error', error={'type': type(error).__name__, 'message': str(error)})
                        raise
                    failure = {'type': type(error).__name__, 'message': str(error)}
                    break
                next_checkpoint = (tick // checkpoint_every + 1) * checkpoint_every

        trace_dir = runner.write_trace(root / 'trace')
        trace_path = trace_dir / 'trace.json'
        trace_sha = _digest(trace_path)
        trace = read_trace(trace_dir)
        replay_progress = {'tick': None, 'checked_ticks': 0}

        def on_frame(tick, checked):
            replay_progress.update(tick=tick, checked_ticks=checked)
            if requested.signal is not None:
                raise _ReplayInterrupted()

        try:
            if requested.signal is not None:
                raise _ReplayInterrupted()
            replay = verify_trace(trace, definitions, on_frame_verified=on_frame)
            game = runner.summary()
            if (not isinstance(replay, dict) or replay.get('verified_from_tick') != game['start_tick'] or
                    replay.get('final_tick') != game['tick'] or
                    replay.get('checked_ticks') != game['tick'] - game['start_tick'] or
                    replay.get('terminated') != game['terminated'] or replay.get('truncated') != game['truncated'] or
                    _digest(trace_path) != trace_sha):
                raise ValueError('Replay did not verify the complete, unchanged trace')
        except _ReplayInterrupted:
            return result('replay_interrupted', signal=requested.signal, trace=str(trace_dir.resolve()),
                          trace_sha256=trace_sha,
                          replay_progress=replay_progress), 128 + requested.signal
        except Exception as error:
            return result('replay_failed', failure=failure, trace=str(trace_dir.resolve()), trace_sha256=trace_sha,
                          replay_error={'type': type(error).__name__, 'message': str(error)}), 1
        faults = sum(len(row['faults']) for row in trace['rounds'])
        replacements = sum(len(row['replacements']) for row in trace['rounds'])
        startup_errors = len(trace['startup_errors'])
        end_errors = len(trace['end_errors'])
        failed = failure is not None or faults or replacements or startup_errors or end_errors
        if not diagnostic and not runner.terminated:
            failed = True
        value = result('failed' if failed else 'verified', failure=failure, replay=replay,
                       trace=str(trace_dir.resolve()), trace_sha256=trace_sha,
                       policy_faults=faults, replacement_packets=replacements,
                       startup_errors=startup_errors, end_errors=end_errors,
                       events=dict(Counter(event['kind'] for frame in trace['frames'] for event in frame['events'])))
        return value, 1 if failed else 0
