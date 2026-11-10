"""Measure trace export allocations using a real short L2 episode."""
import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import time
import tracemalloc

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner


def measured(action):
    gc.collect();tracemalloc.start();start=time.perf_counter()
    try:
        value=action();elapsed=time.perf_counter()-start
        _,peak=tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return value,{'seconds':elapsed,'peak_traced_bytes':peak}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limits',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--ticks',type=int,default=50)
    args=parser.parse_args()
    if args.ticks<1:parser.error('ticks must be positive')
    limits=json.loads(Path(args.limits).read_text(encoding='utf-8'))
    definitions=load_l2_definitions()
    world=L2MatchEngine.create(definitions,seed=139,limits=limits,match_id='trace-export-benchmark')
    runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=args.ticks),
                         make_l2_script_policies(definitions),soft_timeout_ms=10000,snapshot_interval_ticks=10)
    runner.run()
    if not runner.truncated or runner.terminated:raise ValueError('Benchmark episode ended unexpectedly')
    def old_export():
        record=runner.trace()
        return (json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode()
    old,old_measure=measured(old_export);expected=sha256(old).hexdigest();size=len(old);del old
    with tempfile.TemporaryDirectory(prefix='l2-export-benchmark-') as directory:
        target,new_measure=measured(lambda:runner.write_trace(Path(directory)/'trace'))
        actual=sha256((target/'trace.json').read_bytes()).hexdigest()
        if actual!=expected:raise ValueError('Streamed export differs from the detached encoding')
        replay=verify_trace(read_trace(target),definitions)
    result={'runtime':runtime_info(),'ticks':args.ticks,'trace_utf8_bytes':size,'sha256':expected,
            'detached_export':old_measure,'streamed_export':new_measure,'replay':replay,
            'note':'Peak values are Python allocations traced during export, not process RSS; '
                   'runner history and replay reading remain in memory.'}
    output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
