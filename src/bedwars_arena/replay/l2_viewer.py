"""Verified, self-contained L2 diagnostic and recorded-player replay export."""
from copy import deepcopy
from importlib.resources import files
import json
from pathlib import Path

from .l2_verify import _verify_trace, read_trace


_MAPS=('terrain','players','teams','entities','containers')
_PERSONAL=('self_player_id','action_required','accessible_chests','feedback','action_mask')
_STATIC=('definitions','static_map','rules')


def _world(state):
    """Keep visual data, never execution queues or reference tables."""
    return {'tick':state['tick'],
            'terrain':{key:value['kind'] for key,value in state['terrain'].items()},
            'players':deepcopy(state['players']), 'teams':deepcopy(state['teams']),
            'entities':deepcopy(state['entities']), 'containers':deepcopy(state['containers']),
            'result':deepcopy(state['result'])}


class _Collector:
    def __init__(self,trace):
        self.trace=trace; self.world=None; self.initial_world=None; self.frames=[]; self.views={'teams':{},'players':{}}

    def initial(self,state):
        self.world=_world(state); self.initial_world=deepcopy(self.world)
        self.frames=[{'tick':state['tick'],'delta':{},'events':[],'views':None}]

    def observations(self,tick,observations):
        if not self.frames or self.frames[-1]['tick']!=tick or self.frames[-1]['views'] is not None:
            raise ValueError('L2 viewer observations do not match a unique boundary')
        teams={}; players={}
        for pid,observation in observations.items():
            if (observation['self_player_id']!=pid or observation['observed_tick']!=tick or
                    observation['definitions']!=self.trace['definition_ref'] or
                    observation['static_map']!=self.trace['definitions']['map'] or
                    observation['rules']!=self.trace['definitions']['profile']):
                raise ValueError('L2 viewer observation identity mismatch')
            team=observation['team_id']
            shared={key:deepcopy(value) for key,value in observation.items() if key not in _PERSONAL+_STATIC}
            if team in teams and teams[team]!=shared:
                raise ValueError('L2 teammates do not share an observation frame')
            teams[team]=shared
            players[pid]={key:deepcopy(observation[key]) for key in _PERSONAL}
            players[pid]['team_id']=team
        changes={'teams':{},'players':{}}
        for team,shared in teams.items():
            shared['visible_cells']={f"{cell['x']},{cell['z']}":cell for cell in shared['visible_cells']}
            previous=self.views['teams'].get(team,{});delta={}
            for key,value in shared.items():
                if key=='visible_cells':
                    before=previous.get(key,{})
                    cells={name:deepcopy(value[name]) if name in value else None
                           for name in sorted(before.keys()|value.keys()) if before.get(name)!=value.get(name)}
                    if cells: delta[key]=cells
                elif key not in previous or previous[key]!=value: delta[key]=deepcopy(value)
            if delta: changes['teams'][team]=delta
        for pid,personal in players.items():
            previous=self.views['players'].get(pid,{})
            delta={key:deepcopy(value) for key,value in personal.items() if key not in previous or previous[key]!=value}
            if delta: changes['players'][pid]=delta
        self.views={'teams':teams,'players':players}
        self.frames[-1]['views']=changes

    def frame(self,state,record):
        current=_world(state); delta={}
        for key in _MAPS:
            before=self.world[key]; after=current[key]
            changes={name:deepcopy(after[name]) if name in after else None
                     for name in sorted(before.keys()|after.keys()) if before.get(name)!=after.get(name)}
            if changes: delta[key]=changes
        if current['result']!=self.world['result']: delta['result']=deepcopy(current['result'])
        self.frames.append({'tick':current['tick'],'delta':delta,'events':deepcopy(record['events']),'views':None})
        self.world=current


def build_l2_viewer_data(trace,definitions=None):
    """Verify all inputs and materialize visual deltas plus actual round observations.

    The result includes privileged world data for a local diagnostic viewer and
    is not suitable as an agent observation or an untrusted player download.
    """
    collector=_Collector(trace)
    try:
        verification=_verify_trace(trace,definitions,observer=collector)
    except (KeyError,TypeError,IndexError,json.JSONDecodeError) as error:
        raise ValueError(f'Invalid or incomplete L2 trace: {error}') from error
    return {'kind':'bedwars-l2-viewer','schema_version':2,
            'definition_ref':deepcopy(trace['definition_ref']), 'definitions':deepcopy(trace['definitions']),
            'summary':deepcopy(trace['summary']), 'verification':verification,
            'initial_world':collector.initial_world,'frames':collector.frames}


def materialize_l2_observation(data,tick,player_id):
    """Reconstruct the last actual player observation at or before a viewer tick."""
    if not isinstance(data,dict) or data.get('kind')!='bedwars-l2-viewer' or data.get('schema_version')!=2:
        raise ValueError('Unsupported L2 viewer data')
    if type(tick) is not int or tick not in {frame['tick'] for frame in data['frames']}:
        raise ValueError('Unknown L2 viewer tick')
    views={'teams':{},'players':{}}
    for frame in data['frames']:
        if frame['tick']>tick: break
        changes=frame['views']
        if changes is None: continue
        for team,delta in changes['teams'].items():
            current=views['teams'].setdefault(team,{})
            for key,value in delta.items():
                if key!='visible_cells': current[key]=deepcopy(value);continue
                cells=current.setdefault('visible_cells',{})
                for cell,entry in value.items():
                    if entry is None: cells.pop(cell,None)
                    else: cells[cell]=deepcopy(entry)
        for pid,delta in changes['players'].items():
            views['players'].setdefault(pid,{}).update(deepcopy(delta))
    personal=views['players'].get(player_id)
    if personal is None: return None
    shared=deepcopy(views['teams'][personal['team_id']])
    shared['visible_cells']=sorted(shared.get('visible_cells',{}).values(),key=lambda cell:(cell['x'],cell['z']))
    return {**shared,**deepcopy(personal),'definitions':deepcopy(data['definition_ref']),
            'static_map':deepcopy(data['definitions']['map']),'rules':deepcopy(data['definitions']['profile'])}


def _write_l2_viewer(payload,output):
    encoded=json.dumps(payload,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    encoded=encoded.replace('&','\\u0026').replace('<','\\u003c').replace('>','\\u003e')
    encoded=encoded.replace('\u2028','\\u2028').replace('\u2029','\\u2029')
    template=files('bedwars_arena.replay').joinpath('l2_viewer.html').read_text(encoding='utf-8')
    if template.count('/*__L2_REPLAY_DATA__*/')!=1: raise ValueError('Invalid L2 viewer template')
    target=Path(output); target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out: out.write(template.replace('/*__L2_REPLAY_DATA__*/',encoded))
    return target


def export_l2_viewer(directory,output):
    """Write one offline HTML file only after the input trace verifies."""
    return _write_l2_viewer(build_l2_viewer_data(read_trace(directory)),output)
