"""Project information, definition validation and simulation commands."""

import argparse
import importlib.util
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from bedwars_arena import __version__
from bedwars_arena.core.definitions import L1DefinitionError, load_l1_definitions


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command-line interface."""
    parser = argparse.ArgumentParser(
        prog="bedwars-arena",
        description="BedWars Arena L1/L2 实验对局和定义校验入口。",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    info = commands.add_parser("info", help="显示项目版本与实现状态")
    info.add_argument("--json", action="store_true", help="输出 JSON")
    validate = commands.add_parser("validate-l1", help="校验 L1 规则、地图和初始场景")
    validate.add_argument("--profile", help="规则 JSON 路径；省略时使用内置档案")
    validate.add_argument("--map", dest="map_path", help="地图 JSON 路径；省略时使用内置地图")
    validate.add_argument("--scenario", help="场景 JSON 路径；省略时使用内置场景")
    validate.add_argument("--json", action="store_true", help="输出 JSON")
    validate_l2 = commands.add_parser('validate-l2', help='校验 L2 定义，不启动对局')
    validate_l2.add_argument('--profile', help='规则 JSON 路径')
    validate_l2.add_argument('--map', dest='map_path', help='地图 JSON 路径')
    validate_l2.add_argument('--scenario', help='场景 JSON 路径')
    validate_l2.add_argument('--json', action='store_true', help='输出 JSON')
    def add_run_options(command):
        command.add_argument('--seed',type=int,default=101,help='64 位非负种子')
        command.add_argument('--red',choices=('attack','defend'),default='attack')
        command.add_argument('--blue',choices=('attack','defend'),default='defend')
        command.add_argument('--decision-interval',type=int,default=1,help='每次决策后逐 tick 推进次数')
        command.add_argument('--episode-limit',type=int,help='外部 episode 上限 tick')
        command.add_argument('--profile',help='自定义 L1 规则 JSON')
        command.add_argument('--map',dest='map_path',help='自定义固定地图 JSON')
        command.add_argument('--scenario',help='自定义场景 JSON')
        command.add_argument('--preset',help='训练预置 JSON；省略为标准对局')
        command.add_argument('--output',help='必须尚不存在的记录目录')
        command.add_argument('--progress-every',type=int,default=0,help='每隔多少 tick 在 stderr 显示进度，0 为关闭')
        command.add_argument('--json',action='store_true',help='输出 JSON 摘要')
    run=commands.add_parser('run-l1',help='运行一局 L1 2v2 并保存记录')
    add_run_options(run)
    run_l2=commands.add_parser('run-l2',help='运行一局 L2 四队对局，或显式运行短诊断')
    run_l2.add_argument('--output',required=True,help='必须尚不存在的记录目录')
    run_l2.add_argument('--diagnostic',action='store_true',help='显式选择最多 8 tick 的临时短诊断')
    run_l2.add_argument('--seed',type=int,default=53)
    run_l2.add_argument('--episode-limit',type=int,help='episode 外部上限 tick')
    run_l2.add_argument('--decision-interval',type=int,default=1)
    run_l2.add_argument('--snapshot-every',type=int,default=500)
    run_l2.add_argument('--checkpoint-every',type=int,default=500)
    run_l2.add_argument('--progress-every',type=int,default=0)
    run_l2.add_argument('--soft-timeout-ms',type=int,default=10000)
    run_l2.add_argument('--focus-team')
    run_l2.add_argument('--seat-rotation',type=int,choices=(0,1,2),default=0)
    run_l2.add_argument('--profile')
    run_l2.add_argument('--map',dest='map_path')
    run_l2.add_argument('--scenario')
    run_l2.add_argument('--limits',help='仅短诊断可使用的 temporary_test 容量 JSON')
    run_l2.add_argument('--preset',help='仅短诊断可使用的初始预置 JSON')
    run_l2.add_argument('--resume',help='兼容的活动 Runner 检查点')
    run_l2.add_argument('--stop-after',type=int,help='在决策边界保存检查点并停止')
    run_l2.add_argument('--json',action='store_true',help='输出 JSON 摘要')
    batch=commands.add_parser('batch-l1',help='运行多局 L1 2v2 并保存记录')
    add_run_options(batch)
    batch.add_argument('--games',type=int,default=2,help='对局数量；逐局递增 seed')
    replay=commands.add_parser('replay-l1',help='按输入重放并逐 tick 校验记录')
    replay.add_argument('record',help='P7 对局记录目录')
    replay.add_argument('--from-tick',type=int,help='从已索引的完整快照恢复；默认从起始边界')
    replay.add_argument('--html',help='校验通过后导出独立 HTML 回放；不能覆盖已有文件')
    replay.add_argument('--json',action='store_true',help='输出 JSON 报告')
    replay_l2=commands.add_parser('replay-l2',help='重放 L2 内部记录，可导出本地诊断回放')
    replay_l2.add_argument('record',help='L2 内部 trace 目录')
    replay_l2.add_argument('--from-tick',type=int,help='从已索引完整快照验证后缀；默认验证全部')
    replay_l2.add_argument('--html',help='完整重放通过后导出独立 HTML；不能覆盖已有文件')
    replay_l2.add_argument('--runtime-python',help='用指定的兼容 Python 环境重放旧运行时记录')
    replay_l2.add_argument('--json',action='store_true',help='输出 JSON 报告')
    train=commands.add_parser('train-l1',help='使用共享参数 PPO 采样、更新、评估并保存检查点')
    train.add_argument('--output',required=True,help='必须尚不存在的训练记录目录')
    train.add_argument('--resume',help='从完整训练检查点继续')
    train.add_argument('--seed',type=int,help='训练 RNG 的 64 位种子；新训练默认 2026')
    train.add_argument('--episode-limit',type=int,help='外部 episode tick 上限')
    train.add_argument('--decision-interval',type=int,help='每次决策后逐 tick 推进次数')
    train.add_argument('--opponent',choices=('attack','defend'),help='固定脚本对手；默认 defend')
    train.add_argument('--preset',help='可选训练预置 JSON')
    train.add_argument('--profile',help='规则 JSON 路径')
    train.add_argument('--map',dest='map_path',help='固定地图 JSON 路径')
    train.add_argument('--scenario',help='初始场景 JSON 路径')
    train.add_argument('--episodes-per-update',type=int,default=2)
    train.add_argument('--updates',type=int,default=1)
    train.add_argument('--eval-games',type=int,default=2,help='每个模型的评估局数；0 或偶数')
    train.add_argument('--eval-seed',type=int,default=1001)
    train.add_argument('--json',action='store_true',help='输出 JSON 报告')
    train_l2=commands.add_parser('train-l2',help='在显式临时容量下训练 L2 三人共享 PPO')
    train_l2.add_argument('--output',required=True,help='必须尚不存在的训练记录目录')
    train_l2.add_argument('--limits',help='明确标记 temporary_test 的容量 JSON；新训练必填')
    train_l2.add_argument('--episode-limit',type=int,help='外部 episode tick 上限；新训练必填')
    train_l2.add_argument('--seed',type=int,help='新训练 RNG 种子；默认 2026')
    train_l2.add_argument('--decision-interval',type=int,help='每次决策后逐 tick 推进次数')
    train_l2.add_argument('--soft-timeout-ms',type=int,help='策略软超时；默认 10000 ms')
    train_l2.add_argument('--preset',help='可选训练预置 JSON')
    train_l2.add_argument('--resume',help='从 L2 完整训练检查点继续')
    train_l2.add_argument('--profile',help='规则 JSON 路径')
    train_l2.add_argument('--map',dest='map_path',help='固定地图 JSON 路径')
    train_l2.add_argument('--scenario',help='初始场景 JSON 路径')
    train_l2.add_argument('--updates',type=int,default=1)
    train_l2.add_argument('--episodes-per-update',type=int,default=1)
    train_l2.add_argument('--epochs',type=int,help='每次 PPO 更新轮数')
    train_l2.add_argument('--minibatch-size',type=int,help='PPO 小批量大小')
    train_l2.add_argument('--eval-games',type=int,default=1)
    train_l2.add_argument('--eval-seed',type=int,default=1001)
    train_l2.add_argument('--json',action='store_true',help='输出 JSON 报告')
    args = parser.parse_args(argv)

    if args.command == "info":
        metadata = {
            "name": "BedWars Arena",
            "version": __version__,
            "stage": "l2_s7",
            "team_state_available": True,
            "l1_definitions_available": True,
            "l2_definitions_available": True,
            "l2_boundary_available": True,
            "l2_local_observation_available": True,
            "l2_simulation_available": True,
            "simulation_available": True,
            "training_implemented": True,
            "training_dependency_available": importlib.util.find_spec('numpy') is not None,
        }
        if args.json:
            print(json.dumps(metadata, ensure_ascii=False, indent=2))
        else:
            print(f"BedWars Arena {__version__}")
            print("阶段：L1/L2 对局、回放与训练闭环可用；验收范围见项目文档。训练需要可选依赖。")
        return 0

    if args.command == 'validate-l2':
        from bedwars_arena.core.l2_definitions import (L2DefinitionError, load_l2_definitions,
                                                      require_l2_handlers)
        try:
            definitions = load_l2_definitions(profile_path=args.profile, map_path=args.map_path,
                                              scenario_path=args.scenario)
        except L2DefinitionError as error:
            parser.exit(2, f'L2 定义校验失败：{error}\n')
        try:
            require_l2_handlers(definitions)
        except L2DefinitionError:
            simulation_available = False
        else:
            simulation_available = True
        result = {'valid':True, 'simulation_available':simulation_available,
                  'definitions':{name:{'id':definition.id, 'version':definition.version,
                                       'sha256':definition.sha256}
                                 for name in ('profile','map','scenario')
                                 for definition in (getattr(definitions, name),)}}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print('L2 定义校验通过；' + ('已登记的标准对局可用。' if simulation_available else
                                  '该定义未登记用于标准对局。'))
            for name, definition in result['definitions'].items():
                print(f"{name}: {definition['id']} v{definition['version']}  sha256={definition['sha256']}")
        return 0

    if args.command == "validate-l1":
        try:
            definitions = load_l1_definitions(profile_path=args.profile, map_path=args.map_path,
                                              scenario_path=args.scenario)
        except L1DefinitionError as error:
            parser.exit(2, f"L1 定义校验失败：{error}\n")
        result = {"valid": True, "simulation_available": True,
                  "definitions": {name: {"id": definition.id, "version": definition.version,
                                          "sha256": definition.sha256}
                                  for name in ("profile", "map", "scenario")
                                  for definition in (getattr(definitions, name),)}}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print("L1 定义校验通过；可通过 run-l1 启动对局。")
            for name, definition in result["definitions"].items():
                print(f"{name}: {definition['id']} v{definition['version']}  sha256={definition['sha256']}")
        return 0

    if args.command == 'run-l2':
        from bedwars_arena.core.l2_definitions import L2DefinitionError
        from bedwars_arena.runner.l2_run import run_l2
        try:
            limit=args.episode_limit if args.episode_limit is not None else (8 if args.diagnostic else 20000)
            result,code=run_l2(output=args.output,diagnostic=args.diagnostic,seed=args.seed,
                episode_limit_ticks=limit,decision_interval=args.decision_interval,
                snapshot_every=args.snapshot_every,checkpoint_every=args.checkpoint_every,
                progress_every=args.progress_every,soft_timeout_ms=args.soft_timeout_ms,
                focus_team=args.focus_team,seat_rotation=args.seat_rotation,profile_path=args.profile,
                map_path=args.map_path,scenario_path=args.scenario,limits_path=args.limits,
                preset_path=args.preset,resume=args.resume,stop_after=args.stop_after)
            print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
            return code
        except (ValueError,TypeError,KeyError,OSError,L2DefinitionError) as error:
            parser.exit(2,f'L2 运行失败：{error}\n')

    if args.command == 'replay-l1':
        from bedwars_arena.replay.verify import ReplayMismatch, verify_run
        try:
            result=verify_run(args.record,from_tick=args.from_tick)
            if args.html:
                from bedwars_arena.replay.viewer import export_viewer
                result['html']=str(export_viewer(args.record,args.html).resolve())
            print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
            return 0
        except ReplayMismatch as error:
            result={'valid':False,'tick':error.tick,'path':error.path,
                    'expected':error.expected,'actual':error.actual}
            print(json.dumps(result,ensure_ascii=False,indent=2,default=repr),file=sys.stderr)
            return 1
        except (ValueError,OSError,L1DefinitionError) as error:
            parser.exit(2,f'重放失败：{error}\n')

    if args.command == 'replay-l2':
        from bedwars_arena.replay.verify import ReplayMismatch
        try:
            if args.runtime_python:
                # The user selects the interpreter; never choose executable code
                # from a trace. Isolated mode ignores ambient PYTHONPATH so that
                # the selected environment verifies its own runtime identity.
                import subprocess
                command=[args.runtime_python,'-I','-m','bedwars_arena','replay-l2',args.record]
                if args.from_tick is not None: command.extend(['--from-tick',str(args.from_tick)])
                if args.html is not None: command.extend(['--html',args.html])
                if args.json: command.append('--json')
                completed=subprocess.run(command,check=False)
                return completed.returncode if completed.returncode>=0 else 128-completed.returncode
            from bedwars_arena.replay.l2_verify import read_trace, verify_trace
            trace=read_trace(args.record)
            if args.html:
                from bedwars_arena.replay.l2_viewer import build_l2_viewer_data, _write_l2_viewer
                data=build_l2_viewer_data(trace)
                result=(data['verification'] if args.from_tick is None else
                        verify_trace(trace,from_tick=args.from_tick))
                result['html']=str(_write_l2_viewer(data,args.html).resolve())
                result['html_verified_from_tick']=data['verification']['verified_from_tick']
            else:
                result=verify_trace(trace,from_tick=args.from_tick)
            print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
            return 0
        except ReplayMismatch as error:
            result={'valid':False,'tick':error.tick,'path':error.path,
                    'expected':error.expected,'actual':error.actual}
            print(json.dumps(result,ensure_ascii=False,indent=2,default=repr),file=sys.stderr)
            return 1
        except (ValueError,OSError) as error:
            parser.exit(2,f'L2 重放失败：{error}\n')

    if args.command == 'train-l2':
        try:
            from bedwars_arena.training.l2_run import run_l2_training
        except ModuleNotFoundError as error:
            if error.name=='numpy': parser.exit(2,'训练需要可选依赖：pip install "bedwars-arena[training]"\n')
            raise
        from bedwars_arena.core.definitions import _read_json
        from bedwars_arena.core.l2_definitions import load_l2_definitions
        try:
            definitions=load_l2_definitions(profile_path=args.profile,map_path=args.map_path,scenario_path=args.scenario)
            limits=None if args.limits is None else _read_json(Path(args.limits))
            preset=None if args.preset is None else _read_json(Path(args.preset))
            result=run_l2_training(definitions,output=args.output,seed=args.seed,limits=limits,
                episode_limit_ticks=args.episode_limit,decision_interval=args.decision_interval,
                soft_timeout_ms=args.soft_timeout_ms,preset=preset,resume=args.resume,updates=args.updates,
                episodes_per_update=args.episodes_per_update,eval_games=args.eval_games,eval_seed=args.eval_seed,
                epochs=args.epochs,minibatch_size=args.minibatch_size)
            print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False));return 0
        except (ValueError,OSError) as error:
            parser.exit(2,f'L2 训练失败：{error}\n')

    if args.command == 'train-l1':
        try:
            from bedwars_arena.training.run import run_training
        except ModuleNotFoundError as error:
            if error.name=='numpy':parser.exit(2,'训练需要可选依赖：pip install "bedwars-arena[training]"\n')
            raise
        try:
            definitions=load_l1_definitions(profile_path=args.profile,map_path=args.map_path,scenario_path=args.scenario)
            result=run_training(definitions,output=args.output,seed=args.seed,episode_limit_ticks=args.episode_limit,
                                decision_interval=args.decision_interval,opponent=args.opponent,preset_path=args.preset,
                                resume=args.resume,episodes_per_update=args.episodes_per_update,updates=args.updates,
                                eval_games=args.eval_games,eval_seed=args.eval_seed)
            print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
            return 0
        except (ValueError,OSError,L1DefinitionError) as error:
            parser.exit(2,f'训练失败：{error}\n')

    if args.command in ('run-l1','batch-l1'):
        from bedwars_arena.agents.scripts import EconomicAttacker, DefensiveCounterattacker
        from bedwars_arena.core.definitions import _read_json
        from bedwars_arena.core.world import WorldEngine
        from bedwars_arena.runner.match import MatchRunner
        from uuid import uuid4
        try:
            definitions=load_l1_definitions(profile_path=args.profile,map_path=args.map_path,scenario_path=args.scenario)
            preset=None if args.preset is None else _read_json(Path(args.preset))
            games=1 if args.command=='run-l1' else args.games
            if args.progress_every < 0:
                raise ValueError('progress-every 必须非负')
            if type(games) is not int or not 1 <= games <= 10000:
                raise ValueError('games 必须为 1–10000')
            if not 0 <= args.seed < 2**64 or args.seed+games-1 >= 2**64:
                raise ValueError('seed 必须为无符号 64 位整数，批量种子不能溢出')
            classes={'attack':EconomicAttacker,'defend':DefensiveCounterattacker}
            root=Path(args.output) if args.output else Path('artifacts')/f'l1-{uuid4().hex}'
            if args.command=='batch-l1':
                root.mkdir(parents=True,exist_ok=False)
            summaries=[]
            for index in range(games):
                world=WorldEngine.create(definitions,seed=args.seed+index,preset=preset)
                teams=[team['team_id'] for team in definitions.map.data['teams']]
                policies={entry['player_id']:classes[args.red if entry['team_id']==teams[0] else args.blue]()
                          for entry in definitions.scenario.data['players']}
                runner=MatchRunner(world,policies,decision_interval=args.decision_interval,
                                   episode_limit_ticks=args.episode_limit)
                try:
                    while not (runner.terminated or runner.truncated):
                        runner.decision_step()
                        tick=runner.world.state['tick']
                        if args.progress_every and tick % args.progress_every == 0:
                            print(f'对局 {index+1}/{games}: tick {tick}',file=sys.stderr,flush=True)
                    summary=runner.summary()
                except Exception:
                    summary=runner.summary()
                output=root if args.command=='run-l1' else root/f'game-{index+1:04d}'
                runner.write_artifacts(output)
                summary['output']=str(output.resolve())
                summaries.append(summary)
            result=summaries[0] if args.command=='run-l1' else {'games':summaries,
                'terminated':sum(x['terminated'] for x in summaries),'truncated':sum(x['truncated'] for x in summaries),
                'failures':sum(x['failure'] is not None for x in summaries)}
            if args.command=='batch-l1':
                (root/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
            print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
            return 1 if any(summary['failure'] is not None for summary in summaries) else 0
        except (ValueError,OSError,L1DefinitionError) as error:
            parser.exit(2,f'L1 运行失败：{error}\n')

    parser.print_help()
    return 0
