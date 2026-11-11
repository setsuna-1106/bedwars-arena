"""Run the adopted first L2 measurement budget as two sequential probes."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,help='New directory for both measurement runs')
    parser.add_argument('--wall-seconds',type=float,default=1800,help='Total planned monitoring budget')
    parser.add_argument('--sample-every',type=int,default=25)
    parser.add_argument('--limits',help='Explicit temporary limits JSON for both runs')
    parser.add_argument('--measure-work',action='store_true',help='Record deterministic work for completed ticks')
    parser.add_argument('--measure-capacity',action='store_true',help='Sample logical counts and UTF-8 sizes')
    parser.add_argument('--measure-geometry',action='store_true',help='Count visibility and geometry work')
    args=parser.parse_args()
    if not 0<args.wall_seconds<=1800 or args.sample_every<1: parser.error('Invalid suite budget')
    root=Path(args.output);root.mkdir(parents=True,exist_ok=False)
    probe=Path(__file__).with_name('l2-performance-probe.py');start=time.perf_counter();results=[]
    for scenario in ('opening','high-load'):
        command=[sys.executable,str(probe),'--output',str(root/scenario),'--scenario',scenario,
                 '--wall-seconds',str(args.wall_seconds/2),'--sample-every',str(args.sample_every)]
        if args.limits: command.extend(['--limits',args.limits])
        if args.measure_work: command.append('--measure-work')
        if args.measure_capacity: command.append('--measure-capacity')
        if args.measure_geometry: command.append('--measure-geometry')
        with (root/f'{scenario}.log').open('x',encoding='utf-8') as output:
            result=subprocess.run(command,stdout=output,stderr=subprocess.STDOUT,check=False)
        results.append({'scenario':scenario,'exit_code':result.returncode,'log':str((root/f'{scenario}.log').resolve())})
    purpose='temporary_test' if args.limits is None else json.loads(Path(args.limits).read_text(encoding='utf-8'))['purpose']
    summary={'planned_wall_seconds':args.wall_seconds,'elapsed_seconds':round(time.perf_counter()-start,3),
             'purpose':purpose,'scenarios':results,
             'note':'Probe setup, a final tick and checkpoint serialization can exceed the planned window.'}
    (root/'suite-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2));return int(any(item['exit_code'] for item in results))


if __name__=='__main__': raise SystemExit(main())
