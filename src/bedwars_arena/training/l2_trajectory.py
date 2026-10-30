"""Tick-aware team-return trajectories from authorized L2 observations."""
import numpy as np

from .l2_encoding import ACTIONS, encode_observation
from .l2_model import distribution


def trajectory(policy,final_observation,summary,config):
    """Assign terminal team reward to the seat's last decision, including passive seats."""
    if not (summary['terminated'] or summary['truncated']): raise ValueError('Unfinished L2 rollout')
    if policy.context is None or final_observation['self_player_id']!=policy.context['player_id']:
        raise ValueError('L2 final observation belongs to another policy')
    if not policy.decisions: return []
    reward=summary['rewards'][policy.context['player_id']]
    if summary['terminated']: bootstrap=0.0
    else:
        features=encode_observation(final_observation)
        _,bootstrap=distribution(policy.parameters,features,np.ones(len(ACTIONS),dtype=np.bool_))
    advantage=0.0;out=[]
    for index in range(len(policy.decisions)-1,-1,-1):
        item=policy.decisions[index];last=index==len(policy.decisions)-1
        next_tick=summary['tick'] if last else policy.decisions[index+1]['tick'];dt=next_tick-item['tick']
        if type(dt) is not int or dt<1: raise ValueError('Non-increasing L2 decision times')
        next_value=bootstrap if last else policy.decisions[index+1]['value']
        final_reward=reward if last and summary['terminated'] else 0
        discount=config.gamma_per_tick**dt
        delta=(config.gamma_per_tick**(dt-1))*final_reward+discount*next_value-item['value']
        advantage=delta+discount*(config.gae_lambda_per_tick**dt)*advantage
        out.append({'features':item['features'],'mask':item['mask'],'action':item['action'],
                    'old_logp':item['old_logp'],'advantage':advantage,'return':advantage+item['value'],
                    'old_value':item['value'],'next_value':next_value,'tick':item['tick'],'next_tick':next_tick,
                    'reward':final_reward,'terminated':bool(summary['terminated'] and last),
                    'truncated':bool(summary['truncated'] and last),
                    'match_id':policy.context['match_id'],'player_id':policy.context['player_id'],
                    'policy_version':policy.version})
    return list(reversed(out))
