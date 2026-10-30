"""One L2 team of three shared PPO seats versus three fixed script teams."""
from copy import deepcopy
import time

import numpy as np

from bedwars_arena.agents.l2_scripts import make_l2_script_policies
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.core.time import integer
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.runner.l2_match import L2MatchRunner
from .environment import require_training_dependency
from .l2_model import PPOConfig, checked_parameters, empty_adam, initial_parameters, parameter_hash, update_ppo
from .l2_policy import L2PPOPolicy
from .l2_trajectory import trajectory


class L2PPOTrainer:
    def __init__(self,definitions,*,seed,limits,episode_limit_ticks,decision_interval=1,
                 soft_timeout_ms=10000,preset=None,config=None):
        require_training_dependency()
        if type(seed) is not int or not 0<=seed<2**64: raise ValueError('L2 PPO seed must be uint64')
        self.definitions=definitions;self.seed=seed;self.limits=deepcopy(limits);self.preset=deepcopy(preset)
        self.episode_limit_ticks=integer(episode_limit_ticks,'episode_limit_ticks',1)
        self.decision_interval=integer(decision_interval,'decision_interval',1)
        self.soft_timeout_ms=integer(soft_timeout_ms,'soft_timeout_ms',1);self.config=config or PPOConfig()
        if not isinstance(self.config,PPOConfig): raise ValueError('Invalid L2 PPO configuration')
        # Validate the explicitly supplied temporary capacity and preset now.
        L2MatchEngine.create(definitions,seed=0,limits=self.limits,match_id='l2-ppo-preset-validation',preset=self.preset)
        self.rng=np.random.Generator(np.random.PCG64(seed));self.parameters=initial_parameters(self.rng)
        self.adam=empty_adam();self.updates=0;self.episodes=0;self.pending=[];self.last_update=None;self._in_episode=False

    @property
    def model_sha256(self): return parameter_hash(self.parameters)

    @property
    def policy_version(self): return f'l2ppo-{self.updates:06d}-{self.model_sha256[:12]}'

    def _play(self,*,parameters,version,seed,learner_team,deterministic,collect,output=None):
        teams=[team['team_id'] for team in self.definitions.map.data['teams']]
        if learner_team not in teams: raise ValueError('Unknown L2 learner team')
        frozen=checked_parameters(parameters,readonly=True);frozen_hash=parameter_hash(frozen)
        rng=np.random.Generator(np.random.PCG64(seed));world_seed=int(rng.bit_generator.random_raw())
        world=L2MatchEngine.create(self.definitions,seed=world_seed,limits=self.limits,
                                   match_id=f'l2ppo-{seed:016x}',preset=self.preset)
        match=L2MatchBoundary(world,episode_limit_ticks=self.episode_limit_ticks,decision_interval=self.decision_interval)
        policies=make_l2_script_policies(self.definitions);sessions={};seat_seeds={}
        for row in self.definitions.scenario.data['players']:
            if row['team_id']!=learner_team: continue
            pid=row['player_id'];seat_seed=int(rng.bit_generator.random_raw());seat_seeds[pid]=seat_seed
            session=L2PPOPolicy(frozen,version=version,seed=seat_seed,deterministic=deterministic,collect=collect)
            sessions[pid]=session;policies[pid]=session
        if len(sessions)!=3: raise ValueError('L2 PPO requires exactly three learner seats')
        runner=L2MatchRunner(match,policies,soft_timeout_ms=self.soft_timeout_ms);start=time.perf_counter()
        try: summary=runner.run()
        except Exception:
            if output is not None: runner.write_trace(output)
            raise
        elapsed=time.perf_counter()-start
        if output is not None: runner.write_trace(output)
        if parameter_hash(frozen)!=frozen_hash or any(parameter_hash(session.parameters)!=frozen_hash for session in sessions.values()):
            raise ValueError('L2 policy changed inside an episode')
        if any(session.end is None or session.end['reward']!=summary['rewards'][pid] for pid,session in sessions.items()):
            raise ValueError('Missing L2 passive-seat final reward')
        fallback={pid for round_ in runner.rounds for pid in round_['faults'] if pid in sessions}
        # Final observation is built on a detached boundary: it must not alter
        # the recorded reference mapping or the authoritative match snapshot.
        final=L2MatchBoundary.restore(match.snapshot(),self.definitions,world_type=L2MatchEngine)
        samples=[]
        if collect:
            for pid,session in sessions.items():
                if pid not in fallback: samples.extend(trajectory(session,final.observe(pid),summary,self.config))
        result=summary['result'];outcome=('truncated' if result is None else 'draw' if result['kind']=='draw' else
                                         'win' if result['winner_team_id']==learner_team else 'loss')
        metrics={'match_id':summary['match_id'],'team':learner_team,'tick':summary['tick'],
                 'terminated':summary['terminated'],'truncated':summary['truncated'],'outcome':outcome,
                 'model_sha256':frozen_hash,'policy_version':version,'seed_hex':f'{seed:016x}',
                 'world_seed_hex':f'{world_seed:016x}','seat_policy_seed_hex':{pid:f'{value:016x}' for pid,value in seat_seeds.items()},
                 'opponent':'l2-fixed-builder-defender-raider','wall_seconds':elapsed,
                 'policy_fallbacks':sum(len(round_['faults']) for round_ in runner.rounds),
                 'excluded_fallback_seats':sorted(fallback),'seat_decisions':{pid:session.decision_count for pid,session in sessions.items()},
                 'seat_final_rewards':{pid:summary['rewards'][pid] for pid in sessions}}
        return metrics,samples

    def collect_episode(self,*,learner_team=None,output=None):
        if self._in_episode: raise ValueError('An L2 training episode is already active')
        team=learner_team or self.definitions.map.data['teams'][0]['team_id']
        old_rng=deepcopy(self.rng.bit_generator.state);seed=int(self.rng.bit_generator.random_raw());self._in_episode=True
        try:
            metrics,samples=self._play(parameters=self.parameters,version=self.policy_version,seed=seed,
                                       learner_team=team,deterministic=False,collect=True,output=output)
        except Exception:
            self.rng.bit_generator.state=old_rng
            raise
        finally: self._in_episode=False
        self.episodes+=1;self.pending.extend(samples);metrics['episode_index']=self.episodes;metrics['samples']=len(samples)
        return metrics

    def update(self):
        if self._in_episode: raise ValueError('Cannot update L2 PPO during an episode')
        if not self.pending: raise ValueError('No completed L2 rollout samples')
        parameters,adam,metrics=update_ppo(self.parameters,self.adam,self.pending,self.config,self.rng)
        self.parameters=parameters;self.adam=adam;self.pending=[];self.updates+=1
        metrics.update(update=self.updates,episodes=self.episodes,optimizer_step=self.adam['step'])
        self.last_update=deepcopy(metrics);return metrics

    def evaluate(self,*,seeds,learner_teams=None):
        if self._in_episode: raise ValueError('Cannot evaluate L2 PPO during an episode')
        if not isinstance(seeds,list) or not seeds or any(type(seed) is not int or not 0<=seed<2**64 for seed in seeds):
            raise ValueError('L2 evaluation seeds must be a nonempty uint64 list')
        teams=[team['team_id'] for team in self.definitions.map.data['teams']]
        selected=teams if learner_teams is None else learner_teams
        if not isinstance(selected,(list,tuple)) or not selected or any(team not in teams for team in selected):
            raise ValueError('Invalid L2 evaluation teams')
        before=self.model_sha256;rng_state=deepcopy(self.rng.bit_generator.state)
        frozen=checked_parameters(self.parameters,readonly=True);version=f'eval-{before[:12]}';episodes=[]
        for index,seed in enumerate(seeds):
            metrics,_=self._play(parameters=frozen,version=version,seed=seed,learner_team=selected[index%len(selected)],
                                 deterministic=True,collect=False)
            episodes.append(metrics)
        if self.model_sha256!=before or self.rng.bit_generator.state!=rng_state:
            raise ValueError('L2 frozen evaluation changed training state')
        counts={name:sum(item['outcome']==name for item in episodes) for name in ('win','loss','draw','truncated')}
        return {'model_sha256':before,'episodes':episodes,'counts':counts,
                'note':'Short or repeated deterministic runs do not demonstrate policy strength.'}
