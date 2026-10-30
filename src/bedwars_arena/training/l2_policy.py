"""Per-seat L2 PPO sessions using a frozen, shared parameter version."""
from copy import deepcopy

import numpy as np

from .l2_encoding import ACTIONS, FEATURE_SIZE, action_mask, decode_action, encode_observation
from .l2_model import checked_parameters, distribution, parameter_hash


class L2PPOPolicy:
    name='l2-shared-ppo'

    def __init__(self,parameters,*,version,seed,deterministic=False,collect=True):
        if type(seed) is not int or not 0<=seed<2**64: raise ValueError('Invalid L2 PPO seat seed')
        if type(deterministic) is not bool or type(collect) is not bool: raise ValueError('Invalid L2 PPO policy mode')
        self.parameters=checked_parameters(parameters,readonly=True);self.version=version
        self.model_sha256=parameter_hash(self.parameters);self.rng=np.random.Generator(np.random.PCG64(seed))
        self.deterministic=deterministic;self.collect=collect
        self.decisions=[];self.decision_count=0;self.end=None;self.context=None

    def on_start(self,context): self.context=deepcopy(context)

    def act(self,observation):
        features=encode_observation(observation);mask=action_mask(observation)
        probs,value=distribution(self.parameters,features,mask)
        action=int(np.argmax(probs)) if self.deterministic else int(self.rng.choice(len(probs),p=probs))
        self.decision_count+=1
        if self.collect:
            self.decisions.append({'tick':observation['observed_tick'],'features':features,'mask':mask,
                                   'action':action,'old_logp':float(np.log(probs[action])),'value':value})
        return decode_action(observation,action)

    def on_end(self,result): self.end=deepcopy(result)

    def save_session(self):
        decisions=[{**item,'features':item['features'].tolist(),'mask':item['mask'].tolist()}
                   for item in self.decisions]
        return {'model_sha256':self.model_sha256,'rng':deepcopy(self.rng.bit_generator.state),
                'deterministic':self.deterministic,'collect':self.collect,'decisions':decisions,
                'decision_count':self.decision_count,'end':deepcopy(self.end),'context':deepcopy(self.context)}

    def restore_session(self,state):
        fields={'model_sha256','rng','deterministic','collect','decisions','decision_count','end','context'}
        if (not isinstance(state,dict) or set(state)!=fields or state['model_sha256']!=self.model_sha256 or
                state['deterministic'] is not self.deterministic or state['collect'] is not self.collect or
                type(state['decision_count']) is not int or state['decision_count']<0 or
                not isinstance(state['decisions'],list) or len(state['decisions'])>state['decision_count'] or
                (not self.collect and state['decisions'])):
            raise ValueError('Invalid L2 PPO policy session')
        decisions=[];last_tick=-1
        for item in state['decisions']:
            if not isinstance(item,dict) or set(item)!={'tick','features','mask','action','old_logp','value'}:
                raise ValueError('Invalid L2 PPO decision')
            features=np.asarray(item['features'],dtype=np.float64);mask=np.asarray(item['mask'],dtype=np.bool_)
            action=item['action'];tick=item['tick'];logp=item['old_logp'];value=item['value']
            if (features.shape!=(FEATURE_SIZE,) or mask.shape!=(len(ACTIONS),) or
                    not all(type(v) is bool for v in item['mask']) or not np.isfinite(features).all() or
                    type(action) is not int or not 0<=action<len(ACTIONS) or not mask[action] or
                    type(tick) is not int or tick<=last_tick or type(logp) not in (float,int) or
                    type(value) not in (float,int) or not np.isfinite(logp) or not np.isfinite(value) or logp>0):
                raise ValueError('Invalid L2 PPO decision values')
            decisions.append({'tick':tick,'features':features.copy(),'mask':mask.copy(),
                              'action':action,'old_logp':float(logp),'value':float(value)});last_tick=tick
        rng=np.random.Generator(np.random.PCG64())
        try: rng.bit_generator.state=deepcopy(state['rng'])
        except (TypeError,ValueError,KeyError) as error: raise ValueError('Invalid L2 PPO RNG state') from error
        self.rng=rng;self.decisions=decisions;self.decision_count=state['decision_count']
        self.end=deepcopy(state['end']);self.context=deepcopy(state['context'])
        for array in self.parameters.values(): array.flags.writeable=False
