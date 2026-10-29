"""Measure reproducible L1 workloads before implementing L2.

This is a diagnostic harness, not an L2 simulator. Timers are nested and
profiling adds overhead. A fresh process is needed for each independent RSS peak.
"""

import argparse
from collections import defaultdict
from copy import deepcopy
import cProfile
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import pstats
import resource
import sys
import time

from bedwars_arena.agents.scripts import DefensiveCounterattacker, EconomicAttacker
from bedwars_arena.core.definitions import load_l1_definitions, validate_l1_definitions
from bedwars_arena.core.world import WorldEngine
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.replay.record import canonical
from bedwars_arena.replay.verify import verify_run
from bedwars_arena.runner.match import MatchRunner


# Experimental limits for this L1 probe only. None are L2 production limits.
TEMPORARY_LIMITS = {
    'input_bytes_per_player_per_round': 4096,
    'work_items_per_tick': 1024,
    'active_scheduled_tasks': 512,
    'pending_intents': 512,
    'ground_entities': 128,
    'seen_messages_and_requests': 50000,
    'snapshot_interval_ticks': 200,
}
SCENARIOS = ('standard', 'entity_dense', 'continuous')


def definitions():
    original = load_l1_definitions()
    profile = deepcopy(original.profile.data)
    profile['budget'] = dict(TEMPORARY_LIMITS)
    return validate_l1_definitions(profile, original.map.data, original.scenario.data)


def preset_for(name):
    if name != 'entity_dense':
        return None
    # 48 distinct ground objects on the central island, away from the players.
    return {'source': 'l2-s0-dense-48', 'ground_items': [
        {'item_key': 'iron', 'quantity': 1, 'x': -3.5 + index % 8,
         'z': -2.5 + index // 8} for index in range(48)
    ]}


class ContinuousPolicy:
    """Four players maintain movement, changing direction and issuing new IDs."""
    name = 's0-continuous-movement'
    version = '1.0'

    def act(self, observation):
        tick = observation['observed_tick']
        direction = 1 if (tick // 5) % 2 == 0 else -1
        return [
            {'request_id': f'turn-{tick}', 'kind': 'turn', 'payload': {'x': 0, 'z': direction}},
            {'request_id': f'move-{tick}', 'kind': 'move', 'payload': {'x': 0, 'z': direction}},
        ]


class Metrics:
    def __init__(self):
        self.seconds = defaultdict(float)
        self.calls = defaultdict(int)
        self.phase_seconds = defaultdict(float)
        self.peak = defaultdict(int)
        self.counts = defaultdict(int)
        self._phase_started = None
        self._phase = None
        self.tick_work = 0

    def timed(self, name, function, *args, **kwargs):
        start = time.perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            self.seconds[name] += time.perf_counter() - start
            self.calls[name] += 1

    def phase_start(self, phase):
        now = time.perf_counter()
        if self._phase_started is not None:
            self.phase_seconds[str(self._phase)] += now - self._phase_started
        self._phase, self._phase_started = phase, now

    def phase_finish(self):
        if self._phase_started is not None:
            self.phase_seconds[str(self._phase)] += time.perf_counter() - self._phase_started
        self._phase_started = None

    def sample(self, state):
        execution = state['execution']
        counts = {
            'ground_entities': len(state['entities']),
            'scheduled_tasks': len(execution['pending_tasks']),
            'pending_intents': len(execution['pending_intents']),
            'pending_requests': len(execution['pending_requests']),
            'seen_messages': len(execution['seen_messages']),
            'request_records': sum(len(records) for records in execution['request_records'].values()),
            'round_history': len(execution['round_history']),
            'next_id': execution['next_id'],
            'active_movements': sum(p['life']['kind'] == 'alive' and p['life']['movement'] is not None
                                    for p in state['players'].values()),
            'active_interactions': sum(p['life']['kind'] == 'alive' and p['life']['interaction'] is not None
                                       for p in state['players'].values()),
        }
        counts['message_and_request_ledger'] = counts['seen_messages'] + counts['request_records']
        for key, count in counts.items():
            self.peak[key] = max(self.peak[key], count)


class TimedWorld(WorldEngine):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.metrics = Metrics()
        self.metrics.sample(self._state)

    def _enter_phase(self, tick, phase):
        self.metrics.phase_start(phase)
        return super()._enter_phase(tick, phase)

    def _phase_plan(self, tick, phase):
        plan = super()._phase_plan(tick, phase)
        if phase == 30:
            awaiting = {(item['player_id'], item['life_index'])
                        for item in self._state['execution']['pending_deaths']}
            self.metrics.tick_work += sum(
                p['life']['kind'] == 'alive' and (pid, p['life_index']) not in awaiting
                for pid, p in self._state['players'].items())
        elif plan is not None:
            self.metrics.tick_work += 1
        return plan

    def _process_gameplay_phase(self, tick, phase, work, budget):
        updated = super()._process_gameplay_phase(tick, phase, work, budget)
        self.metrics.tick_work += updated - work
        return updated

    def _handle_intents(self, tick, phase, work, budget):
        updated = super()._handle_intents(tick, phase, work, budget)
        self.metrics.tick_work += updated - work
        return updated

    def _handle_task(self, task):
        self.metrics.tick_work += 1
        return super()._handle_task(task)

    def _validate(self, value):
        return self.metrics.timed('commit_validation', super()._validate, value)

    def _commit(self, plan):
        result = self.metrics.timed('commits', super()._commit, plan)
        self.metrics.sample(self._state)
        return result

    def _publish_input(self, candidate):
        result = super()._publish_input(candidate)
        self.metrics.sample(self._state)
        return result

    def open_round(self, round_id):
        return self.metrics.timed('open_round', super().open_round, round_id)

    def receive_actions_batch(self, packets):
        for packet in packets:
            size = len(json.dumps(packet, ensure_ascii=False, sort_keys=True,
                                  separators=(',', ':'), allow_nan=True).encode('utf-8'))
            self.metrics.peak['input_bytes_per_packet'] = max(self.metrics.peak['input_bytes_per_packet'], size)
        return self.metrics.timed('receive_batch', super().receive_actions_batch, packets)

    def seal_round(self):
        return self.metrics.timed('seal_round', super().seal_round)

    def observe(self, player_id):
        return self.metrics.timed('observation_l1_global', super().observe, player_id)

    def step(self):
        self.metrics.tick_work = 0
        try:
            return self.metrics.timed('world_step', super().step)
        finally:
            self.metrics.phase_finish()
            self.metrics.peak['work_items_per_tick'] = max(
                self.metrics.peak['work_items_per_tick'], self.metrics.tick_work)


class TimedPolicy:
    def __init__(self, wrapped, metrics):
        self.wrapped = wrapped
        self.metrics = metrics
        self.name, self.version = wrapped.name, wrapped.version

    def on_start(self, context):
        callback = getattr(self.wrapped, 'on_start', None)
        if callback is not None:
            callback(context)

    def on_end(self, context):
        callback = getattr(self.wrapped, 'on_end', None)
        if callback is not None:
            callback(context)

    def act(self, observation):
        return self.metrics.timed('policy_act', self.wrapped.act, observation)


class TimedRunner(MatchRunner):
    def _record_frame(self, state, *, initial=False):
        return self.world.metrics.timed('frame_encode_and_spool', super()._record_frame, state,
                                        initial=initial)


def make_policies(defs, name, metrics=None):
    first_team = defs.map.data['teams'][0]['team_id']
    policies = {}
    for player in defs.scenario.data['players']:
        if name == 'continuous':
            policy = ContinuousPolicy()
        else:
            policy = EconomicAttacker() if player['team_id'] == first_team else DefensiveCounterattacker()
        policies[player['player_id']] = TimedPolicy(policy, metrics) if metrics is not None else policy
    return policies


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def run_case(name, ticks, seed, output, *, instrumented, profile=False):
    if name not in SCENARIOS or type(ticks) is not int or ticks < 1:
        raise ValueError('Unknown scenario or invalid tick limit')
    if profile and not instrumented:
        raise ValueError('cProfile requires instrumented mode')
    output = Path(output)
    if output.exists():
        raise FileExistsError(f'Output already exists: {output}')
    defs = definitions()
    world_type = TimedWorld if instrumented else WorldEngine
    runner_type = TimedRunner if instrumented else MatchRunner
    world = world_type.create(defs, seed=seed, match_id=f'l2-s0-{name}', preset=preset_for(name))
    policies = make_policies(defs, name, world.metrics if instrumented else None)
    runner = runner_type(world, policies, episode_limit_ticks=ticks)
    profiler = cProfile.Profile() if profile else None
    start = time.perf_counter()
    if profiler:
        profiler.enable()
    try:
        summary = runner.run()
    finally:
        if profiler:
            profiler.disable()
    elapsed = time.perf_counter() - start
    fallback_count = sum(row['fallback'] is not None for row in runner.inputs)
    if summary['failure'] is not None or fallback_count:
        raise RuntimeError(f'Probe failed or used fallback: {summary}, fallback={fallback_count}')
    start = time.perf_counter()
    root = runner.write_artifacts(output)
    write_seconds = time.perf_counter() - start
    raw_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    verify = verify_run(root, from_tick=runner.start_tick)
    report = {
        'kind': 'l2-s0-l1-probe-v1', 'scenario': name, 'seed': seed,
        'episode_limit_ticks': ticks, 'preset': preset_for(name),
        'instrumented': instrumented, 'cprofile': profile,
        'temporary_l1_limits_not_l2': TEMPORARY_LIMITS,
        'runtime': runtime_info(), 'definitions': runner.initial_snapshot['definition_ref'],
        'environment': {'platform': platform.platform(), 'machine': platform.machine(),
                        'logical_cpus': os.cpu_count()},
        'summary': summary, 'fallback_count': fallback_count, 'replay': verify,
        'run_seconds': elapsed, 'write_artifacts_seconds': write_seconds,
        'peak_rss_bytes_process_lifetime': raw_rss if sys.platform == 'darwin' else raw_rss * 1024,
        'record_bytes': sum(path.stat().st_size for path in root.rglob('*') if path.is_file()),
        'final_snapshot_bytes': (root / 'final-snapshot.json').stat().st_size,
        'hashes': {name: file_hash(root / name) for name in
                   ('inputs.jsonl', 'rounds.jsonl', 'events.jsonl', 'frames.jsonl', 'final-snapshot.json')},
    }
    if instrumented:
        metrics = world.metrics
        report['timing_seconds_nested'] = dict(sorted(metrics.seconds.items()))
        report['timing_calls'] = dict(sorted(metrics.calls.items()))
        report['phase_seconds_inclusive'] = dict(sorted(metrics.phase_seconds.items(), key=lambda item: int(item[0])))
        report['peak_counts_sampled_at_commits_and_input'] = dict(sorted(metrics.peak.items()))
        report['initial_next_id'] = runner.initial_snapshot['state']['execution']['next_id']
        report['final_next_id'] = runner._frame_state['execution']['next_id']
    if profiler:
        stats = pstats.Stats(profiler)
        rows = [(key, values) for key, values in stats.stats.items()]
        copy_self = sum(values[2] for (filename, _, _), values in rows
                        if Path(filename).name == 'copy.py')
        state_validation = [values for (filename, _, function), values in rows
                            if Path(filename).name == 'world_state.py' and function == 'validate_state']
        report['cprofile_summary'] = {
            'copy_py_exclusive_seconds': copy_self,
            'validate_state_cumulative_seconds': sum(values[3] for values in state_validation),
            'validate_state_calls': sum(values[1] for values in state_validation),
            'note': 'Profiler overhead applies; cumulative timings overlap other categories.',
        }
    (root / 's0-probe.json').write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                   sort_keys=True, allow_nan=False) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', choices=SCENARIOS, required=True)
    parser.add_argument('--ticks', type=int, required=True)
    parser.add_argument('--seed', type=int, default=101)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--instrumented', action='store_true')
    parser.add_argument('--cprofile', action='store_true')
    args = parser.parse_args()
    report = run_case(args.scenario, args.ticks, args.seed, args.output,
                      instrumented=args.instrumented, profile=args.cprofile)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
