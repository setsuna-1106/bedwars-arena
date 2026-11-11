"""L2 player projections and complete match-boundary reference persistence."""
from copy import deepcopy
import json
import math

from bedwars_arena.core.l2_state import L2Boundary, _message_cache, validate_l2_state
from bedwars_arena.core.l2_capacity import _json_exceeds_limit
from bedwars_arena.core.geometry_work import charge, counted, geometry_work
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.core.world import WorldFault
from bedwars_arena.core.time import MAX_SAFE_INTEGER, identifier, integer
from bedwars_arena.core.l2_traps import INTERNAL_TO_PUBLIC
from .l2_action_mask import action_mask
from .l2_feedback import public_reason, public_result
from .l2_public_refs import PublicReferenceState
from .l2_visibility import L2Visibility


def _team_member(player):
    life = player['life']
    result = {'player_id':player['player_id'],'team_id':player['team_id'],
              'life_index':player['life_index'],'life':life['kind']}
    if life['kind'] == 'alive':
        spatial = life['spatial']
        result.update(position={'x':spatial['x'],'z':spatial['z']},
                      facing={'x':spatial['facing_x'],'z':spatial['facing_z']},
                      health=life['vitality']['health'],absorption=life['vitality']['absorption'],
                      armor_tier=player['progression']['armor_tier'],held_item=life['held_item'],
                      inventory=deepcopy(life['inventory']),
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


def _feedback_context(state,round_id):
    """Collect the common event window once for an immutable observation frame."""
    execution=state['execution']
    earlier=[tick for identifier,tick in counted(execution['round_history'].items(),'feedback_round_scans',since=3)
             if identifier!=round_id and tick<state['tick']]
    since=max(earlier,default=state['tick'])
    previous_ids={identifier for identifier,tick in counted(execution['round_history'].items(),'feedback_round_scans',since=3)
                  if identifier!=round_id and tick==since}
    hits={};alarms={}
    for encoded in counted(execution['seen_messages'].values(),'feedback_message_scans',since=3):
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


def _feedback(state,player_id,round_id,*,context=None,_enforce_budget=True):
    execution=state['execution']
    context=_feedback_context(state,round_id) if context is None else context
    since=context['since'];previous_ids=context['previous_ids']
    results=[]
    request_records=execution['request_records'].get(player_id,{})
    charge('feedback_request_sort_items',len(request_records),since=3)
    for _,entry in counted(sorted(request_records.items()),'feedback_request_checks',since=3):
        value=entry['result']
        if (value['decision_round_id'] == round_id or value['processed_tick'] is None or
                not since<value['processed_tick']<=state['tick']):
            continue
        results.append(public_result(value))
    errors=[{'reason':public_reason(error['reason']),'decision_round_id':error.get('decision_round_id')}
            for error in counted(execution['packet_errors'].get(player_id,[]),'feedback_error_checks',since=3)
            if isinstance(error,dict) and error.get('decision_round_id') in previous_ids and isinstance(error.get('reason'),str)]
    outcomes=[{'request_id':item['request_id'],'at_tick':item['at_tick'],
               'status':item['status'],'reason':public_reason(item['reason'])}
              for item in counted(execution['action_outcomes'].get(player_id,[]),'feedback_outcome_checks',since=3)
              if since<item['at_tick']<=state['tick']]
    team_id=state['players'][player_id]['team_id']
    hits=[{'kind':'hit','tick':tick} for tick in context['hits'].get(player_id,())]
    alarms=[{'team_id':team_id,'trap_type':payload['trap_type'],'tick':tick}
            for tick,payload in context['alarms'].get(team_id,())]
    hits.sort(key=lambda value:value['tick'])
    alarms.sort(key=lambda value:(value['tick'],value['trap_type']))
    if _enforce_budget and sum(map(len,(results,errors,outcomes,hits,alarms)))>state['execution_limits']['pending_feedback_per_player']:
        raise ValueError('L2 feedback budget exceeded')
    return {'request_results':results,'packet_errors':errors,'action_outcomes':outcomes,
            'hit_events':hits,'trap_alarms':alarms}


class L2ObservationFrame:
    """One immutable common boundary projected separately for each player."""
    def __init__(self,definitions,state,references,round_id,*,enabled_actions=(),_borrow_published=False,
                 _eager_observations=False):
        validate_l2_state(state,definitions,boundary=True)
        identifier(round_id,'decision round id')
        # Only L2MatchBoundary may lend a previously published immutable
        # boundary; ordinary callers retain full isolation from their input.
        self._state=state if _borrow_published else deepcopy(state)
        self._definitions=definitions; self._round_id=round_id
        self._enabled_actions=frozenset(enabled_actions)
        self._feedback_context=None
        self._visibility=L2Visibility(self._state,definitions)
        self._references=references.update(self._visibility)
        self._visible_ids={team['team_id']:set(self._visibility.dynamic_instances(team['team_id']))
                           for team in definitions.map.data['teams']}
        self._cached_observations=None
        if _eager_observations:
            self._cached_observations={row['player_id']:self._project(row['player_id'])
                                       for row in definitions.scenario.data['players']}

    @property
    def references(self):
        return PublicReferenceState(self._definitions,self._state,self._references.data)

    def resolve_target(self,team_id,reference):
        return self._references.resolve(team_id,reference,self._visible_ids.get(team_id,set()))

    def observe(self,player_id):
        if self._cached_observations is not None:
            if player_id not in self._cached_observations:raise ValueError('Unknown player')
            return deepcopy(self._cached_observations[player_id])
        return self._project(player_id)

    def _project(self,player_id):
        state=self._state; definitions=self._definitions
        if player_id not in state['players']: raise ValueError('Unknown player')
        if self._feedback_context is None:
            self._feedback_context=_feedback_context(state,self._round_id)
        me=state['players'][player_id]; team_id=me['team_id']
        visibility=self._visibility; profile=definitions.profile.data; map_data=definitions.map.data
        cells=[]
        beds={(team['bed']['x'],team['bed']['z']):team['team_id'] for team in map_data['teams']
              if state['teams'][team['team_id']]['bed_state']['status']=='present'}
        for x,z in counted(visibility.cells(team_id),'observation_cells'):
            cell={'x':x,'z':z,'ground':None,'wall':None,'bed':beds.get((x,z))}
            for label,y in (('ground',-1),('wall',0)):
                block=state['terrain'].get(f'{x},{y},{z}')
                if block is not None:
                    cell[label]={'material':block['kind']}
                    if block['kind'] != 'original':
                        cell[label]['reference']=self._references.reference(team_id,block['instance_id'])
            cells.append(cell)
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
        own=[]; enemies=[]
        for row in counted(definitions.scenario.data['players'],'observation_player_candidates'):
            player=state['players'][row['player_id']]; life=player['life']
            if player['team_id']==team_id:
                own.append(_team_member(player)); continue
            if life['kind'] != 'alive' or any(effect['effect_type']=='invisibility' for effect in life['effects']):
                continue
            spatial=life['spatial']
            if visibility.visible(team_id,(spatial['x'],spatial['z'])):
                enemies.append(_visible_enemy(player))
        teams=[]
        for team in map_data['teams']:
            tid=team['team_id']; members=[p for p in state['players'].values() if p['team_id']==tid]
            available=sum(p['life']['kind'] != 'eliminated' for p in members)
            teams.append({'team_id':tid,'bed_status':state['teams'][tid]['bed_state']['status'],
                          'eliminated':available==0,'remaining_players':available})
        team_state=state['teams'][team_id]
        own_team={'upgrades':deepcopy(team_state['upgrades']),
                  'traps':[INTERNAL_TO_PUBLIC[trap['trap_type']] for trap in team_state['trap_queue']]}
        chests=[]
        if me['life']['kind']=='alive':
            spatial=me['life']['spatial']
            for team in counted(map_data['teams'],'observation_chest_candidates'):
                owner=team['team_id']; target=team['chest']
                owner_active=any(p['team_id']==owner and p['life']['kind']!='eliminated' for p in state['players'].values())
                if owner != team_id and owner_active: continue
                if math.hypot(spatial['x']-target['x'],spatial['z']-target['z']) > profile['container']['range_blocks']:
                    continue
                from bedwars_arena.core.geometry import Vec2
                if not visibility.terrain.line_of_sight(Vec2(spatial['x'],spatial['z']),Vec2(target['x'],target['z'])):
                    continue
                chests.append({'team_id':owner,'inventory':deepcopy(state['containers'][owner]['inventory'])})
        observation={'protocol_version':1,'match_id':state['match_id'],'decision_round_id':self._round_id,
                'observed_tick':state['tick'],'self_player_id':player_id,'team_id':team_id,
                'action_required':me['life']['kind']=='alive' and bool(self._enabled_actions),
                'definitions':deepcopy(state['definition_ref']),'static_map':deepcopy(map_data),
                'rules':deepcopy(profile),'teams':teams,'own_team':own_team,'teammates':own,
                'visible_enemies':enemies,'visible_cells':cells,'visible_objects':objects,
                'accessible_chests':chests,'feedback':_feedback(state,player_id,self._round_id,context=self._feedback_context),
                'world_result':deepcopy(state['result'])}
        observation['action_mask']=action_mask(observation,self._enabled_actions)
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
            frame=L2ObservationFrame(self._world.definitions,state,self._references,round_id,
                enabled_actions=enabled_actions,_borrow_published=True,_eager_observations=eager)
            return frame,frame.references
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

    def resolve_target(self,player_id,reference):
        if self._frame is None: raise ValueError('Open a decision round first')
        state=self._published_state()
        if player_id not in state['players']: raise ValueError('Unknown player')
        team_id=state['players'][player_id]['team_id']
        visibility=L2Visibility(state,self._world.definitions)
        references=PublicReferenceState(self._world.definitions,state,self._references.data)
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
                try:bind(self._references.data)
                except Exception as error:
                    fail=getattr(self._world,'_fail_boundary',None)
                    if revision>=2 and callable(fail):fail('preparing public references',error)
                    raise
            return advance()
        if revision>=2 and callable(getattr(self._world,'_run_geometry_limited',None)):
            with geometry_work(limits['geometry_work_per_tick'],revision=revision,shareable=True) as meter:
                try:published=run()
                finally:self._world._last_geometry_work=meter.report()
        else:published=run()
        self._frame=None
        return {'tick':published['tick'],'terminated':published['result'] is not None,
                'truncated':published['tick']-self._start_tick>=self._limit}

    def snapshot(self):
        state=self._published_state();current=state['execution']['round']
        if current is not None and not current['sealed']:
            raise ValueError('Cannot snapshot an unsealed match boundary')
        limit=state['execution_limits'].get('match_snapshot_utf8_bytes')
        if limit is not None:
            # Borrow only immutable, engine-owned data for the size preflight.
            # A successful result below still contains independent copies.
            world={'kind':'bedwars-l2-world-boundary','schema_version':2,'runtime':runtime_info(),
                   'boundary_revision':'l2-s5-1','boundary_engine':self._world.boundary_engine,
                   'definition_ref':state['definition_ref'],'state':state}
            view={'kind':'bedwars-l2-match-boundary','schema_version':1,'world':world,
                  'public_references':self._references._data,
                  'episode':{'start_tick':self._start_tick,'limit_ticks':self._limit,'decision_interval':self._interval}}
            if _json_exceeds_limit(view,limit):
                error=ValueError('L2 match snapshot utf8_bytes budget exceeded')
                fail=getattr(self._world,'_fail_boundary',None)
                if callable(fail) and getattr(self._world,'fault',None) is None:
                    fail('creating match snapshot',error)
                raise error
        return {'kind':'bedwars-l2-match-boundary','schema_version':1,'world':self._world.snapshot(),
                'public_references':self._references.data,
                'episode':{'start_tick':self._start_tick,'limit_ticks':self._limit,'decision_interval':self._interval}}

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
