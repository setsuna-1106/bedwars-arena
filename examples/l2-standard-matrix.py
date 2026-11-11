"""Prepare the L2 24-case matrix and launch at most one selected case.

Planning does not start a match. A case is run only when explicitly selected;
wall-clock budget and batching are outside this tool and remain user decisions.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import l2_definition_ref, load_formal_l2_limits
from bedwars_arena.core.world_state import runtime_info


DRIVER = Path(__file__).with_name('l2-standard-trial.py')
BASELINE = ('builder', 'defender', 'raider')


def digest(data):
    return sha256(data).hexdigest()


def make_plan(seeds, driver_bytes):
    if (len(seeds) != 2 or len(set(seeds)) != 2 or
            any(type(seed) is not int or not 0 <= seed < 2**64 for seed in seeds)):
        raise ValueError('Exactly two distinct unsigned 64-bit seeds are required')
    definitions = load_l2_definitions()
    limits = load_formal_l2_limits()
    reference = l2_definition_ref(definitions)
    if limits['formal_definition_ref'] != reference:
        raise ValueError('The registered execution limits do not match the standard definitions')
    teams = [team['team_id'] for team in definitions.map.data['teams']]
    roster = definitions.scenario.data['players']
    cases = []
    for seed in seeds:
        for focus in teams:
            for rotation in range(3):
                rotated = BASELINE[rotation:] + BASELINE[:rotation]
                roles = {team: list(rotated if team == focus else BASELINE) for team in teams}
                policies = make_l2_script_policies(definitions, roles_by_team=roles)
                role_by_player = {}
                for team in teams:
                    players = [entry['player_id'] for entry in roster if entry['team_id'] == team]
                    role_by_player.update(zip(players, roles[team]))
                cases.append({'name': f's{seed}-{focus}-r{rotation}', 'seed': seed,
                              'focus_team': focus, 'seat_rotation': rotation,
                              'roles_by_team': roles, 'role_by_player': role_by_player,
                              'policies': {pid: {'name': policy.name, 'version': policy.version}
                                           for pid, policy in policies.items()}})
    return {'kind': 'bedwars-l2-standard-matrix-plan', 'schema_version': 1,
            'runtime': runtime_info(), 'definition_ref': reference, 'seeds': list(seeds),
            'limits': limits, 'driver_sha256': digest(driver_bytes),
            'episode_limit_ticks': 20000, 'decision_interval': 1,
            'snapshot_every': 500, 'checkpoint_every': 500, 'progress_every': 50,
            'preset': None, 'cases': cases}


def prepare(root, seeds):
    driver_bytes = DRIVER.read_bytes()
    plan = make_plan(seeds, driver_bytes)
    root.mkdir(parents=True, exist_ok=False)
    (root / 'trial-driver.py').write_bytes(driver_bytes)
    (root / 'limits.json').write_text(json.dumps(plan['limits'], ensure_ascii=False, indent=2,
                                                allow_nan=False) + '\n', encoding='utf-8')
    (root / 'matrix-plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2,
                                                     allow_nan=False) + '\n', encoding='utf-8')
    return plan


def validated_plan(root):
    root = root.resolve()
    plan = json.loads((root / 'matrix-plan.json').read_text(encoding='utf-8'))
    driver_bytes = (root / 'trial-driver.py').read_bytes()
    # Reconstruct the entire plan rather than trusting edited role assignments,
    # versions or a changed runtime. The copied driver stays frozen with it.
    if plan != make_plan(plan['seeds'], driver_bytes):
        raise ValueError('Matrix plan, driver or runtime does not match the original configuration')
    if json.loads((root / 'limits.json').read_text(encoding='utf-8')) != plan['limits']:
        raise ValueError('Matrix execution limits do not match the plan')
    return plan


def case_command(root, name, output, resume=None):
    root = root.resolve()
    plan = validated_plan(root)
    driver = root / 'trial-driver.py'
    matches = [case for case in plan['cases'] if case['name'] == name]
    if len(matches) != 1:
        raise ValueError('Unknown matrix case')
    case = matches[0]
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError('Case output must not already exist')
    command = [sys.executable, '-u', str(driver), '--limits', str(root / 'limits.json'),
               '--output', str(output), '--seed', str(case['seed']),
               '--focus-team', case['focus_team'], '--seat-rotation', str(case['seat_rotation']),
               '--episode-limit', str(plan['episode_limit_ticks']),
               '--snapshot-every', str(plan['snapshot_every']),
               '--checkpoint-every', str(plan['checkpoint_every']),
               '--progress-every', str(plan['progress_every'])]
    if resume is not None:
        command.extend(('--resume', str(Path(resume).resolve())))
    return command


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    plan = commands.add_parser('plan', help='create a frozen 24-case plan without running')
    plan.add_argument('output', type=Path, help='new plan directory')
    plan.add_argument('--seeds', type=int, nargs=2, default=(53, 71), metavar=('FIRST', 'SECOND'))
    run = commands.add_parser('case', help='run exactly one explicitly selected case')
    run.add_argument('plan', type=Path)
    run.add_argument('case_name')
    run.add_argument('--output', required=True, type=Path, help='new directory for this attempt')
    run.add_argument('--resume', type=Path, help='matching active checkpoint from an earlier attempt')
    run.add_argument('--dry-run', action='store_true', help='check the plan and print the command only')
    args = parser.parse_args(argv)
    try:
        if args.command == 'plan':
            value = prepare(args.output, args.seeds)
            print(json.dumps({'plan': str(args.output.resolve()), 'cases': len(value['cases']),
                              'seeds': value['seeds'], 'started_games': 0}, ensure_ascii=False, indent=2))
            return 0
        command = case_command(args.plan, args.case_name, args.output, args.resume)
        if args.dry_run:
            print(json.dumps({'command': command, 'started_games': 0}, ensure_ascii=False, indent=2))
            return 0
        return subprocess.run(command, check=False).returncode
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f'Matrix preparation failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
