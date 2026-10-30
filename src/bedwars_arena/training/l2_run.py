"""Reproducible bounded L2 training run and episode-boundary artifacts."""
from copy import deepcopy
import json
from pathlib import Path

from .l2_checkpoint import load_l2_checkpoint, save_l2_checkpoint
from .l2_model import PPOConfig
from .l2_trainer import L2PPOTrainer
from .rollout import save_rollout


def run_l2_training(definitions,*,output,seed=None,limits=None,episode_limit_ticks=None,decision_interval=None,
                    soft_timeout_ms=None,preset=None,resume=None,updates=1,episodes_per_update=1,
                    eval_games=1,eval_seed=1001,epochs=None,minibatch_size=None):
    for name,value,low,high in (('updates',updates,1,1000),('episodes_per_update',episodes_per_update,1,1000),
                                ('eval_games',eval_games,0,1000)):
        if type(value) is not int or not low<=value<=high: raise ValueError(f'Invalid L2 {name}')
    if type(eval_seed) is not int or not 0<=eval_seed<2**64 or eval_seed+max(0,eval_games-1)>=2**64:
        raise ValueError('Invalid L2 evaluation seed range')
    if resume is None:
        if limits is None or episode_limit_ticks is None:
            raise ValueError('New L2 training requires explicit temporary limits and episode tick limit')
        base=PPOConfig();config=PPOConfig(epochs=base.epochs if epochs is None else epochs,
                                          minibatch_size=base.minibatch_size if minibatch_size is None else minibatch_size)
        trainer=L2PPOTrainer(definitions,seed=2026 if seed is None else seed,limits=limits,
            episode_limit_ticks=episode_limit_ticks,decision_interval=1 if decision_interval is None else decision_interval,
            soft_timeout_ms=10000 if soft_timeout_ms is None else soft_timeout_ms,preset=preset,config=config)
    else:
        trainer=load_l2_checkpoint(resume,definitions)
        requested={'seed':seed,'limits':limits,'episode_limit_ticks':episode_limit_ticks,
                   'decision_interval':decision_interval,'soft_timeout_ms':soft_timeout_ms,'preset':preset}
        if any(value is not None and value!=getattr(trainer,key) for key,value in requested.items()):
            raise ValueError('Resume arguments cannot change the saved L2 environment')
        if (epochs is not None and epochs!=trainer.config.epochs or
                minibatch_size is not None and minibatch_size!=trainer.config.minibatch_size):
            raise ValueError('Resume arguments cannot change the saved PPO configuration')
    root=Path(output);root.mkdir(parents=True,exist_ok=False)
    initial=trainer.model_sha256;training=[]
    try:
        for _ in range(updates):
            episodes=[]
            for _ in range(episodes_per_update):
                index=trainer.episodes+1;record=root/'episodes'/f'episode-{index:06d}'
                episodes.append(trainer.collect_episode(output=record))
            rollout=save_rollout(trainer.pending,root/'rollouts'/f'update-{trainer.updates+1:06d}.npz')
            metrics=trainer.update();checkpoint=save_l2_checkpoint(trainer,root/'checkpoints'/f'update-{trainer.updates:06d}')
            training.append({'episodes':episodes,'rollout':rollout,'update':metrics,'checkpoint':str(checkpoint.resolve())})
        evaluation=(trainer.evaluate(seeds=[eval_seed+index for index in range(eval_games)]) if eval_games else None)
        result={'kind':'l2-ppo-training-run','initial_model_sha256':initial,'final_model_sha256':trainer.model_sha256,
                'episodes':trainer.episodes,'updates':trainer.updates,'training':training,'evaluation':evaluation,
                'limits':deepcopy(trainer.limits),'episode_limit_ticks':trainer.episode_limit_ticks,
                'decision_interval':trainer.decision_interval,'output':str(root.resolve()),
                'note':'A short CPU acceptance run validates the training loop, not policy strength.'}
        (root/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        return result
    except Exception as error:
        (root/'failure.json').write_text(json.dumps({'type':type(error).__name__,'message':str(error)},
            ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        raise
