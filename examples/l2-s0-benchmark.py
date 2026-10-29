"""Run paired, isolated L1 S0 probes within an explicit wall-clock budget."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='new parent directory')
    parser.add_argument('--ticks', type=int, required=True, help='explicit external limit per case')
    parser.add_argument('--budget-seconds', type=float, required=True, help='total real-time ceiling')
    parser.add_argument('--seed', type=int, default=101)
    args = parser.parse_args()
    if args.ticks < 1 or not 0 < args.budget_seconds <= 1800:
        parser.error('ticks must be positive and budget-seconds in (0, 1800]')
    args.output.mkdir(parents=True, exist_ok=False)
    probe = Path(__file__).with_name('l2-s0-probe.py').resolve()
    started = time.monotonic()
    comparisons = []
    for scenario in ('standard', 'entity_dense', 'continuous'):
        results = {}
        for mode in ('plain', 'profiled'):
            remaining = args.budget_seconds - (time.monotonic() - started)
            if remaining <= 0:
                raise TimeoutError('S0 wall-clock budget exhausted before the next case')
            target = args.output / f'{scenario}-{mode}'
            command = [sys.executable, str(probe), '--scenario', scenario, '--ticks', str(args.ticks),
                       '--seed', str(args.seed), '--output', str(target)]
            if mode == 'profiled':
                command.extend(('--instrumented', '--cprofile'))
            print(f'{scenario} {mode}: {args.ticks} ticks', flush=True)
            try:
                result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=remaining)
            except subprocess.CalledProcessError as error:
                raise RuntimeError(f'{scenario} {mode} failed: {error.stderr}') from error
            except subprocess.TimeoutExpired as error:
                raise TimeoutError(f'S0 wall-clock budget exhausted during {scenario} {mode}') from error
            results[mode] = json.loads(result.stdout)
        if results['plain']['hashes'] != results['profiled']['hashes']:
            raise ValueError(f'{scenario}: profiling changed recorded behavior')
        comparisons.append({
            'scenario': scenario, 'identical_record_hashes': results['plain']['hashes'],
            'plain_run_seconds': results['plain']['run_seconds'],
            'profiled_run_seconds': results['profiled']['run_seconds'],
            'both_replayed': results['plain']['replay']['valid'] and results['profiled']['replay']['valid'],
        })
    document = {
        'kind': 'l2-s0-paired-benchmark-v1', 'seed': args.seed, 'ticks_per_case': args.ticks,
        'wall_budget_seconds': args.budget_seconds, 'elapsed_seconds': time.monotonic() - started,
        'probe_script_sha256': sha256(probe.read_bytes()).hexdigest(), 'comparisons': comparisons,
    }
    (args.output / 'comparison.json').write_text(json.dumps(document, ensure_ascii=False, indent=2,
                                                           sort_keys=True, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
