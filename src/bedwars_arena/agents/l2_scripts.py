"""Deterministic L2 economic builder, defender and tool raider policies.

Every decision uses only the supplied authorized observation and a serializable
per-player session. Unknown cells are never treated as current empty terrain.
"""
from bisect import bisect_left
from collections import deque
from contextvars import ContextVar
from copy import deepcopy
import math

from ._l2_stock_native import new_route_memo, prepare_cached_routes, unchanged_policy

from bedwars_arena.core._l2_data_native import (bounded_route_coordinates, plain_state_json,
                                              prepare_visible_routes, route_on_grid, visible_route)
from bedwars_arena.core.geometry import AABB, Vec2, distance_to_aabb, segment_enters_interior
from bedwars_arena.core.l2_state import _plain_json_values


_DIRECTIONS=('north','east','south','west')
_NEIGHBORS=((0,-1),(1,0),(0,1),(-1,0))
_ACTIVE_TOPOLOGY=ContextVar('l2_stock_policy_topology',default=None)
_UNBUILT=object()
_ROUTE_MEMO_KEY=object()


def _rotate_cell(x,z,count):
    for _ in range(count): x,z=z,-x-1
    return x,z


def _topology_for(observation):
    topology=_ACTIVE_TOPOLOGY.get()
    return topology if topology is not None and topology.cells is observation['visible_cells'] else None


def _cell_coordinate(cell):
    return cell['x'],cell['z']


def _cell_map(cells):
    return {(cell['x'],cell['z']):cell for cell in cells}


def _cells(observation):
    topology=_topology_for(observation)
    return _cell_map(observation['visible_cells']) if topology is None else topology.coordinate_map()


def _walkable(cell):
    return cell is not None and cell['ground'] is not None and cell['wall'] is None and cell['bed'] is None


def _visible_route(observation,position,target):
    """Return one reachable visible cell, or None; never infer unknown terrain."""
    start=(math.floor(position['x']),math.floor(position['z']))
    topology=_topology_for(observation)
    if topology is not None:
        return topology.route(start,target)
    handled,step=visible_route(observation['visible_cells'],start,target)
    if handled:return step
    return _python_route(_cells(observation),start,target)


def _python_route(known,start,target):
    if not _walkable(known.get(start)): return None
    queue=deque([start]); parent={start:None}; depth={start:0}
    while queue:
        cell=queue.popleft()
        for dx,dz in _NEIGHBORS:
            other=(cell[0]+dx,cell[1]+dz)
            if other not in parent and _walkable(known.get(other)):
                parent[other]=cell; depth[other]=depth[cell]+1; queue.append(other)
    goal=min(parent,key=lambda cell:((cell[0]+0.5-target[0])**2+(cell[1]+0.5-target[1])**2,
                                    depth[cell],cell[0],cell[1]))
    if goal==start: return start
    while parent[goal]!=start: goal=parent[goal]
    return goal


def _sight(observation,start,end,*,ignore=None):
    topology=_topology_for(observation)
    if topology is not None:
        return all(key==ignore or not segment_enters_interior(start,end,box)
                   for key,box in topology.obstacles())
    for cell in observation['visible_cells']:
        key=(cell['x'],cell['z'])
        if key==ignore: continue
        if cell['wall'] is not None or cell['bed'] is not None:
            if segment_enters_interior(start,end,AABB(key[0],key[0]+1,key[1],key[1]+1)):
                return False
    return True


def _visible_walls(observation):
    topology=_topology_for(observation)
    return observation['visible_cells'] if topology is None else topology.walls()


def _enemy_boxes(enemies,width,depth):
    for enemy in enemies:
        point=Vec2(enemy['position']['x'],enemy['position']['z'])
        yield enemy,point,AABB.centered(point,width,depth)


class _StockTopology:
    """Internal indexes and bounded route results for one exact visible cell list."""
    def __init__(self,cells,route_memo=None):
        self.cells=cells
        self._route_memo=route_memo
        self._coordinate_map=None
        self._obstacles=None
        self._walls=None
        self._grid=_UNBUILT
        self._route_results={}
        self._enemy_view=None

    def get(self,coordinate):
        # Frame projections retain the lexicographic order of visible cells.
        index=bisect_left(self.cells,coordinate,key=_cell_coordinate)
        if index<len(self.cells):
            cell=self.cells[index]
            if _cell_coordinate(cell)==coordinate:
                return cell
        return None

    def enemy_boxes(self,enemies,width,depth):
        cached=self._enemy_view
        if cached is None or cached[0] is not enemies or cached[1] is not width or cached[2] is not depth:
            cached=(enemies,width,depth,tuple(_enemy_boxes(enemies,width,depth)))
            self._enemy_view=cached
        return cached[3]

    def coordinate_map(self):
        if self._coordinate_map is None:
            self._coordinate_map=_cell_map(self.cells)
        return self._coordinate_map

    def _index_obstacles(self):
        obstacles=[]; walls=[]
        for cell in self.cells:
            if cell['wall'] is not None:
                walls.append(cell)
            elif cell['bed'] is None:
                continue
            x,z=cell['x'],cell['z']
            obstacles.append(((x,z),AABB(x,x+1,z,z+1)))
        self._obstacles=tuple(obstacles)
        self._walls=tuple(walls)

    def obstacles(self):
        if self._obstacles is None:
            self._index_obstacles()
        return self._obstacles

    def walls(self):
        if self._walls is None:
            self._index_obstacles()
        return self._walls

    def route(self,start,target):
        key=(start,target)
        cached=self._route_results.get(key,_UNBUILT)
        if cached is not _UNBUILT:
            return cached
        if self._grid is not None and bounded_route_coordinates(start,target):
            if self._grid is _UNBUILT:
                self._grid=(prepare_visible_routes(self.cells) if self._route_memo is None else
                            prepare_cached_routes(self.cells,self._route_memo))
            step=(_python_route(self.coordinate_map(),start,target) if self._grid is None
                  else route_on_grid(self._grid,start,target))
        else:
            step=_python_route(self.coordinate_map(),start,target)
        if len(self._route_results)>=128:
            self._route_results.clear()
        self._route_results[key]=step
        return step


class _Script:
    name='l2-script'; version='1.1'
    retain_bridge_progress=False

    def __init__(self,*,builder_id=None):
        self.builder_id=builder_id; self.player_id=None; self.team_id=None
        self.life_index=None; self.move=None; self.pending_move=None
        self.interaction=None; self.pending_interaction=None; self.pending_buy=None
        self.bridge_index=0; self.sequence=0

    def on_start(self,context):
        self.player_id=context['player_id']; self.team_id=context['team_id']

    def save_session(self):
        return {key:deepcopy(getattr(self,key)) for key in ('builder_id','player_id','team_id','life_index',
            'move','pending_move','interaction','pending_interaction','pending_buy','bridge_index','sequence')}

    def restore_session(self,state):
        keys={'builder_id','player_id','team_id','life_index','move','pending_move','interaction',
              'pending_interaction','pending_buy','bridge_index','sequence'}
        if not isinstance(state,dict) or set(state)!=keys or type(state['bridge_index']) is not int or not 0<=state['bridge_index']<=27 or type(state['sequence']) is not int or state['sequence']<0:
            raise ValueError('Invalid L2 script session')
        for key in keys: setattr(self,key,deepcopy(state[key]))

    def _request(self,observation,kind,payload):
        self.sequence+=1
        return {'request_id':f"{self.name}-{observation['observed_tick']}-{self.sequence}",
                'kind':kind,'payload':deepcopy(payload)}

    def _feedback(self,observation):
        feedback=observation['feedback']
        seen=set()
        for result in feedback['request_results']:
            rid=result['request_id']; seen.add(rid); applied=result['status']=='applied'
            if applied and rid.endswith(f'-{self.player_id}-fallback-m'):
                self.move=None; self.pending_move=None
            if applied and rid.endswith(f'-{self.player_id}-fallback-i'):
                self.interaction=None; self.pending_interaction=None
            if self.pending_move is not None and rid==self.pending_move['id']:
                if applied: self.move=deepcopy(self.pending_move['value'])
                self.pending_move=None
            if self.pending_interaction is not None and rid==self.pending_interaction['id']:
                if applied:
                    self.interaction=(None if self.pending_interaction['kind']=='cancel' else
                                      deepcopy(self.pending_interaction))
                self.pending_interaction=None
            if self.pending_buy is not None and rid==self.pending_buy['id']:
                self.pending_buy=None
        for name in ('pending_move','pending_interaction','pending_buy'):
            pending=getattr(self,name)
            if pending is not None and pending['tick']<observation['observed_tick'] and pending['id'] not in seen:
                setattr(self,name,None)
        for outcome in feedback['action_outcomes']:
            if self.interaction is not None and outcome['request_id']==self.interaction['id']:
                self.interaction=None

    def _movement(self,observation,requests,direction):
        desired=None if direction==(0,0) else {'x':direction[0],'z':direction[1]}
        if self.pending_move is not None or self.move==desired: return
        request=self._request(observation,'cancel',{'channel':'movement'}) if desired is None else self._request(observation,'move',desired)
        requests.append(request); self.pending_move={'id':request['request_id'],'value':desired,'tick':observation['observed_tick']}

    def _interaction(self,observation,requests,kind,payload):
        if self.pending_interaction is not None: return
        if self.interaction is not None and self.interaction['kind']==kind and self.interaction['payload']==payload: return
        request=self._request(observation,kind,payload); requests.append(request)
        self.pending_interaction={'id':request['request_id'],'kind':kind,'payload':deepcopy(payload),
                                  'tick':observation['observed_tick']}

    def _cancel_interaction(self,observation,requests):
        if self.pending_interaction is None and self.interaction is not None:
            self._interaction(observation,requests,'cancel',{'channel':'interaction'})

    def _turn(self,observation,me,requests,target):
        dx,dz=target[0]-me['position']['x'],target[1]-me['position']['z']; length=math.hypot(dx,dz)
        if length and (abs(me['facing']['x']-dx/length)>1e-7 or abs(me['facing']['z']-dz/length)>1e-7):
            requests.append(self._request(observation,'turn',{'x':dx,'z':dz}))

    def _select(self,observation,me,requests,item):
        if me['held_item']!=item and item in me['inventory']:
            requests.append(self._request(observation,'select_item',{'item':item}))

    def _go(self,observation,me,requests,target,*,tolerance=0.16):
        pos=me['position']; dx,dz=target[0]-pos['x'],target[1]-pos['z']
        if math.hypot(dx,dz)<=tolerance:
            self._movement(observation,requests,(0,0)); return True
        step=_visible_route(observation,pos,target)
        if step is None:
            self._movement(observation,requests,(0,0)); return False
        current=(math.floor(pos['x']),math.floor(pos['z']))
        center=(current[0]+0.5,current[1]+0.5)
        # Align only across the travel axis; recentering along it every tick
        # would reverse a player halfway between adjacent cell centers.
        if step==current:
            if current[0]<=target[0]<=current[0]+1 and current[1]<=target[1]<=current[1]+1:
                waypoint=target
            else:
                self._movement(observation,requests,(0,0)); return False
        elif step[0]!=current[0] and abs(pos['z']-center[1])>0.11:
            waypoint=(pos['x'],center[1])
        elif step[1]!=current[1] and abs(pos['x']-center[0])>0.11:
            waypoint=(center[0],pos['z'])
        else: waypoint=(step[0]+0.5,step[1]+0.5)
        dx,dz=waypoint[0]-pos['x'],waypoint[1]-pos['z']
        direction=((1 if dx>0 else -1,0) if abs(dx)>0.11 else
                   (0,1 if dz>0 else -1) if abs(dz)>0.11 else (0,0))
        self._movement(observation,requests,direction); return False

    def _combat(self,observation,me,requests):
        topology=_topology_for(observation)
        enemies=observation['visible_enemies']
        if topology is not None and not enemies:
            return False
        origin=Vec2(me['position']['x'],me['position']['z']); physics=observation['rules']['physics']
        width,depth=physics['player_width'],physics['player_depth']
        boxes=_enemy_boxes(enemies,width,depth) if topology is None else topology.enemy_boxes(enemies,width,depth)
        attack_range=observation['rules']['combat']['range_blocks']
        candidates=[]
        for enemy,point,box in boxes:
            distance=distance_to_aabb(origin,box)
            if distance<=attack_range and _sight(observation,origin,point):
                candidates.append((distance,enemy['player_id'],point))
        if not candidates: return False
        _,_,point=min(candidates,key=lambda item:(item[0],item[1]))
        self._movement(observation,requests,(0,0)); self._turn(observation,me,requests,(point.x,point.z))
        sword=next((item for item in ('diamond_sword','iron_sword','wooden_sword') if item in me['inventory']),None)
        if sword: self._select(observation,me,requests,sword)
        self._interaction(observation,requests,'attack',{})
        return True

    def _buy(self,observation,requests,product):
        if self.pending_buy is None:
            request=self._request(observation,'buy',{'product':product}); requests.append(request)
            self.pending_buy={'id':request['request_id'],'tick':observation['observed_tick']}

    def _own_definition(self,observation):
        return next(team for team in observation['static_map']['teams'] if team['team_id']==self.team_id)

    def _generator(self,observation):
        return next(generator['position'] for generator in observation['static_map']['generators']
                    if generator['team_id']==self.team_id and generator['kind']=='base_iron')

    def _seek_opponent(self,observation,me,requests):
        """Pursue visible enemies or an active team's public base location."""
        self._cancel_interaction(observation,requests)
        position=me['position'];visible=observation['visible_enemies']
        if visible:
            enemy=min(visible,key=lambda item:((item['position']['x']-position['x'])**2+
                                               (item['position']['z']-position['z'])**2,item['player_id']))
            self._go(observation,me,requests,(enemy['position']['x'],enemy['position']['z']),tolerance=1.5)
            return
        own=self._own_definition(observation);direction=_DIRECTIONS.index(own['direction'])
        public={team['team_id']:team for team in observation['teams']}
        teams=observation['static_map']['teams']
        target=next((team for offset in range(1,4) for team in teams
                     if team['direction']==_DIRECTIONS[(direction+offset)%4] and
                        not public[team['team_id']]['eliminated']),None)
        if target is None:
            self._movement(observation,requests,(0,0));return
        bed=target['bed']
        self._go(observation,me,requests,(bed['x']+0.5,bed['z']+0.5),tolerance=0.35)

    def act(self,observation):
        if not observation['action_required']: return []
        if self.player_id is None: self.player_id=observation['self_player_id']; self.team_id=observation['team_id']
        if observation['self_player_id']!=self.player_id or observation['team_id']!=self.team_id:
            raise ValueError('L2 script used for a different player')
        me=next(player for player in observation['teammates'] if player['player_id']==self.player_id)
        if self.life_index!=me['life_index']:
            if self.life_index is None or not self.retain_bridge_progress:self.bridge_index=0
            self.life_index=me['life_index']; self.move=None; self.pending_move=None
            self.interaction=None; self.pending_interaction=None; self.pending_buy=None
        self._feedback(observation); requests=[]
        if not self._combat(observation,me,requests):
            if all(team['bed_status']=='destroyed' for team in observation['teams']):
                self._seek_opponent(observation,me,requests)
            else:self._decide(observation,me,requests)
        return requests


class EconomyBuilder(_Script):
    """Collect iron, buy wool and connect the team's base to the center."""
    name='l2-economy-builder'; version='1.2'; retain_bridge_progress=True

    def _decide(self,observation,me,requests):
        own=self._own_definition(observation); wool=me['inventory'].get('wool',0); iron=me['inventory'].get('iron',0)
        turns=_DIRECTIONS.index(own['direction'])
        # Progress is the player's own memory, not proof that old blocks still
        # exist. A currently visible missing bridge cell rewinds that memory.
        known=_topology_for(observation)
        if self.bridge_index:
            if known is None:
                known=_cells(observation)
            for index in range(self.bridge_index):
                cell=known.get(_rotate_cell(3,35-index,turns))
                if cell is not None and cell['ground'] is None:
                    self.bridge_index=index; break
        if wool<27-self.bridge_index:
            self._cancel_interaction(observation,requests)
            needed=((27-self.bridge_index-wool+15)//16)*4
            if iron<needed:
                point=self._generator(observation); self._go(observation,me,requests,(point['x'],point['z']),tolerance=0.9)
            elif self._go(observation,me,requests,(own['shop']['x'],own['shop']['z']),tolerance=1.6):
                self._buy(observation,requests,'wool')
            return
        if self.bridge_index>=27:
            self._cancel_interaction(observation,requests)
            self._go(observation,me,requests,(0.5,0.5)); return
        previous=_rotate_cell(3,36-self.bridge_index,turns)
        target=_rotate_cell(3,35-self.bridge_index,turns)
        if known is None:
            known=_cells(observation)
        cell=known.get(target)
        if cell is not None and _walkable(cell):
            if self._go(observation,me,requests,(target[0]+0.5,target[1]+0.5)):
                self.bridge_index+=1
            return
        point=(previous[0]+0.5,previous[1]+0.5)
        if not self._go(observation,me,requests,point) or cell is None: return
        if cell['ground'] is not None or cell['wall'] is not None or cell['bed'] is not None: return
        self._turn(observation,me,requests,(target[0]+0.5,target[1]+0.5))
        self._select(observation,me,requests,'wool')
        self._interaction(observation,requests,'place_block',{'x':target[0],'z':target[1],'layer':'bridge'})


class BedDefender(_Script):
    """Guard the base and intercept visible nearby enemies."""
    name='l2-bed-defender'

    def _decide(self,observation,me,requests):
        own=self._own_definition(observation); bed=own['bed']; target=(bed['x']+0.5,bed['z']+0.5)
        nearby=[enemy for enemy in observation['visible_enemies'] if math.hypot(
            enemy['position']['x']-target[0],enemy['position']['z']-target[1])<=8]
        if nearby:
            enemy=min(nearby,key=lambda item:((item['position']['x']-me['position']['x'])**2+
                                              (item['position']['z']-me['position']['z'])**2,item['player_id']))
            self._cancel_interaction(observation,requests)
            self._go(observation,me,requests,(enemy['position']['x'],enemy['position']['z']),tolerance=1.5)
            return
        self._cancel_interaction(observation,requests)
        cell=_rotate_cell(3,42,_DIRECTIONS.index(own['direction']))
        self._go(observation,me,requests,(cell[0]+0.5,cell[1]+0.5),tolerance=0.5)


class ToolRaider(_Script):
    """Buy a pickaxe, follow visible bridges and attack an opposing bed."""
    name='l2-tool-raider'

    def _decide(self,observation,me,requests):
        own=self._own_definition(observation); inventory=me['inventory']
        armed=any(item in inventory for item in ('pickaxe_1','pickaxe_2'))
        if not armed:
            builder=next((player for player in observation['teammates'] if player['player_id']==self.builder_id),None)
            ready=(builder is None or builder['life']!='alive' or builder.get('inventory',{}).get('wool',0)>=27 or
                   observation['observed_tick']>=240)
            self._cancel_interaction(observation,requests)
            if not ready:
                self._movement(observation,requests,(0,0)); return
            if inventory.get('iron',0)<10:
                point=self._generator(observation); self._go(observation,me,requests,(point['x'],point['z']),tolerance=0.9)
            elif self._go(observation,me,requests,(own['shop']['x'],own['shop']['z']),tolerance=1.6):
                self._buy(observation,requests,'pickaxe_1')
            return
        order=list(_DIRECTIONS); direction=order.index(own['direction']); teams=observation['static_map']['teams']
        public={team['team_id']:team for team in observation['teams']}
        enemy=next((team for offset in range(1,4) for team in teams
                    if team['direction']==order[(direction+offset)%4] and public[team['team_id']]['bed_status']=='present'),None)
        if enemy is None:
            self._seek_opponent(observation,me,requests); return
        bed=enemy['bed']; target=(bed['x']+0.5,bed['z']+0.5)
        origin=Vec2(me['position']['x'],me['position']['z']); end=Vec2(*target)
        if math.hypot(origin.x-end.x,origin.z-end.z)<=2.9 and _sight(observation,origin,end,ignore=(bed['x'],bed['z'])):
            self._movement(observation,requests,(0,0)); self._turn(observation,me,requests,target)
            if me['held_item'] is not None and not observation['rules']['inventory']['items'][me['held_item']]['break_allowed']:
                self._select(observation,me,requests,'shears')
            self._interaction(observation,requests,'break_bed',{'team_id':enemy['team_id']}); return
        walls=[cell for cell in _visible_walls(observation) if cell['wall'] is not None and
               math.hypot(cell['x']+0.5-origin.x,cell['z']+0.5-origin.z)<=2.9 and
               math.hypot(cell['x']+0.5-end.x,cell['z']+0.5-end.z)<=4 and
               _sight(observation,origin,Vec2(cell['x']+0.5,cell['z']+0.5),ignore=(cell['x'],cell['z']))]
        if walls:
            cell=min(walls,key=lambda value:((value['x']+0.5-end.x)**2+(value['z']+0.5-end.z)**2,value['x'],value['z']))
            material=cell['wall']['material']; options={'wool':('shears',),'wood':('axe_2','axe_1'),
                                                       'end_stone':('pickaxe_2','pickaxe_1')}
            tool=next((item for item in options[material] if item in inventory),'wooden_sword')
            self._movement(observation,requests,(0,0)); self._turn(observation,me,requests,(cell['x']+0.5,cell['z']+0.5))
            self._select(observation,me,requests,tool)
            self._interaction(observation,requests,'break_block',{'reference':cell['wall']['reference']}); return
        self._cancel_interaction(observation,requests)
        self._go(observation,me,requests,target,tolerance=2.5)


_STOCK_CLASSES=(EconomyBuilder,BedDefender,ToolRaider)
_STOCK_BASE=_Script
_STOCK_TOPOLOGY=_StockTopology
_STOCK_NAMESPACES={cls:dict(vars(cls)) for cls in (*_STOCK_CLASSES,_STOCK_BASE,_STOCK_TOPOLOGY)}
_STOCK_GROUPS={cls:([cls,_STOCK_BASE,_STOCK_TOPOLOGY],
                   [_STOCK_NAMESPACES[owner] for owner in (cls,_STOCK_BASE,_STOCK_TOPOLOGY)])
               for cls in _STOCK_CLASSES}
_STOCK_SESSION_DEFAULTS=vars(_Script())
_STOCK_SESSION_KEYS=frozenset(_STOCK_SESSION_DEFAULTS)
_STOCK_ACT=_Script.act
_STOCK_HELPERS={name:globals()[name] for name in
                ('_rotate_cell','_cells','_walkable','_visible_route','_sight','visible_route','deepcopy',
                 '_DIRECTIONS','_NEIGHBORS','AABB','Vec2','distance_to_aabb','segment_enters_interior',
                 '_topology_for','_cell_coordinate','_cell_map','_python_route','_visible_walls',
                 '_enemy_boxes','_ACTIVE_TOPOLOGY','bisect_left','bounded_route_coordinates',
                 'prepare_visible_routes','route_on_grid','new_route_memo','prepare_cached_routes',
                 '_ROUTE_MEMO_KEY','_STOCK_TOPOLOGY','_STOCK_ACT','unchanged_policy')}


def _read_stock_observation(policy,observation,topologies):
    team=observation['team_id']
    cells=observation['visible_cells']
    topology=topologies.get(team)
    if topology is None or topology.cells is not cells:
        if _ROUTE_MEMO_KEY not in topologies:
            topologies[_ROUTE_MEMO_KEY]=new_route_memo()
        topology=_STOCK_TOPOLOGY(cells,topologies[_ROUTE_MEMO_KEY])
        topologies[team]=topology
    token=_ACTIVE_TOPOLOGY.set(topology)
    try:
        return _STOCK_ACT(policy,observation)
    finally:
        _ACTIVE_TOPOLOGY.reset(token)


_STOCK_READER=_read_stock_observation


def _stock_observation_reader(policy):
    """Lend a frame only to the unchanged, read-only built-in implementation."""
    cls=type(policy)
    builder,defender,raider=_STOCK_CLASSES
    if cls is not builder and cls is not defender and cls is not raider:
        return None
    if unchanged_policy is not _STOCK_HELPERS['unchanged_policy'] or _read_stock_observation is not _STOCK_READER:
        return None
    if len(cls.__bases__)!=1 or cls.__base__ is not _STOCK_BASE or _STOCK_BASE.__base__ is not object:
        return None
    owners,expected_group=_STOCK_GROUPS[cls]
    namespace=globals()
    session=vars(policy)
    native=unchanged_policy(owners,expected_group,namespace,_STOCK_HELPERS,session,_STOCK_SESSION_DEFAULTS)
    if native is not None:
        return _read_stock_observation if native else None
    for owner,expected in zip(owners,expected_group):
        actual=vars(owner)
        if len(actual)!=len(expected) or any(actual.get(name) is not value for name,value in expected.items()):
            return None
    if any(namespace.get(name) is not value for name,value in _STOCK_HELPERS.items()):
        return None
    # An instance override or custom session value can invoke external code.
    # Stock methods construct requests and session payloads from fresh dicts
    # and scalar observation fields, so no mutable part of the frame escapes.
    if type(session) is not dict or session.keys()!=_STOCK_SESSION_KEYS:
        return None
    plain=plain_state_json(session,None)
    if plain is None:
        plain=_plain_json_values(session)
    return _read_stock_observation if plain else None


def make_l2_script_policies(definitions,*,roles_by_team=None):
    """Create 12 independent sessions; role order is explicit and rotatable."""
    roles_by_team={} if roles_by_team is None else roles_by_team
    factories={'builder':EconomyBuilder,'defender':BedDefender,'raider':ToolRaider}
    roster=definitions.scenario.data['players']; teams=[team['team_id'] for team in definitions.map.data['teams']]
    if not isinstance(roles_by_team,dict) or roles_by_team.keys()-set(teams):
        raise ValueError('Invalid L2 role assignment')
    policies={}
    for team in teams:
        roles=roles_by_team.get(team,('builder','defender','raider'))
        if not isinstance(roles,(list,tuple)) or len(roles)!=3 or set(roles)!=set(factories):
            raise ValueError('Each team needs one builder, defender and raider')
        members=[entry['player_id'] for entry in roster if entry['team_id']==team]
        builder_id=members[roles.index('builder')]
        for pid,role in zip(members,roles): policies[pid]=factories[role](builder_id=builder_id)
    return policies
