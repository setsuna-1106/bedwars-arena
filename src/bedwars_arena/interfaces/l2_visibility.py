"""Deterministic team visibility for complete L2 boundaries."""
from bisect import bisect_left
import math
from itertools import compress

from bedwars_arena.core._l2_visibility_native import (VisibleCellOffsets, _charge_scan, _pack_obstacles,
                                                    configured_offset_scanner, configured_scanner,
                                                    scan_visible_points, scan_visible_rectangles)
from bedwars_arena.core.geometry import Vec2
from bedwars_arena.core.geometry_work import (charge, charge_visits, counted, geometry_delta,
                                             geometry_budget_allows, geometry_snapshot, replay_geometry)
from bedwars_arena.core.terrain import Terrain


class L2Visibility:
    """Compute visibility from living teammates, without publishing internal IDs."""
    def __init__(self,state,definitions,*,_reuse_objects=False,_map=None,_radius=None,
                 _cell_layout=None,_cell_scans=None):
        self.state = state
        self.definitions = definitions
        self.map = definitions.map.data if _map is None else _map
        self.radius = definitions.profile.data['visibility']['radius_blocks'] if _radius is None else _radius
        self.terrain = Terrain.from_world(state,self.map)
        self._native_scan = configured_scanner()
        self._offset_scan=None
        if _cell_layout is not None and self._native_scan is not None:
            left,right,bottom,top=self.terrain.bounds
            depth=top-bottom
            if (_cell_layout==(left,bottom,depth) and 0<(right-left)*depth<=14_400 and
                    all(-2**31<=value<2**31 for value in self.terrain.bounds)):
                self._offset_scan=(_cell_layout,configured_offset_scanner())
        self._cell_scans=_cell_scans
        self._native_obstacles=None
        self._entity_points=None
        self._beds_by_cell = {}
        for visits,(team_id,x,z) in enumerate(self.terrain.beds,1):
            self._beds_by_cell.setdefault((x,z),(visits,team_id))
        self.observers = {}
        for team in self.map['teams']:
            team_id = team['team_id']
            self.observers[team_id] = [Vec2(player['life']['spatial']['x'],player['life']['spatial']['z'])
                                       for player in state['players'].values()
                                       if player['team_id'] == team_id and player['life']['kind'] == 'alive']
        self._visible_cells = {}
        self._visible_blocks = {}
        self._visible_objects = {} if _reuse_objects else None
        self._dynamic_ids = {} if _reuse_objects else None
        self._object_rays = {}

    def _packed_obstacles(self):
        if self._native_obstacles is None:self._native_obstacles=_pack_obstacles(self.terrain)
        return self._native_obstacles

    def visible(self,team_id,point,*,ignore=None,_reuse_sight=False):
        if team_id not in self.observers: raise ValueError('Unknown team')
        target = Vec2(point[0],point[1])
        radius_squared = self.radius ** 2
        cache = self._object_rays if _reuse_sight else None
        charge('visibility_queries')
        return any((observer.x-target.x)**2 + (observer.z-target.z)**2 <= radius_squared and
                   self.terrain.line_of_sight(observer,target,ignore=ignore,_cache=cache)
                   for observer in counted(self.observers[team_id],'visibility_observers'))

    def _enemy_mask(self,team_id,points,roster_size):
        if self._native_scan is None:
            return None
        result=scan_visible_points(points,self.observers[team_id],self.terrain,self.radius,
                                   _packed=self._packed_obstacles,
                                   _candidate_kind='observation_player_candidates',_candidate_count=roster_size)
        return None if result is None else result[0]

    def cell_ignore(self,x,z):
        if (x,z) in self.terrain.walls: return (x,z,'wall','')
        bed = self._beds_by_cell.get((x,z))
        if bed is None:
            charge_visits('visibility_bed_checks',len(self.terrain.beds))
            return None
        visits,team_id=bed
        charge_visits('visibility_bed_checks',visits)
        return (x,z,'bed',team_id)

    def cells(self,team_id):
        result=self._cells(team_id)
        return result.coordinates() if isinstance(result,VisibleCellOffsets) else result

    def _cells(self,team_id):
        if team_id in self._visible_cells: return self._visible_cells[team_id]
        if team_id not in self.observers: raise ValueError('Unknown team')
        observers=self.observers[team_id]
        scans=self._cell_scans if self._native_scan is not None else None
        signature=(self.terrain.walls,self.terrain.beds,self.terrain.bounds,observers,self.radius,self._offset_scan)
        previous=None if scans is None else scans.get(team_id)
        exact=previous is not None and previous[0]==signature
        if exact:
            _,generation,result,work,upper=previous
            for count in generation:
                charge('visibility_cell_generation',count)
            if geometry_budget_allows(upper):
                _charge_scan(self.terrain,work)
                self._visible_cells[team_id]=result
                return result
        bounds = self.map['bounds']; rectangles = set()
        generation=[]
        for observer in observers:
            left = max(bounds['min_x'],math.ceil(observer.x-self.radius-0.5))
            right = min(bounds['max_x']-1,math.floor(observer.x+self.radius-0.5))
            bottom = max(bounds['min_z'],math.ceil(observer.z-self.radius-0.5))
            top = min(bounds['max_z']-1,math.floor(observer.z+self.radius-0.5))
            count=max(0,right-left+1)*max(0,top-bottom+1)
            generation.append(count)
            if not exact:
                charge('visibility_cell_generation',count)
            rectangles.add((left,right,bottom,top))
        native = None
        if self._native_scan is not None:
            native = scan_visible_rectangles(self._native_scan,rectangles,observers,self.terrain,self.radius,
                                             _packed=self._packed_obstacles,_offsets=self._offset_scan)
        if native is not None:
            result,work=native
            if scans is not None and work.queries:
                upper=(work.queries+work.observer_checks+work.bed_checks+work.obstacle_checks
                       +2*(len(self.terrain.walls)+len(self.terrain.beds)))
                scans[team_id]=(signature,generation,result,work,upper)
        else:
            candidates=sorted({(x,z) for left,right,bottom,top in rectangles
                               for x in range(left,right+1) for z in range(bottom,top+1)})
            result = tuple((x,z) for x,z in candidates
                           if self.visible(team_id,(x+0.5,z+0.5),ignore=self.cell_ignore(x,z)))
        self._visible_cells[team_id] = result
        return result

    def objects(self,team_id):
        cached=None if self._visible_objects is None else self._visible_objects.get(team_id)
        if cached is not None and replay_geometry(cached[1]):return cached[0]
        start=None if self._visible_objects is None else geometry_snapshot()
        if self._visible_objects is not None and self._native_scan is not None and team_id in self.observers:
            if self._entity_points is None:
                self._entity_points=[(self._entity_point(entity),entity) for entity in self.state['entities'].values()]
            scan=scan_visible_points([point for point,_ in self._entity_points],self.observers[team_id],
                                     self.terrain,self.radius,_packed=self._packed_obstacles)
            if scan is not None:
                visible=list(compress(self._entity_points,scan[0]))
                self._visible_objects[team_id]=(visible,geometry_delta(start,omit=('obstacle_build','obstacle_sort')))
                return visible
        visible = []
        for entity in counted(self.state['entities'].values(),'visibility_entity_candidates'):
            point=self._entity_point(entity)
            if self.visible(team_id,point,_reuse_sight=True): visible.append((point,entity))
        if self._visible_objects is not None:
            self._visible_objects[team_id]=(visible,geometry_delta(start,omit=('obstacle_build','obstacle_sort')))
        return visible

    @staticmethod
    def _entity_point(entity):
        if entity['kind']=='tnt':
            return entity['cell']['x']+0.5,entity['cell']['z']+0.5
        return entity['spatial']['x'],entity['spatial']['z']

    def dynamic_instances(self,team_id):
        """Sort by visible attributes first; IDs only break ties among identical values."""
        cells = self._cells(team_id) if self._offset_scan is not None else self.cells(team_id)
        blocks = self._visible_blocks.get(team_id)
        if blocks is None:
            blocks = []
            placements=self.terrain._placed_blocks
            if placements is None:
                coordinates=cells.coordinates() if isinstance(cells,VisibleCellOffsets) else cells
                for x,z in counted(coordinates,'visibility_cells'):
                    for layer,y in (('bridge',-1),('wall',0)):
                        block=self.state['terrain'].get(f'{x},{y},{z}')
                        if block is not None and block['kind']!='original':
                            blocks.append(((0,x,z,layer,block['kind'],block['instance_id']),block['instance_id']))
            else:
                charge_visits('visibility_cells',len(cells))
                if placements:
                    packed=isinstance(cells,VisibleCellOffsets)
                    if packed and len(placements)*8<len(cells):
                        left,bottom,depth=cells.layout
                        indices=cells.indices
                        def visible(x,z):
                            offset=(x-left)*depth+z-bottom
                            if not 0<=z-bottom<depth:
                                return False
                            index=bisect_left(indices,offset)
                            return index<len(indices) and indices[index]==offset
                    else:
                        coordinates=set(cells.coordinates() if packed else cells)
                        def visible(x,z):
                            return (x,z) in coordinates
                    for (x,y,z),block in placements.items():
                        if visible(x,z):
                            layer='bridge' if y==-1 else 'wall'
                            blocks.append(((0,x,z,layer,block['kind'],block['instance_id']),block['instance_id']))
            self._visible_blocks[team_id] = blocks
        else:
            charge_visits('visibility_cells',len(cells))
        objects = self.objects(team_id)
        ids=None if self._dynamic_ids is None else self._dynamic_ids.get(team_id)
        if ids is not None:
            return list(ids)
        values = blocks.copy()
        for point,entity in objects:
            spatial = entity.get('spatial',{})
            public_details = (entity['kind'],point[0],point[1],entity.get('item_key',''),entity.get('quantity',0),
                              spatial.get('velocity_x',0),spatial.get('velocity_z',0))
            values.append(((1,*public_details,entity['entity_id']),entity['entity_id']))
        ids=[instance_id for _,instance_id in sorted(values)]
        if self._dynamic_ids is not None:
            self._dynamic_ids[team_id]=tuple(ids)
        return ids
