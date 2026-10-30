"""Atomic L2 PPO checkpoints at completed update boundaries."""
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile

import numpy as np

from bedwars_arena.agents.l2_scripts import BedDefender, EconomyBuilder, ToolRaider
from bedwars_arena.core.definitions import _bad_constant, _unique_object
from bedwars_arena.core.l2_state import l2_definition_ref
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.replay.record import canonical
from .checkpoint import _rng_from_json, _rng_to_json
from .environment import training_environment
from .l2_encoding import ACTIONS, ACTION_VERSION, ENCODING_VERSION, FEATURE_SIZE
from .l2_model import MODEL_VERSION, PPOConfig, checked_adam, checked_parameters, parameter_hash, parameter_shapes
from .l2_trainer import L2PPOTrainer


CHECKPOINT_VERSION=1
FIELDS={'kind','schema_version','runtime','training_environment','definitions','encoding_version','action_version',
        'model_version','feature_size','actions','config','seed_hex','limits','limits_sha256','episode_limit_ticks',
        'decision_interval','soft_timeout_ms','opponents','preset','preset_sha256','episodes','updates',
        'optimizer_step','sampler_rng_state','model_sha256','policy_version','last_update','files'}


def _sha(path): return sha256(path.read_bytes()).hexdigest()


def _opponents():
    return {'builder':EconomyBuilder.version,'defender':BedDefender.version,'raider':ToolRaider.version}


def save_l2_checkpoint(trainer,directory):
    if not isinstance(trainer,L2PPOTrainer) or trainer._in_episode or trainer.pending:
        raise ValueError('L2 checkpoint requires an episode boundary after updating the rollout')
    target=Path(directory);target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists(): raise FileExistsError(f'L2 checkpoint already exists: {target}')
    staging=Path(tempfile.mkdtemp(prefix=f'.{target.name}-',dir=target.parent))
    try:
        params=checked_parameters(trainer.parameters);adam=checked_adam(trainer.adam)
        np.savez(staging/'parameters.npz',**params)
        np.savez(staging/'optimizer.npz',**{f'{kind}_{name}':array for kind in ('m','v') for name,array in adam[kind].items()})
        metadata={'kind':'l2-ppo-checkpoint','schema_version':CHECKPOINT_VERSION,'runtime':runtime_info(),
            'training_environment':training_environment(),'definitions':l2_definition_ref(trainer.definitions),
            'encoding_version':ENCODING_VERSION,'action_version':ACTION_VERSION,'model_version':MODEL_VERSION,
            'feature_size':FEATURE_SIZE,'actions':[list(action) for action in ACTIONS],'config':asdict(trainer.config),
            'seed_hex':f'{trainer.seed:016x}','limits':trainer.limits,'limits_sha256':sha256(canonical(trainer.limits)).hexdigest(),
            'episode_limit_ticks':trainer.episode_limit_ticks,'decision_interval':trainer.decision_interval,
            'soft_timeout_ms':trainer.soft_timeout_ms,'opponents':_opponents(),'preset':trainer.preset,
            'preset_sha256':sha256(canonical(trainer.preset)).hexdigest(),'episodes':trainer.episodes,'updates':trainer.updates,
            'optimizer_step':adam['step'],'sampler_rng_state':_rng_to_json(trainer.rng.bit_generator.state),
            'model_sha256':parameter_hash(params),'policy_version':trainer.policy_version,'last_update':trainer.last_update,
            'files':{'parameters.npz':_sha(staging/'parameters.npz'),'optimizer.npz':_sha(staging/'optimizer.npz')}}
        (staging/'manifest.json').write_text(json.dumps(metadata,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        if target.exists(): raise FileExistsError(f'L2 checkpoint already exists: {target}')
        os.rename(staging,target)
    except Exception:
        shutil.rmtree(staging,ignore_errors=True)
        raise
    return target


def load_l2_checkpoint(directory,definitions):
    root=Path(directory)
    try:
        metadata=json.loads((root/'manifest.json').read_text(encoding='utf-8'),
                            object_pairs_hook=_unique_object,parse_constant=_bad_constant)
    except (OSError,UnicodeError,ValueError) as error: raise ValueError('Invalid L2 checkpoint manifest') from error
    if not isinstance(metadata,dict) or set(metadata)!=FIELDS: raise ValueError('Invalid L2 checkpoint manifest fields')
    if metadata['kind']!='l2-ppo-checkpoint' or type(metadata['schema_version']) is not int or metadata['schema_version']!=CHECKPOINT_VERSION:
        raise ValueError('Unsupported L2 checkpoint version')
    if metadata['runtime']!=runtime_info() or metadata['training_environment']!=training_environment():
        raise ValueError('L2 checkpoint runtime or training environment mismatch')
    if metadata['definitions']!=l2_definition_ref(definitions): raise ValueError('L2 checkpoint definition mismatch')
    if (metadata['limits_sha256']!=sha256(canonical(metadata['limits'])).hexdigest() or
            metadata['preset_sha256']!=sha256(canonical(metadata['preset'])).hexdigest()):
        raise ValueError('L2 checkpoint configuration hash mismatch')
    if (metadata['encoding_version']!=ENCODING_VERSION or metadata['action_version']!=ACTION_VERSION or
            metadata['model_version']!=MODEL_VERSION or metadata['feature_size']!=FEATURE_SIZE or
            metadata['actions']!=[list(action) for action in ACTIONS] or metadata['opponents']!=_opponents()):
        raise ValueError('L2 checkpoint encoding, model or opponent mismatch')
    files=metadata['files']
    if not isinstance(files,dict) or set(files)!={'parameters.npz','optimizer.npz'}: raise ValueError('Invalid L2 checkpoint files')
    try:
        for name,digest in files.items():
            if _sha(root/name)!=digest: raise ValueError(f'L2 checkpoint file hash mismatch: {name}')
        with np.load(root/'parameters.npz',allow_pickle=False) as data:
            if set(data.files)!=set(parameter_shapes()): raise ValueError('Invalid L2 parameter archive')
            params=checked_parameters({name:data[name] for name in data.files})
        with np.load(root/'optimizer.npz',allow_pickle=False) as data:
            names={f'{kind}_{name}' for kind in ('m','v') for name in parameter_shapes()}
            if set(data.files)!=names: raise ValueError('Invalid L2 optimizer archive')
            adam=checked_adam({'step':metadata['optimizer_step'],
                  **{kind:{name:data[f'{kind}_{name}'] for name in parameter_shapes()} for kind in ('m','v')}})
        if parameter_hash(params)!=metadata['model_sha256']: raise ValueError('L2 checkpoint model hash mismatch')
        config=PPOConfig(**metadata['config']);seed_hex=metadata['seed_hex']
        if not isinstance(seed_hex,str) or len(seed_hex)!=16 or any(c not in '0123456789abcdef' for c in seed_hex):
            raise ValueError('Invalid L2 checkpoint seed')
        trainer=L2PPOTrainer(definitions,seed=int(seed_hex,16),limits=metadata['limits'],
            episode_limit_ticks=metadata['episode_limit_ticks'],decision_interval=metadata['decision_interval'],
            soft_timeout_ms=metadata['soft_timeout_ms'],preset=metadata['preset'],config=config)
        for key in ('episodes','updates'):
            if type(metadata[key]) is not int or metadata[key]<0: raise ValueError('Invalid L2 training counter')
        if (metadata['episodes']<metadata['updates'] or adam['step']<metadata['updates'] or
                (metadata['updates']==0 and adam['step']!=0)):
            raise ValueError('Inconsistent L2 training counters')
        last=metadata['last_update']
        if (metadata['updates']==0 and last is not None or metadata['updates']>0 and
                (not isinstance(last,dict) or last.get('update')!=metadata['updates'] or
                 last.get('episodes')!=metadata['episodes'] or last.get('optimizer_step')!=adam['step'] or
                 last.get('after_sha256')!=metadata['model_sha256'])):
            raise ValueError('Inconsistent L2 last update')
        trainer.parameters=params;trainer.adam=adam;trainer.episodes=metadata['episodes'];trainer.updates=metadata['updates']
        trainer.last_update=metadata['last_update'];trainer.rng.bit_generator.state=_rng_from_json(metadata['sampler_rng_state'])
        if trainer.policy_version!=metadata['policy_version']: raise ValueError('L2 checkpoint policy version mismatch')
        return trainer
    except (OSError,KeyError,TypeError,OverflowError) as error: raise ValueError(f'Invalid L2 PPO checkpoint: {error}') from error
