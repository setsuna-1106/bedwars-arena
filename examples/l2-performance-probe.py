"""Bounded temporary L2 performance probe; it does not declare formal limits."""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import platform
import resource
import time

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_capacity import measure_l2_capacity
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner


LIMITS={'schema_version':1,'purpose':'temporary_test','active_scheduled_tasks':1024,
        'pending_intents':512,'ground_entities':512,'other_entities':128,
        'seen_messages_and_requests':50000,'work_items_per_tick':4096,
        'input_bytes_per_player_per_round':4096,'public_references_per_team':4096,
        'pending_feedback_per_player':1024}


class Timings:
    def __init__(self): self.values={}
    def wrap(self,fn,name):
        def call(*args,**kwargs):
            start=time.perf_counter_ns()
            try: return fn(*args,**kwargs)
            finally:
                elapsed=time.perf_counter_ns()-start
                entry=self.values.setdefault(name,{'calls':0,'total_ns':0,'max_ns':0})
                entry['calls']+=1; entry['total_ns']+=elapsed; entry['max_ns']=max(entry['max_ns'],elapsed)
        return call


class WorkMeter:
    """Capture the final phase's work counter only when the tick succeeds."""
    def __init__(self): self.last=None;self.peak=0;self.observed_ticks=0;self.pending=None

    def attach(self,world):
        original_intents=world._handle_intents;original_step=world.step
        def intents(tick,phase,work,budget):
            value=original_intents(tick,phase,work,budget)
            if phase==90: self.pending=value
            return value
        def step():
            self.pending=None;result=original_step()
            if type(self.pending) is not int: raise ValueError('Work meter missed the completed tick')
            self.last=self.pending;self.peak=max(self.peak,self.pending);self.observed_ticks+=1
            return result
        world._handle_intents=intents;world.step=step

    def report(self):
        return {'last':self.last,'peak':self.peak,'observed_ticks':self.observed_ticks}


class TimedPolicy:
    def __init__(self,inner,timings):
        self.inner=inner; self.name=inner.name; self.version=inner.version; self.timings=timings
    def on_start(self,context): return self.inner.on_start(context)
    def act(self,observation): return self.timings.wrap(self.inner.act,'policy_act')(observation)
    def save_session(self): return self.inner.save_session()
    def restore_session(self,state): return self.inner.restore_session(state)


def high_load(definitions):
    players={}; entities=[]
    for index,row in enumerate(definitions.scenario.data['players']):
        x=-5+(index%4)*3; z=-5+(index//4)*3; pid=row['player_id']
        players[pid]={'x':x,'z':z,'inventory':{'wooden_sword':1,'shears':1,'iron':32,'wool':32,
                      'bow':1,'arrow':8,'tnt':1},'held_item':'wooden_sword'}
        entities.append({'kind':'arrow','player_id':pid,'x':x,'z':z,'direction_x':1,'direction_z':0})
        if index<8: entities.append({'kind':'tnt','player_id':pid,'x':x,'z':z})
    ground=[{'item_key':'iron','quantity':1,'x':-5+(i%8),'z':5+(i//8)} for i in range(24)]
    return {'players':players,'entities':entities,'ground_items':ground}


def make_runner(definitions,scenario,*,instrumented,episode_limit=20000,limits=LIMITS):
    preset=None if scenario=='opening' else high_load(definitions)
    world=L2MatchEngine.create(definitions,seed=53,limits=limits,match_id=f'probe-{scenario}',preset=preset)
    match=L2MatchBoundary(world,episode_limit_ticks=episode_limit,decision_interval=1)
    timings=Timings(); policies=make_l2_script_policies(definitions)
    if instrumented:
        policies={pid:TimedPolicy(policy,timings) for pid,policy in policies.items()}
        for obj,name in ((world,'step'),(match,'open_round'),(match,'observe'),(match,'snapshot')):
            setattr(obj,name,timings.wrap(getattr(obj,name),name))
    runner=L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=250)
    return runner,timings


def sample(runner,timings,elapsed,work_meter,measure_capacity=False):
    snapshot=runner.match.snapshot(); state=snapshot['world']['state']; execution=state['execution']
    entities=Counter(item['kind'] for item in state['entities'].values())
    refs={team:len(value['instances']) for team,value in snapshot['public_references']['teams'].items()}
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if platform.system()!='Darwin': rss*=1024
    result={'tick':state['tick'],'elapsed_seconds':round(elapsed,3),'rss_peak_bytes':rss,
            'snapshot_bytes':len(json.dumps(snapshot,ensure_ascii=False,separators=(',',':')).encode()),
            'tasks':len(execution['pending_tasks']),'tasks_by_kind':dict(Counter(t['kind'] for t in execution['pending_tasks'])),
            'pending_intents':len(execution['pending_intents']),'entities':dict(entities),
            'seen_messages':len(execution['seen_messages']),
            'request_records':sum(len(value) for value in execution['request_records'].values()),
            'public_references_by_team':refs,'rounds_recorded':len(runner.rounds),'frames_recorded':len(runner.frames),
            'work_items_per_tick':None if work_meter is None else work_meter.report(),
            'timings':deepcopy(timings.values)}
    if measure_capacity:
        records={key:getattr(runner,key) for key in ('rounds','frames','external_inputs','snapshots')}
        result['capacity']=measure_l2_capacity(snapshot,records=records)
    return result


def self_check(definitions,scenario,limits,measure_work):
    plain,_=make_runner(definitions,scenario,instrumented=False,episode_limit=5,limits=limits)
    measured,_=make_runner(definitions,scenario,instrumented=True,episode_limit=5,limits=limits)
    plain.run();meter=WorkMeter() if measure_work else None
    if meter is not None: meter.attach(measured.world)
    measured.run()
    if meter is not None and meter.observed_ticks!=5: raise ValueError('Work meter missed a completed tick')
    if plain.trace()!=measured.trace(): raise ValueError('Probe changed recorded behavior')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,help='New directory for probe records')
    parser.add_argument('--scenario',choices=('opening','high-load'),default='opening')
    parser.add_argument('--wall-seconds',type=float,required=True,help='Monitoring budget, not a game time limit')
    parser.add_argument('--sample-every',type=int,default=25)
    parser.add_argument('--limits',help='Explicit temporary limits JSON; default is the probe fixture')
    parser.add_argument('--measure-work',action='store_true',help='Record deterministic work for completed ticks')
    parser.add_argument('--measure-capacity',action='store_true',help='Sample logical counts and UTF-8 sizes')
    args=parser.parse_args()
    if not 0<args.wall_seconds<=1800 or args.sample_every<1: parser.error('Invalid measurement budget')
    limits=LIMITS if args.limits is None else json.loads(Path(args.limits).read_text(encoding='utf-8'))
    definitions=load_l2_definitions(); self_check(definitions,args.scenario,limits,args.measure_work)
    root=Path(args.output); root.mkdir(parents=True,exist_ok=False)
    runner,timings=make_runner(definitions,args.scenario,instrumented=True,limits=limits)
    work_meter=WorkMeter() if args.measure_work else None;start=time.perf_counter();failure=None
    if work_meter is not None: work_meter.attach(runner.world)
    with (root/'samples.jsonl').open('x',encoding='utf-8') as stream:
        def write_sample():
            value=sample(runner,timings,time.perf_counter()-start,work_meter,args.measure_capacity)
            stream.write(json.dumps(value,ensure_ascii=False,allow_nan=False)+'\n');stream.flush()
        write_sample()
        try:
            while time.perf_counter()-start<args.wall_seconds and not (runner.terminated or runner.truncated):
                runner.decision_step()
                if runner.match.state['tick']%args.sample_every==0: write_sample()
        except Exception as error:
            failure={'type':type(error).__name__,'message':str(error)}
        write_sample()
    elapsed=time.perf_counter()-start
    if failure is None and not (runner.terminated or runner.truncated):
        with (root/'checkpoint.json').open('x',encoding='utf-8') as out:
            json.dump(runner.checkpoint(),out,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    else:
        runner.write_trace(root/'trace')
    summary={'scenario':args.scenario,'purpose':'temporary_test','limits':limits,'wall_budget_seconds':args.wall_seconds,
             'elapsed_seconds':round(elapsed,3),'monitor_stopped':failure is None and not (runner.terminated or runner.truncated),
             'game_summary':runner.summary(),'failure':failure,'timings':timings.values,
             'work_items_per_tick':None if work_meter is None else work_meter.report(),
             'capacity_measurement':args.measure_capacity,
             'limitations':['Sampling is periodic; transient structure maxima may be missed.',
                            'Work counts cover completed ticks only; the meter adds some overhead.',
                            'Monitoring overhead and concurrent system load affect elapsed time.']}
    (root/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2)); return 1 if failure else 0


if __name__=='__main__': raise SystemExit(main())
