"""Deterministic team visibility for complete L2 boundaries."""
import math

from bedwars_arena.core.geometry import Vec2
from bedwars_arena.core.geometry_work import charge, counted
from bedwars_arena.core.terrain import Terrain


class L2Visibility:
    """Compute visibility from living teammates, without publishing internal IDs."""
    def __init__(self,state,definitions):
        self.state = state
        self.definitions = definitions
        self.map = definitions.map.data
        self.radius = definitions.profile.data['visibility']['radius_blocks']
        self.terrain = Terrain.from_world(state,self.map)
        self.observers = {}
        for team in self.map['teams']:
            team_id = team['team_id']
            self.observers[team_id] = [Vec2(player['life']['spatial']['x'],player['life']['spatial']['z'])
                                       for player in state['players'].values()
                                       if player['team_id'] == team_id and player['life']['kind'] == 'alive']
        self._visible_cells = {}

    def visible(self,team_id,point,*,ignore=None):
        if team_id not in self.observers: raise ValueError('Unknown team')
        target = Vec2(point[0],point[1])
        radius_squared = self.radius ** 2
        charge('visibility_queries')
        return any((observer.x-target.x)**2 + (observer.z-target.z)**2 <= radius_squared and
                   self.terrain.line_of_sight(observer,target,ignore=ignore)
                   for observer in counted(self.observers[team_id],'visibility_observers'))

    def cell_ignore(self,x,z):
        if (x,z) in self.terrain.walls: return (x,z,'wall','')
        for team_id,bx,bz in counted(self.terrain.beds,'visibility_bed_checks'):
            if (bx,bz) == (x,z): return (x,z,'bed',team_id)
        return None

    def cells(self,team_id):
        if team_id in self._visible_cells: return self._visible_cells[team_id]
        if team_id not in self.observers: raise ValueError('Unknown team')
        bounds = self.map['bounds']; candidates = set()
        for observer in self.observers[team_id]:
            left = max(bounds['min_x'],math.ceil(observer.x-self.radius-0.5))
            right = min(bounds['max_x']-1,math.floor(observer.x+self.radius-0.5))
            bottom = max(bounds['min_z'],math.ceil(observer.z-self.radius-0.5))
            top = min(bounds['max_z']-1,math.floor(observer.z+self.radius-0.5))
            charge('visibility_cell_generation',max(0,right-left+1)*max(0,top-bottom+1))
            candidates.update((x,z) for x in range(left,right+1) for z in range(bottom,top+1))
        result = tuple((x,z) for x,z in sorted(candidates)
                       if self.visible(team_id,(x+0.5,z+0.5),ignore=self.cell_ignore(x,z)))
        self._visible_cells[team_id] = result
        return result

    def objects(self,team_id):
        visible = []
        for entity in counted(self.state['entities'].values(),'visibility_entity_candidates'):
            if entity['kind'] == 'tnt':
                point = (entity['cell']['x']+0.5,entity['cell']['z']+0.5)
            else:
                point = (entity['spatial']['x'],entity['spatial']['z'])
            if self.visible(team_id,point): visible.append((point,entity))
        return visible

    def dynamic_instances(self,team_id):
        """Sort by visible attributes first; IDs only break ties among identical values."""
        values = []
        for x,z in counted(self.cells(team_id),'visibility_cells'):
            for layer,y in (('bridge',-1),('wall',0)):
                block = self.state['terrain'].get(f'{x},{y},{z}')
                if block is not None and block['kind'] != 'original':
                    values.append(((0,x,z,layer,block['kind'],block['instance_id']),block['instance_id']))
        for point,entity in self.objects(team_id):
            spatial = entity.get('spatial',{})
            public_details = (entity['kind'],point[0],point[1],entity.get('item_key',''),entity.get('quantity',0),
                              spatial.get('velocity_x',0),spatial.get('velocity_z',0))
            values.append(((1,*public_details,entity['entity_id']),entity['entity_id']))
        return [instance_id for _,instance_id in sorted(values)]
