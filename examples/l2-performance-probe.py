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
from bedwars_arena.core.l2_capacity import TRANSACTION_FIELDS, measure_l2_capacity, transaction_usage
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.terrain import Terrain
from bedwars_arena.interfaces import l2_visibility
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.interfaces.l2_visibility import L2Visibility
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


class TransactionMeter:
    """Measure attempted and successful internal batches without changing them."""
    _missing=object()

    def __init__(self):
        self.attempted=0;self.successful=0;self.failed=0;self.unmeasured=0
        self.peak_attempted={name:0 for name in TRANSACTION_FIELDS}
        self.peak_successful={name:0 for name in TRANSACTION_FIELDS}
        self._world=None;self._previous=None

    def attach(self,world):
        if self._world is not None: raise ValueError('Transaction meter is already active')
        original=world._commit;self._world=world
        self._previous=world.__dict__.get('_commit',self._missing)
        def commit(plan):
            self.attempted+=1
            try: usage=transaction_usage(plan)
            except Exception:
                self.unmeasured+=1;usage=None
            if usage is not None:
                for name,value in usage.items():self.peak_attempted[name]=max(self.peak_attempted[name],value)
            try: result=original(plan)
            except Exception:
                self.failed+=1
                raise
            self.successful+=1
            if usage is not None:
                for name,value in usage.items():self.peak_successful[name]=max(self.peak_successful[name],value)
            return result
        world._commit=commit

    def close(self):
        if self._world is not None:
            if self._previous is self._missing:delattr(self._world,'_commit')
            else:self._world._commit=self._previous
            self._world=None;self._previous=None

    def report(self):
        return {'attempted':self.attempted,'successful_batches':self.successful,'failed_batches':self.failed,
                'unmeasured':self.unmeasured,'peak_attempted':dict(self.peak_attempted),
                'peak_successful':dict(self.peak_successful)}


class WorldGeometryMeter:
    """Read the engine's schema-5 geometry counters for completed ticks."""
    _missing=object()

    def __init__(self):
        self.completed_ticks=0;self.last=None;self.peak_total=0;self.peak_counts={}
        self._world=None;self._previous=None

    def attach(self,world):
        if self._world is not None:raise ValueError('World geometry meter is already active')
        if 'geometry_work_per_tick' not in world._budget():raise ValueError('Schema 5 geometry limit is required')
        original=world.step;self._world=world;self._previous=world.__dict__.get('step',self._missing)
        def step():
            result=original();report=deepcopy(world._last_geometry_work)
            self.completed_ticks+=1;self.last=report;self.peak_total=max(self.peak_total,report['total'])
            for name,value in report['counts'].items():self.peak_counts[name]=max(self.peak_counts.get(name,0),value)
            return result
        world.step=step

    def close(self):
        if self._world is not None:
            if self._previous is self._missing:delattr(self._world,'step')
            else:self._world.step=self._previous
            self._world=None;self._previous=None

    def report(self):
        return {'completed_ticks':self.completed_ticks,'last':deepcopy(self.last),
                'peak_total':self.peak_total,'peak_counts':dict(self.peak_counts)}


class ObservationGeometryMeter:
    """Read schema-6 geometry counts for each successfully opened round."""
    _missing=object()

    def __init__(self):
        self.completed_rounds=0;self.last=None;self.peak_total=0;self.peak_counts={}
        self._match=None;self._previous=None

    def attach(self,match):
        if self._match is not None:raise ValueError('Observation geometry meter is already active')
        if 'observation_geometry_work_per_round' not in match._published_state()['execution_limits']:
            raise ValueError('Schema 6 observation geometry limit is required')
        original=match.open_round;self._match=match;self._previous=match.__dict__.get('open_round',self._missing)
        def open_round(round_id):
            result=original(round_id);report=deepcopy(match._last_observation_geometry)
            self.completed_rounds+=1;self.last=report;self.peak_total=max(self.peak_total,report['total'])
            for name,value in report['counts'].items():self.peak_counts[name]=max(self.peak_counts.get(name,0),value)
            return result
        match.open_round=open_round

    def close(self):
        if self._match is not None:
            if self._previous is self._missing:delattr(self._match,'open_round')
            else:self._match.open_round=self._previous
            self._match=None;self._previous=None

    def report(self):
        return {'completed_rounds':self.completed_rounds,'last':deepcopy(self.last),
                'peak_total':self.peak_total,'peak_counts':dict(self.peak_counts)}


class GeometryMeter:
    """Count deterministic geometry work in this single-process probe only."""
    _active=False
    _missing=object()
    _keys=('visibility_queries','observer_checks_upper','line_of_sight_calls',
           'obstacle_candidates','support_calls','ground_cells_upper')

    def __init__(self):
        self.mode=None;self.current=self._empty();self.last=None;self.peak=self._empty();self.completed_ticks=0
        self._original=None;self._instances=None

    @classmethod
    def _empty(cls):
        return {mode:{key:0 for key in cls._keys} for mode in ('observation','world')}

    def attach(self,world,match):
        if GeometryMeter._active: raise ValueError('Geometry meter is already active')
        GeometryMeter._active=True
        self._original=(Terrain.obstacles,Terrain.supported,Terrain.line_of_sight,
                        L2Visibility.visible,l2_visibility.scan_visible_rectangles,l2_visibility.scan_visible_points)
        self._instances=[(obj,name,obj.__dict__.get(name,self._missing))
                         for obj,name in ((match,'open_round'),(match,'observe'),(world,'step'))]
        obstacles,supported,line_of_sight,visible,native_scan,native_points=self._original
        def counted_obstacles(terrain):
            result=obstacles(terrain)
            if self.mode: self.current[self.mode]['obstacle_candidates']+=len(result)
            return result
        def counted_supported(terrain,box):
            if self.mode:
                self.current[self.mode]['support_calls']+=1
                self.current[self.mode]['ground_cells_upper']+=len(terrain.ground)
            return supported(terrain,box)
        def counted_sight(terrain,*args,**kwargs):
            if self.mode: self.current[self.mode]['line_of_sight_calls']+=1
            return line_of_sight(terrain,*args,**kwargs)
        def counted_visible(visibility,team_id,*args,**kwargs):
            if self.mode:
                self.current[self.mode]['visibility_queries']+=1
                self.current[self.mode]['observer_checks_upper']+=len(visibility.observers.get(team_id,()))
            return visible(visibility,team_id,*args,**kwargs)
        def account_native(result,observers,terrain):
            if self.mode and result is not None:
                _,work=result
                counts=self.current[self.mode]
                counts['visibility_queries']+=work.queries
                counts['observer_checks_upper']+=work.queries*len(observers)
                counts['line_of_sight_calls']+=work.rays
                if work.rays:
                    # The native scan requests the Python obstacle view once
                    # for accounting. Include the remaining logical rays.
                    counts['obstacle_candidates']+=(work.rays-1)*(len(terrain.walls)+len(terrain.beds))
            return result
        def counted_native_scan(scan,rectangles,observers,terrain,radius,**options):
            return account_native(native_scan(scan,rectangles,observers,terrain,radius,**options),observers,terrain)
        def counted_native_points(points,observers,terrain,radius,**options):
            return account_native(native_points(points,observers,terrain,radius,**options),observers,terrain)
        Terrain.obstacles=counted_obstacles;Terrain.supported=counted_supported
        Terrain.line_of_sight=counted_sight;L2Visibility.visible=counted_visible
        l2_visibility.scan_visible_rectangles=counted_native_scan
        l2_visibility.scan_visible_points=counted_native_points
        def wrap(fn,mode,*,step=False):
            def call(*args,**kwargs):
                previous=self.mode;self.mode=mode
                try: result=fn(*args,**kwargs)
                finally: self.mode=previous
                if step:
                    self.last=deepcopy(self.current);self.completed_ticks+=1
                    for area in self.peak:
                        for key,value in self.current[area].items():
                            self.peak[area][key]=max(self.peak[area][key],value)
                    self.current=self._empty()
                return result
            return call
        match.open_round=wrap(match.open_round,'observation')
        match.observe=wrap(match.observe,'observation')
        world.step=wrap(world.step,'world',step=True)

    def close(self):
        if self._original is not None:
            (Terrain.obstacles,Terrain.supported,Terrain.line_of_sight,
             L2Visibility.visible,l2_visibility.scan_visible_rectangles,l2_visibility.scan_visible_points)=self._original
            for obj,name,original in self._instances:
                if original is self._missing: delattr(obj,name)
                else: setattr(obj,name,original)
            self._instances=None
            self._original=None;GeometryMeter._active=False

    def report(self):
        return {'completed_ticks':self.completed_ticks,'last':deepcopy(self.last),'peak':deepcopy(self.peak)}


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
    runner=L2MatchRunner(match,policies,soft_timeout_ms=10000,snapshot_interval_ticks=250)
    if instrumented:
        for obj,name,label in ((world,'_step_for_match','step'),(match,'open_round','open_round'),
                               (runner,'_round_observations','observe'),(runner._snapshot_encoding,'record','snapshot')):
            setattr(obj,name,timings.wrap(getattr(obj,name),label))
    return runner,timings


def sample(runner,timings,elapsed,work_meter,measure_capacity=False,geometry_meter=None,transaction_meter=None,
           world_geometry_meter=None,observation_geometry_meter=None):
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
            'geometry_work':None if geometry_meter is None else geometry_meter.report(),
            'transaction_work':None if transaction_meter is None else transaction_meter.report(),
            'world_geometry_work':None if world_geometry_meter is None else world_geometry_meter.report(),
            'observation_geometry_work':None if observation_geometry_meter is None else observation_geometry_meter.report(),
            'timings':deepcopy(timings.values)}
    if measure_capacity:
        records={key:getattr(runner,key) for key in ('rounds','frames','external_inputs','snapshots')}
        result['capacity']=measure_l2_capacity(snapshot,records=records)
    return result


def self_check(definitions,scenario,limits,measure_work,measure_geometry=False,measure_transactions=False,
               measure_world_geometry=False,measure_observation_geometry=False):
    plain,_=make_runner(definitions,scenario,instrumented=False,episode_limit=5,limits=limits)
    measured,_=make_runner(definitions,scenario,instrumented=True,episode_limit=5,limits=limits)
    plain.run();meter=WorkMeter() if measure_work else None
    if meter is not None: meter.attach(measured.world)
    geometry=GeometryMeter() if measure_geometry else None
    if geometry is not None: geometry.attach(measured.world,measured.match)
    transactions=TransactionMeter() if measure_transactions else None
    if transactions is not None: transactions.attach(measured.world)
    world_geometry=WorldGeometryMeter() if measure_world_geometry else None
    if world_geometry is not None:world_geometry.attach(measured.world)
    observation_geometry=ObservationGeometryMeter() if measure_observation_geometry else None
    if observation_geometry is not None:observation_geometry.attach(measured.match)
    try: measured.run()
    finally:
        if observation_geometry is not None:observation_geometry.close()
        if world_geometry is not None:world_geometry.close()
        if transactions is not None: transactions.close()
        if geometry is not None: geometry.close()
    if meter is not None and meter.observed_ticks!=5: raise ValueError('Work meter missed a completed tick')
    if geometry is not None and geometry.completed_ticks!=5: raise ValueError('Geometry meter missed a completed tick')
    if transactions is not None and transactions.unmeasured: raise ValueError('Transaction meter missed a batch')
    if world_geometry is not None and world_geometry.completed_ticks!=5:raise ValueError('World geometry meter missed a tick')
    if observation_geometry is not None and observation_geometry.completed_rounds!=5:raise ValueError('Observation meter missed a round')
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
    parser.add_argument('--measure-geometry',action='store_true',help='Count visibility and geometry work')
    parser.add_argument('--measure-transactions',action='store_true',help='Measure per-transaction counts and bytes')
    parser.add_argument('--measure-world-geometry',action='store_true',help='Record schema-5 world geometry counts')
    parser.add_argument('--measure-observation-geometry',action='store_true',help='Record schema-6 observation geometry counts')
    args=parser.parse_args()
    if not 0<args.wall_seconds<=1800 or args.sample_every<1: parser.error('Invalid measurement budget')
    limits=LIMITS if args.limits is None else json.loads(Path(args.limits).read_text(encoding='utf-8'))
    definitions=load_l2_definitions(); self_check(definitions,args.scenario,limits,args.measure_work,
                                                  args.measure_geometry,args.measure_transactions,
                                                  args.measure_world_geometry,args.measure_observation_geometry)
    root=Path(args.output); root.mkdir(parents=True,exist_ok=False)
    runner,timings=make_runner(definitions,args.scenario,instrumented=True,limits=limits)
    work_meter=WorkMeter() if args.measure_work else None;start=time.perf_counter();failure=None
    if work_meter is not None: work_meter.attach(runner.world)
    geometry_meter=GeometryMeter() if args.measure_geometry else None
    if geometry_meter is not None: geometry_meter.attach(runner.world,runner.match)
    transaction_meter=TransactionMeter() if args.measure_transactions else None
    if transaction_meter is not None: transaction_meter.attach(runner.world)
    world_geometry_meter=WorldGeometryMeter() if args.measure_world_geometry else None
    if world_geometry_meter is not None:world_geometry_meter.attach(runner.world)
    observation_geometry_meter=ObservationGeometryMeter() if args.measure_observation_geometry else None
    if observation_geometry_meter is not None:observation_geometry_meter.attach(runner.match)
    try:
        with (root/'samples.jsonl').open('x',encoding='utf-8') as stream:
            def write_sample():
                value=sample(runner,timings,time.perf_counter()-start,work_meter,args.measure_capacity,
                             geometry_meter,transaction_meter,world_geometry_meter,observation_geometry_meter)
                stream.write(json.dumps(value,ensure_ascii=False,allow_nan=False)+'\n');stream.flush()
            write_sample()
            try:
                while time.perf_counter()-start<args.wall_seconds and not (runner.terminated or runner.truncated):
                    runner.decision_step()
                    if runner.match.state['tick']%args.sample_every==0: write_sample()
            except Exception as error:
                failure={'type':type(error).__name__,'message':str(error)}
            write_sample()
    finally:
        if observation_geometry_meter is not None:observation_geometry_meter.close()
        if world_geometry_meter is not None:world_geometry_meter.close()
        if transaction_meter is not None: transaction_meter.close()
        if geometry_meter is not None: geometry_meter.close()
    elapsed=time.perf_counter()-start
    if failure is None and not (runner.terminated or runner.truncated):
        with (root/'checkpoint.json').open('x',encoding='utf-8') as out:
            json.dump(runner.checkpoint(),out,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    else:
        runner.write_trace(root/'trace')
    summary={'scenario':args.scenario,'purpose':limits['purpose'],'limits':limits,'wall_budget_seconds':args.wall_seconds,
             'elapsed_seconds':round(elapsed,3),'monitor_stopped':failure is None and not (runner.terminated or runner.truncated),
             'game_summary':runner.summary(),'failure':failure,'timings':timings.values,
             'work_items_per_tick':None if work_meter is None else work_meter.report(),
             'capacity_measurement':args.measure_capacity,
             'geometry_work':None if geometry_meter is None else geometry_meter.report(),
             'transaction_work':None if transaction_meter is None else transaction_meter.report(),
             'world_geometry_work':None if world_geometry_meter is None else world_geometry_meter.report(),
             'observation_geometry_work':None if observation_geometry_meter is None else observation_geometry_meter.report(),
             'limitations':['Sampling is periodic; transient structure maxima may be missed.',
                            'Work counts cover completed ticks only; the meter adds some overhead.',
                            'Geometry obstacle candidates count returned entries per query; observer and support counts are upper bounds.',
                            'Successful transaction batches may belong to a later faulted tick; transaction instrumentation adds encoding overhead.',
                            'Monitoring overhead and concurrent system load affect elapsed time.']}
    (root/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2)); return 1 if failure else 0


if __name__=='__main__': raise SystemExit(main())
