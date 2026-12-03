"""L2 player projections and complete match-boundary reference persistence."""
from bisect import bisect_left
from contextlib import nullcontext
from copy import deepcopy
from itertools import compress
import json
import math

from bedwars_arena.core._l2_data_native import copy_l2_json
from bedwars_arena.core._l2_visibility_native import VisibleCellOffsets
from bedwars_arena.core.l2_state import (L2Boundary, _message_cache, reuse_l2_boundary_validation,
                                        validate_l2_state)
from bedwars_arena.core.l2_capacity import _json_exceeds_limit
from bedwars_arena.core.geometry import Vec2
from bedwars_arena.core.geometry_work import (charge, charge_visits, counted, geometry_delta,
                                             geometry_snapshot, geometry_work, replay_geometry)
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.core.world import WorldFault
from bedwars_arena.core.time import MAX_SAFE_INTEGER, identifier, integer
from bedwars_arena.core.l2_traps import INTERNAL_TO_PUBLIC
from .l2_action_mask import action_mask
from .l2_feedback import public_reason, public_result
from .l2_public_refs import PublicReferenceState
from .l2_visibility import L2Visibility


def _team_member(player, *, _owned=False):
    life = player['life']
    result = {'player_id':player['player_id'],'team_id':player['team_id'],
              'life_index':player['life_index'],'life':life['kind']}
    if life['kind'] == 'alive':
        spatial = life['spatial']
        result.update(position={'x':spatial['x'],'z':spatial['z']},
                      facing={'x':spatial['facing_x'],'z':spatial['facing_z']},
                      health=life['vitality']['health'],absorption=life['vitality']['absorption'],
                      armor_tier=player['progression']['armor_tier'],held_item=life['held_item'],
                      inventory=life['inventory'] if _owned else deepcopy(life['inventory']),
                      effects=[{'kind':effect['effect_type'],'level':effect['level'],
                                'expires_at':effect['expires_at']} for effect in life['effects']])
    elif life['kind'] == 'respawning':
        result['respawn_at'] = life['respawn_at']
    else:
        result['eliminated_at'] = life['eliminated_at']
    return result


def _visible_enemy(player):
    life=player['life']; spatial=life['spatial']
    return {'player_id':player['player_id'],'team_id':player['team_id'],
            'position':{'x':spatial['x'],'z':spatial['z']},
            'facing':{'x':spatial['facing_x'],'z':spatial['facing_z']},
            'health':life['vitality']['health'],'armor_tier':player['progression']['armor_tier'],
            'held_item':life['held_item']}


def _feedback_context(state,round_id,*,_events=None,_index=None):
    """Collect the common event window once for an immutable observation frame."""
    execution=state['execution']
    history=execution['round_history']
    if _index is None:
        earlier=[tick for identifier,tick in counted(history.items(),'feedback_round_scans',since=3)
                 if identifier!=round_id and tick<state['tick']]
        since=max(earlier,default=state['tick'])
        previous_ids={identifier for identifier,tick in counted(history.items(),'feedback_round_scans',since=3)
                      if identifier!=round_id and tick==since}
    else:
        charge_visits('feedback_round_scans',len(history),since=3)
        since=_index.previous(history,state['tick'],exclude=round_id)
        charge_visits('feedback_round_scans',len(history),since=3)
        previous_ids=set(_index.round_ids(history,since))-{round_id}
    hits={};alarms={}
    if _events is None:
        messages=counted(execution['seen_messages'].values(),'feedback_message_scans',since=3)
    else:
        charge_visits('feedback_message_scans',len(execution['seen_messages']),since=3)
        messages=(encoded for tick,encoded in _events if since<tick<=state['tick'])
    for encoded in messages:
        # Previously validated canonical messages have immutable metadata in
        # the bounded ledger cache. Most historical entries are irrelevant to
        # this window; parse their payload only when it can actually be used.
        metadata=_message_cache.get(encoded) if type(encoded) is str else None
        if metadata is not None:
            if metadata[1]!='fact' or metadata[5] not in ('melee_hit','arrow_hit','tnt_hit','trap_triggered'):
                continue
            if not since<metadata[4]<=state['tick']: continue
        raw=json.loads(encoded)
        if raw['category']!='fact' or raw['kind'] not in ('melee_hit','arrow_hit','tnt_hit','trap_triggered'):
            continue
        if not since<raw['happened_at']<=state['tick']: continue
        payload=raw['payload']
        if raw['kind']=='trap_triggered':
            team=payload.get('team_id')
            if isinstance(team,str): alarms.setdefault(team,[]).append((raw['happened_at'],payload))
        else:
            player=payload.get('player_id')
            if isinstance(player,str) and payload.get('target_player_id')!=player:
                hits.setdefault(player,[]).append(raw['happened_at'])
    return {'since':since,'previous_ids':previous_ids,'hits':hits,'alarms':alarms}


# Owned projections are only lent to verified read-only callers. Public
# observations detach every nested list before returning it to a player.
_EMPTY_FEEDBACK={'request_results':[],'packet_errors':[],'action_outcomes':[],
                 'hit_events':[],'trap_alarms':[]}


def _feedback(state,player_id,round_id,*,context=None,_enforce_budget=True,_index=None):
    execution=state['execution']
    context=_feedback_context(state,round_id,_index=_index) if context is None else context
    since=context['since'];previous_ids=context['previous_ids']
    results=[]
    request_records=execution['request_records'].get(player_id,{})
    charge('feedback_request_sort_items',len(request_records),since=3)
    if _index is None:
        for _,entry in counted(sorted(request_records.items()),'feedback_request_checks',since=3):
            value=entry['result']
            if (value['decision_round_id'] == round_id or value['processed_tick'] is None or
                    not since<value['processed_tick']<=state['tick']):
                continue
            results.append(public_result(value))
    else:
        charge_visits('feedback_request_checks',len(request_records),since=3)
        selected=_index.requests(player_id,request_records,since,state['tick'])
        if selected:
            results=[public_result(value,_plain=True) for _,value in sorted(selected) if value['decision_round_id']!=round_id]
    errors=[{'reason':public_reason(error['reason']),'decision_round_id':error.get('decision_round_id')}
            for error in counted(execution['packet_errors'].get(player_id,[]),'feedback_error_checks',since=3)
            if isinstance(error,dict) and error.get('decision_round_id') in previous_ids and isinstance(error.get('reason'),str)]
    recorded=execution['action_outcomes'].get(player_id,[])
    team_id=state['players'][player_id]['team_id']
    hit_ticks=context['hits'].get(player_id,())
    trap_alarms=context['alarms'].get(team_id,())
    if _index is None:
        window=(item for item in counted(recorded,'feedback_outcome_checks',since=3)
                if since<item['at_tick']<=state['tick'])
    else:
        charge_visits('feedback_outcome_checks',len(recorded),since=3)
        matching=_index.outcomes(player_id,recorded,since,state['tick'])
        if not (results or errors or matching or hit_ticks or trap_alarms):
            return _EMPTY_FEEDBACK
        window=(item for _,item in sorted(matching))
    outcomes=[{'request_id':item['request_id'],'at_tick':item['at_tick'],
               'status':item['status'],'reason':public_reason(item['reason'])} for item in window]
    hits=[{'kind':'hit','tick':tick} for tick in hit_ticks]
    alarms=[{'team_id':team_id,'trap_type':payload['trap_type'],'tick':tick} for tick,payload in trap_alarms]
    hits.sort(key=lambda value:value['tick'])
    alarms.sort(key=lambda value:(value['tick'],value['trap_type']))
    if _enforce_budget and sum(map(len,(results,errors,outcomes,hits,alarms)))>state['execution_limits']['pending_feedback_per_player']:
        raise ValueError('L2 feedback budget exceeded')
    return {'request_results':results,'packet_errors':errors,'action_outcomes':outcomes,
            'hit_events':hits,'trap_alarms':alarms}


class _CellTemplates:
    """Keep immutable original cells for one map and current bed layout."""
    def __init__(self,bounds):
        left,bottom,right,top=(bounds[name] for name in ('min_x','min_z','max_x','max_z'))
        self.area=(right-left)*(top-bottom)
        self.layout=(left,bottom,top-bottom) if all(-2**31<=value<2**31 for value in
                                                     (left,bottom,right,top)) else None
        self.bed_layout=None
        self.cells={}
        self.offset_cells=None

    def for_beds(self,bed_layout,*,offsets=False):
        if self.bed_layout!=bed_layout:
            self.bed_layout=bed_layout
            self.cells={}
            self.offset_cells=None
        if offsets:
            if self.offset_cells is None:
                self.offset_cells=[None]*self.area
            return self.offset_cells
        return self.cells


class L2ObservationFrame:
    """One immutable common boundary projected separately for each player."""
    def __init__(self,definitions,state,references,round_id,*,enabled_actions=(),_borrow_published=False,
                 _eager_observations=False,_validation_cache=None,_prior_cells=None,_static=None,
                 _cell_templates=None,_cell_scans=None,_action_masks=None):
        if not (_borrow_published and reuse_l2_boundary_validation(state,_validation_cache)):
            validate_l2_state(state,definitions,boundary=True,_cache=_validation_cache)
        identifier(round_id,'decision round id')
        # Only L2MatchBoundary may lend a previously published immutable
        # boundary; ordinary callers retain full isolation from their input.
        self._state=state if _borrow_published else deepcopy(state)
        self._definitions=definitions; self._round_id=round_id
        self._enabled_actions=frozenset(enabled_actions)
        self._feedback_context=None
        self._feedback_index=(_validation_cache.feedback if _validation_cache is not None and
                              _validation_cache.json_state is state and _borrow_published else None)
        self._feedback_events=(_validation_cache.ledger[2] if _validation_cache is not None and
                               _validation_cache.json_state is state and _validation_cache.ledger is not None else None)
        if not _borrow_published or _static is None:
            _static=(definitions.map.data,definitions.profile.data,definitions.scenario.data['players'])
        map_data,self._profile,self._roster=_static
        self._cell_templates=_cell_templates if self._feedback_index is not None else None
        self._action_masks=_action_masks if self._feedback_index is not None else None
        cell_layout=None if self._cell_templates is None else self._cell_templates.layout
        self._visibility=L2Visibility(self._state,definitions,_reuse_objects=True,_cell_layout=cell_layout,
                                      _cell_scans=_cell_scans if self._feedback_index is not None else None,
                                      _map=map_data,_radius=self._profile['visibility']['radius_blocks'])
        self._cells_by_team={}
        self._prior_cells=_prior_cells if _borrow_published else None
        self._break_block_scans={}
        self._players_and_objects_by_team={}
        self._player_candidates=None
        self._own_team_by_id={}
        self._teams=[]
        team_sizes={}
        for player in state['players'].values():
            if player['life']['kind']!='eliminated':
                tid=player['team_id']
                team_sizes[tid]=team_sizes.get(tid,0)+1
        for team in self._visibility.map['teams']:
            tid=team['team_id']
            remaining=team_sizes.get(tid,0)
            self._teams.append({'team_id':tid,'bed_status':state['teams'][tid]['bed_state']['status'],
                                'eliminated':remaining==0,'remaining_players':remaining})
        self._active_teams={team['team_id'] for team in self._teams if not team['eliminated']}
        self._references=references.update(self._visibility)
        self._visible_ids={team['team_id']:set(self._visibility.dynamic_instances(team['team_id']))
                           for team in self._visibility.map['teams']}
        self._cached_observations=None
        if _eager_observations:
            self._cached_observations={row['player_id']:self._project(row['player_id'])
                                       for row in self._roster}
        # Only an engine-owned plain boundary can lend inputs to a built-in
        # policy. Externally supplied values may have custom Python methods.
        self._stock_inputs=self._cached_observations if self._feedback_index is not None else None

    @property
    def references(self):
        return PublicReferenceState(self._definitions,self._state,self._references.data)

    def resolve_target(self,team_id,reference):
        return self._references.resolve(team_id,reference,self._visible_ids.get(team_id,set()))

    def observe(self,player_id):
        if self._cached_observations is not None:
            if player_id not in self._cached_observations:raise ValueError('Unknown player')
            return copy_l2_json(self._cached_observations[player_id])
        return copy_l2_json(self._project(player_id))

    def _team_cells(self,team_id):
        cells=self._cells_by_team.get(team_id)
        if cells is not None:
            charge_visits('observation_cells',len(cells))
            return cells
        visibility=self._visibility
        terrain=self._state['terrain']
        bed_layout=visibility.terrain.beds
        if self._cell_templates is not None and visibility.terrain._placed_blocks is not None:
            return self._owned_team_cells(team_id,visibility._cells(team_id),bed_layout)
        visible=visibility.cells(team_id)

        references=self._references._data['teams'][team_id]['instances']
        cells=[]
        first=None
        previous=None if self._prior_cells is None else self._prior_cells.get(team_id)
        if (previous is not None and previous[0] is terrain and previous[1]==bed_layout and
                previous[2] is references and previous[3]==visible):
            cells,scan=previous[4:]
            charge_visits('observation_cells',len(cells))
            self._cells_by_team[team_id]=cells
            self._break_block_scans[team_id]=scan
            return cells
        beds={(x,z):team_id for team_id,x,z in bed_layout}
        placements=visibility.terrain._placed_blocks
        if placements is not None:
            charge_visits('observation_cells',len(visible))
            ground=visibility.terrain.ground
            if not placements:
                cells=[{'x':x,'z':z,'ground':{'material':'original'} if (x,z) in ground else None,
                        'wall':None,'bed':beds.get((x,z))} for x,z in visible]
            else:
                for x,z in visible:
                    bridge=placements.get((x,-1,z)); wall=placements.get((x,0,z))
                    floor={'material':'original'} if (x,z) in ground else None
                    top=None
                    if bridge is not None:
                        floor={'material':bridge['kind'],'reference':references.get(bridge['instance_id'])}
                    if wall is not None:
                        top={'material':wall['kind'],'reference':references.get(wall['instance_id'])}
                    if first is None and (wall is not None or bridge is not None):first=len(cells)+1
                    cells.append({'x':x,'z':z,'ground':floor,'wall':top,'bed':beds.get((x,z))})
        else:
            cells,first=self._project_cells(team_id,visible,terrain,beds)
        self._cells_by_team[team_id]=cells
        scan=(first is not None,len(cells) if first is None else first)
        self._break_block_scans[team_id]=scan
        if self._prior_cells is not None:
            self._prior_cells[team_id]=(terrain,bed_layout,references,visible,cells,scan)
        return cells

    def _owned_team_cells(self,team_id,visible,bed_layout):
        visibility=self._visibility
        references=self._references._data['teams'][team_id]['instances']
        # The frame has already identified every visible placed block for
        # reference assignment. Entity-only changes leave the cell view valid.
        placed=tuple((x,z,layer,material,references.get(instance))
                     for (_,x,z,layer,material,_),instance in visibility._visible_blocks[team_id])
        signature=(bed_layout,visible,placed)
        previous=self._prior_cells.get(team_id)
        charge_visits('observation_cells',len(visible))
        if previous is not None and previous[0]==signature:
            cells,scan=previous[1:]
        else:
            cells,first=self._assemble_owned_cells(visible,bed_layout,placed)
            scan=(first is not None,len(cells) if first is None else first)
            self._prior_cells[team_id]=(signature,cells,scan)
        self._cells_by_team[team_id]=cells
        self._break_block_scans[team_id]=scan
        return cells

    def _assemble_owned_cells(self,visible,bed_layout,placed):
        if isinstance(visible,VisibleCellOffsets):
            return self._assemble_offset_cells(visible,bed_layout,placed)
        templates=self._cell_templates.for_beds(bed_layout)
        if not placed:
            try:
                return list(map(templates.__getitem__,visible)),None
            except KeyError:
                pass
        changes={}
        for x,z,layer,material,reference in placed:
            field='ground' if layer=='bridge' else 'wall'
            changes.setdefault((x,z),{})[field]={'material':material,'reference':reference}
        bed_cells={(x,z):team_id for team_id,x,z in bed_layout}
        ground=self._visibility.terrain.ground
        cells=[]; first=None
        for coordinate in visible:
            changed=changes.get(coordinate)
            cell=templates.get(coordinate) if changed is None else None
            if cell is None:
                x,z=coordinate
                cell={'x':x,'z':z,'ground':{'material':'original'} if coordinate in ground else None,
                      'wall':None,'bed':bed_cells.get(coordinate)}
                if changed is None:
                    templates[coordinate]=cell
                else:
                    cell.update(changed)
                    if first is None:first=len(cells)+1
            cells.append(cell)
        return cells,first

    def _assemble_offset_cells(self,visible,bed_layout,placed):
        templates=self._cell_templates.for_beds(bed_layout,offsets=True)
        indices=visible.indices
        cells=list(map(templates.__getitem__,indices))
        cold=None in cells
        if not cold and not placed:
            return cells,None
        left,bottom,depth=visible.layout
        changes={}
        for x,z,layer,material,reference in placed:
            offset=(x-left)*depth+z-bottom
            index=bisect_left(indices,offset)
            field='ground' if layer=='bridge' else 'wall'
            changes.setdefault(index,{})[field]={'material':material,'reference':reference}
        if cold:
            beds={(x,z):team_id for team_id,x,z in bed_layout}
            ground=self._visibility.terrain.ground
            for index,cell in enumerate(cells):
                if cell is not None:
                    continue
                offset=indices[index]
                x,z=left+offset//depth,bottom+offset%depth
                cell={'x':x,'z':z,'ground':{'material':'original'} if (x,z) in ground else None,
                      'wall':None,'bed':beds.get((x,z))}
                cells[index]=cell
                if index not in changes:
                    templates[offset]=cell
        for index,overlay in changes.items():
            cells[index]={**cells[index],**overlay}
        return cells,min(changes)+1 if changes else None

    def _project_cells(self,team_id,visible,terrain,beds):
        cells=[]; first=None
        for x,z in counted(visible,'observation_cells'):
            cell={'x':x,'z':z,'ground':None,'wall':None,'bed':beds.get((x,z))}
            for label,y in (('ground',-1),('wall',0)):
                block=terrain.get(f'{x},{y},{z}')
                if block is not None:
                    cell[label]={'material':block['kind']}
                    if block['kind'] != 'original':
                        cell[label]['reference']=self._references.reference(team_id,block['instance_id'])
                        if first is None:first=len(cells)+1
            cells.append(cell)
        return cells,first

    def _native_player_views(self,team_id):
        visibility=self._visibility
        if self._feedback_index is None or visibility._native_scan is None:
            return None
        if self._player_candidates is None:
            candidates=[]
            for row in self._roster:
                player=self._state['players'][row['player_id']]
                life=player['life']
                point=None
                if life['kind']=='alive' and not any(e['effect_type']=='invisibility' for e in life['effects']):
                    spatial=life['spatial']
                    point=(spatial['x'],spatial['z'])
                candidates.append((player,point))
            self._player_candidates=candidates
        teammates=[]; enemies=[]; points=[]
        for player,point in self._player_candidates:
            if player['team_id']==team_id:
                teammates.append(player)
            elif point is not None:
                enemies.append(player)
                points.append(point)
        if points:
            mask=visibility._enemy_mask(team_id,points,len(self._player_candidates))
            if mask is None:
                return None
            enemies=[_visible_enemy(player) for player in compress(enemies,mask)]
        else:
            charge_visits('observation_player_candidates',len(self._player_candidates))
        return [_team_member(player,_owned=True) for player in teammates],enemies

    def _player_views(self,team_id):
        native=self._native_player_views(team_id)
        if native is not None:
            return native
        visibility=self._visibility
        own=[]; enemies=[]
        for row in counted(self._roster,'observation_player_candidates'):
            player=self._state['players'][row['player_id']]; life=player['life']
            if player['team_id']==team_id:
                own.append(_team_member(player,_owned=self._feedback_index is not None)); continue
            if life['kind'] != 'alive' or any(effect['effect_type']=='invisibility' for effect in life['effects']):
                continue
            spatial=life['spatial']
            if visibility.visible(team_id,(spatial['x'],spatial['z']),_reuse_sight=True):
                enemies.append(_visible_enemy(player))
        return own,enemies

    def _players_and_objects(self,team_id):
        cached=self._players_and_objects_by_team.get(team_id)
        if cached is not None and replay_geometry(cached[1]):return cached[0]
        start=geometry_snapshot()
        visibility=self._visibility
        objects=[]
        for point,entity in counted(visibility.objects(team_id),'observation_objects'):
            value={'reference':self._references.reference(team_id,entity['entity_id']),
                   'kind':entity['kind'],'position':{'x':point[0],'z':point[1]}}
            if entity['kind']=='ground_item':
                value.update(item=entity['item_key'],quantity=entity['quantity'])
            elif entity['kind']=='arrow':
                value['velocity']={'x':entity['spatial']['velocity_x'],'z':entity['spatial']['velocity_z']}
            objects.append(value)
        objects.sort(key=lambda value:value['reference'])
        own,enemies=self._player_views(team_id)
        result=(own,enemies,objects)
        self._players_and_objects_by_team[team_id]=(result,geometry_delta(start,omit=('obstacle_build','obstacle_sort')))
        return result

    def _project(self,player_id):
        state=self._state
        if player_id not in state['players']: raise ValueError('Unknown player')
        if self._feedback_context is None:
            self._feedback_context=_feedback_context(state,self._round_id,_events=self._feedback_events,
                                                      _index=self._feedback_index)
        me=state['players'][player_id]; team_id=me['team_id']
        visibility=self._visibility; profile=self._profile; map_data=visibility.map
        cells=self._team_cells(team_id)
        own,enemies,objects=self._players_and_objects(team_id)
        own_team=self._own_team_by_id.get(team_id)
        if own_team is None:
            team_state=state['teams'][team_id]
            own_team={'upgrades':team_state['upgrades'] if self._feedback_index is not None
                      else deepcopy(team_state['upgrades']),
                      'traps':[INTERNAL_TO_PUBLIC[trap['trap_type']] for trap in team_state['trap_queue']]}
            self._own_team_by_id[team_id]=own_team
        chests=[]
        if me['life']['kind']=='alive':
            spatial=me['life']['spatial']
            for team in counted(map_data['teams'],'observation_chest_candidates'):
                owner=team['team_id']; target=team['chest']
                if owner != team_id and owner in self._active_teams: continue
                if math.hypot(spatial['x']-target['x'],spatial['z']-target['z']) > profile['container']['range_blocks']:
                    continue
                if not visibility.terrain.line_of_sight(Vec2(spatial['x'],spatial['z']),Vec2(target['x'],target['z']),
                                                        _cache=visibility._object_rays):
                    continue
                inventory=state['containers'][owner]['inventory']
                chests.append({'team_id':owner,'inventory':inventory if self._feedback_index is not None
                               else deepcopy(inventory)})
        observation={'protocol_version':1,'match_id':state['match_id'],'decision_round_id':self._round_id,
                'observed_tick':state['tick'],'self_player_id':player_id,'team_id':team_id,
                'action_required':me['life']['kind']=='alive' and bool(self._enabled_actions),
                'definitions':state['definition_ref'],'static_map':map_data,
                'rules':profile,'teams':self._teams,'own_team':own_team,'teammates':own,
                'visible_enemies':enemies,'visible_cells':cells,'visible_objects':objects,
                'accessible_chests':chests,'feedback':_feedback(state,player_id,self._round_id,
                         context=self._feedback_context,_index=self._feedback_index),
                'world_result':state['result']}
        observation['action_mask']=action_mask(observation,self._enabled_actions,
                                                _break_block_scan=self._break_block_scans[team_id],
                                                _owned_cache=self._action_masks)
        return observation


class L2MatchBoundary:
    """World plus per-team references and episode configuration, without tick execution."""
    def __init__(self,world,*,episode_limit_ticks,decision_interval=1,references=None,start_tick=None):
        if not isinstance(world,L2Boundary): raise ValueError('Expected L2 boundary')
        self._world=world
        state=self._published_state()
        self._start_tick=state['tick'] if start_tick is None else integer(start_tick,'start tick')
        self._limit=integer(episode_limit_ticks,'episode limit',1)
        self._interval=integer(decision_interval,'decision interval',1)
        if self._start_tick > state['tick'] or state['tick']-self._start_tick > self._limit:
            raise ValueError('Invalid episode progress')
        self._references=PublicReferenceState(world.definitions,state,references)
        self._observation_definitions=None
        self._cell_templates=None
        self._cell_projections={}
        self._cell_scans={}
        self._action_masks={}
        self._frame=None;self._last_observation_geometry=None
        current=state['execution']['round']
        if current is not None:
            if not current['sealed']: raise ValueError('Cannot restore an unsealed match boundary')
            if current['observed_tick']==state['tick']:
                if state['result'] is not None or state['tick']-self._start_tick>=self._limit:
                    raise ValueError('Finished episode cannot have a current sealed round')
                frame,frame_references=self._build_frame(state,current['id'],getattr(world,'policy_action_kinds',()),
                                                         reconstruction=True)
                if frame_references.data != self._references.data:
                    raise ValueError('Snapshot is missing visible reference assignments')
                if state['tick'] == self._start_tick:
                    for team,entry in self._references.data['teams'].items():
                        if set(entry['instances']) != frame._visible_ids[team]:
                            raise ValueError('Initial boundary has non-visible reference assignments')
                self._frame=frame
        elif state['tick'] == self._start_tick and any(
                entry['instances'] for entry in self._references.data['teams'].values()):
            raise ValueError('Initial boundary cannot contain references before observation')

    @property
    def state(self): return self._world.state

    def _published_state(self):
        """Internal read-only reference; public state and observations stay detached."""
        return getattr(self._world,'_published',self._world._state)

    def _ended(self):
        state=self._published_state()
        return state['result'] is not None or state['tick']-self._start_tick>=self._limit

    def _build_frame(self,state,round_id,enabled_actions,*,reconstruction=False):
        limit=state['execution_limits'].get('observation_geometry_work_per_round')
        def build(eager):
            definitions=self._world.definitions
            cached=self._observation_definitions
            if cached is None or cached[0] is not definitions:
                cached=(definitions,(definitions.map.data,definitions.profile.data,
                                     definitions.scenario.data['players']))
                self._observation_definitions=cached
                self._cell_projections.clear()
                self._cell_scans.clear()
                self._action_masks.clear()
                bounds=cached[1][0]['bounds']
                area=(bounds['max_x']-bounds['min_x'])*(bounds['max_z']-bounds['min_z'])
                self._cell_templates=_CellTemplates(bounds) if area<=14_400 else None
            terrain_cache=getattr(self._world,'_terrain_cache',None)
            with terrain_cache.scope() if terrain_cache is not None else nullcontext():
                frame=L2ObservationFrame(definitions,state,self._references,round_id,
                    enabled_actions=enabled_actions,_borrow_published=True,_eager_observations=eager,
                    _validation_cache=getattr(self._world,'_validation_cache',None),_prior_cells=self._cell_projections,
                    _static=cached[1],_cell_templates=self._cell_templates,_cell_scans=self._cell_scans,
                    _action_masks=self._action_masks)
            return frame,frame._references._checked(state)
        if limit is None:return build(False)
        revision=state['execution_limits'].get('geometry_accounting_revision',1)
        # Sealed input arrived after the original observation and can enlarge
        # the history scanned during reconstruction. Bound that separate work
        # from the validated snapshot rather than charging it to the earlier
        # decision's geometry budget. The factor covers the fixed 12-seat
        # frame's repeated scans; update it if new reconstruction loops are added.
        reconstructing_history=reconstruction and revision>=3
        extra_limit=None
        if reconstructing_history:
            execution=state['execution']
            size=sum(len(execution[name]) for name in ('pending_tasks','pending_intents','pending_requests',
                                                       'seen_messages','round_history'))+len(state['entities'])
            size+=sum(len(rows) for name in ('request_records','action_outcomes','packet_errors')
                      for rows in execution[name].values())
            extra_limit=min(MAX_SAFE_INTEGER,32*(size+1))
        with geometry_work(limit,revision=revision,extra_limit=extra_limit) as meter:
            try:return build(True)
            finally:self._last_observation_geometry=meter.report()

    def open_round(self,round_id):
        if self._ended(): raise ValueError('Finished episode cannot open a new round')
        identifier(round_id,'decision round id')
        if getattr(self._world,'fault',None) is not None:
            raise WorldFault('Faulted world cannot accept input; restore a complete snapshot')
        # Allocate every team's visible references before changing the world. Failure is atomic.
        try:
            frame,references=self._build_frame(self._published_state(),round_id,
                                               getattr(self._world,'policy_action_kinds',()))
        except Exception as error:
            fail=getattr(self._world,'_fail_boundary',None)
            if callable(fail): fail('preparing observation',error)
            raise
        self._world.open_round(round_id)
        self._references=references
        self._frame=frame

    def observe(self,player_id):
        if getattr(self._world,'fault',None) is not None:
            raise WorldFault('Faulted world cannot produce observations; restore a complete snapshot')
        if self._frame is None and not self._ended(): raise ValueError('Open a decision round first')
        state=self._published_state()
        if player_id not in state['players']: raise ValueError('Unknown player')
        if self._frame is None and self._ended():
            name=f"terminal-{state['tick']}"; index=0
            while name in state['execution']['round_history']:
                index+=1; name=f"terminal-{state['tick']}-{index}"
            try:
                frame,references=self._build_frame(state,name,())
            except Exception as error:
                fail=getattr(self._world,'_fail_boundary',None)
                if callable(fail): fail('preparing terminal observation',error)
                raise
            self._references=references; self._frame=frame
        try:
            return self._frame.observe(player_id)
        except Exception as error:
            fail=getattr(self._world,'_fail_boundary',None)
            if callable(fail): fail('projecting observation',error)
            raise

    def _eager_projections(self):
        """Lend immutable projections to the recorder after a successful open."""
        if (self._frame is None or getattr(self._world,'fault',None) is not None or
                getattr(self.observe,'__func__',None) is not L2MatchBoundary.observe):
            return None
        return self._frame._cached_observations

    def resolve_target(self,player_id,reference):
        if self._frame is None: raise ValueError('Open a decision round first')
        state=self._published_state()
        if player_id not in state['players']: raise ValueError('Unknown player')
        team_id=state['players'][player_id]['team_id']
        visibility=L2Visibility(state,self._world.definitions)
        references=self._references._checked(state)
        return references.resolve(team_id,reference,set(visibility.dynamic_instances(team_id)))

    def receive_actions_batch(self,packets):
        if self._ended(): raise ValueError('Finished episode cannot accept input')
        return self._world.receive_actions_batch(packets)

    def receive_actions(self,packet):
        if self._ended(): raise ValueError('Finished episode cannot accept input')
        return self._world.receive_actions(packet)

    def seal_round(self):
        if self._ended(): raise ValueError('Finished episode cannot seal input')
        self._world.seal_round()

    def advance(self):
        """Advance a supported engine one tick without returning private state."""
        if self._ended(): raise ValueError('Episode is already finished or its external limit reached')
        advance=getattr(self._world,'step',None)
        if not callable(advance): raise ValueError('L2 world tick processor is unavailable')
        bind=getattr(self._world,'set_public_references',None)
        limits=self._published_state()['execution_limits']
        revision=limits.get('geometry_accounting_revision',1)
        def run():
            if callable(bind):
                try:
                    bind_owned=getattr(self._world,'_bind_owned_references',None)
                    if bind_owned is None:bind(self._references.data)
                    else:bind_owned(self._references)
                except Exception as error:
                    fail=getattr(self._world,'_fail_boundary',None)
                    if revision>=2 and callable(fail):fail('preparing public references',error)
                    raise
            step_for_match=getattr(self._world,'_step_for_match',None)
            return advance() if step_for_match is None else step_for_match(advance)
        if revision>=2 and callable(getattr(self._world,'_run_geometry_limited',None)):
            with geometry_work(limits['geometry_work_per_tick'],revision=revision,shareable=True) as meter:
                try:published=run()
                finally:self._world._last_geometry_work=meter.report()
        else:published=run()
        self._frame=None
        return {'tick':published['tick'],'terminated':published['result'] is not None,
                'truncated':published['tick']-self._start_tick>=self._limit}

    def _snapshot_view(self):
        state=self._published_state();current=state['execution']['round']
        if current is not None and not current['sealed']:
            raise ValueError('Cannot snapshot an unsealed match boundary')
        world={'kind':'bedwars-l2-world-boundary','schema_version':2,'runtime':runtime_info(),
               'boundary_revision':'l2-s5-1','boundary_engine':self._world.boundary_engine,
               'definition_ref':state['definition_ref'],'state':state}
        return {'kind':'bedwars-l2-match-boundary','schema_version':1,'world':world,
                'public_references':self._references._data,
                'episode':{'start_tick':self._start_tick,'limit_ticks':self._limit,'decision_interval':self._interval}}

    def _snapshot_size_fault(self):
        error=ValueError('L2 match snapshot utf8_bytes budget exceeded')
        fail=getattr(self._world,'_fail_boundary',None)
        if callable(fail) and getattr(self._world,'fault',None) is None:
            fail('creating match snapshot',error)
        raise error

    def _borrow_snapshot(self):
        """Share the exact recording view when the built-in snapshot path owns it."""
        from bedwars_arena.core.l2_s3_engine import L2S3Engine
        if (getattr(self.snapshot,'__func__',None) is L2MatchBoundary.snapshot and
                getattr(self._world.snapshot,'__func__',None) is L2S3Engine.snapshot):
            return self._snapshot_view()
        return None

    def snapshot(self):
        view=self._snapshot_view();state=view['world']['state']
        limit=state['execution_limits'].get('match_snapshot_utf8_bytes')
        if limit is not None and _json_exceeds_limit(view,limit):self._snapshot_size_fault()
        return {**view,'world':self._world.snapshot(),'public_references':self._references.data}

    @classmethod
    def restore(cls,snapshot,definitions,*,world_type=L2Boundary):
        if not isinstance(snapshot,dict) or set(snapshot) != {'kind','schema_version','world','public_references','episode'}:
            raise ValueError('Invalid L2 match snapshot')
        if snapshot['kind'] != 'bedwars-l2-match-boundary' or type(snapshot['schema_version']) is not int or snapshot['schema_version'] != 1:
            raise ValueError('Unsupported L2 match snapshot')
        episode=snapshot['episode']
        if not isinstance(episode,dict) or set(episode) != {'start_tick','limit_ticks','decision_interval'}:
            raise ValueError('Invalid L2 episode configuration')
        if not isinstance(world_type,type) or not issubclass(world_type,L2Boundary):
            raise ValueError('Invalid L2 world type')
        world=world_type.restore(snapshot['world'],definitions)
        match=cls(world,episode_limit_ticks=episode['limit_ticks'],decision_interval=episode['decision_interval'],
                  start_tick=episode['start_tick'],references=snapshot['public_references'])
        limit=match._published_state()['execution_limits'].get('match_snapshot_utf8_bytes')
        if limit is not None and _json_exceeds_limit(snapshot,limit):
            raise ValueError('L2 match snapshot utf8_bytes budget exceeded')
        return match
