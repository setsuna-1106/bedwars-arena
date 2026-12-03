"""Sparse 2-D ground, wall and bed geometry for immutable world views."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import math
from .geometry import AABB, Vec2, _segment_enters_interior
from .geometry_work import charge, charge_visits, counted


_terrain_cache = ContextVar('bedwars_terrain_cache', default=None)


class _TerrainCache:
    """Hold one parsed terrain from an engine-owned copy-on-write state."""

    def __init__(self):
        self.source = None
        self.map_geometry = None
        self.view = None
        self.validation = None
        self.map = None

    @contextmanager
    def scope(self):
        token = _terrain_cache.set(self)
        try:
            yield
        finally:
            _terrain_cache.reset(token)



class _TerrainObstacles:
    """Share immutable obstacle shapes across fresh, independently metered views."""

    def __init__(self):
        self.ordered = None
        self.scanner = None
        self.scanner_ready = False

    def line_of_sight(self, obstacles, start, end, ignore):
        if not self.scanner_ready:
            from ._l2_visibility_native import prepare_line_of_sight
            self.scanner = prepare_line_of_sight(obstacles)
            self.scanner_ready = True
        if self.scanner is None:
            return None
        return self.scanner(start, end, ignore)


@dataclass(frozen=True, slots=True)
class Terrain:
    ground: frozenset[tuple[int,int]]
    walls: frozenset[tuple[int,int]]
    # (team_id, x, z); bed status remains in TeamState, not in terrain.
    beds: tuple[tuple[str,int,int], ...]
    bounds: tuple[int,int,int,int]
    _indexable_ground: bool = field(init=False,repr=False,compare=False)
    _validation_cells: int = field(init=False,repr=False,compare=False)
    _placed_blocks: dict | None = field(default=None,init=False,repr=False,compare=False)
    _obstacles: tuple | None = field(default=None,init=False,repr=False,compare=False)
    _shared_obstacles: _TerrainObstacles | None = field(default=None,init=False,repr=False,compare=False)
    _ground_source: dict | None = field(default=None,init=False,repr=False,compare=False)
    _ordered_support: frozenset | None = field(default=None,init=False,repr=False,compare=False)

    def __post_init__(self):
        ground=frozenset(self.ground)
        walls=frozenset(self.walls)
        beds=tuple(tuple(bed) for bed in self.beds)
        bounds=tuple(self.bounds)
        cells = ground | walls
        for cell in counted(cells,'terrain_validation_cells'):
            if len(cell) != 2 or any(type(value) is not int for value in cell):
                raise ValueError('Terrain cells must use integer x/z coordinates')
        for bed in counted(beds,'terrain_validation_beds'):
            if len(bed) != 3 or not isinstance(bed[0],str) or any(type(value) is not int for value in bed[1:]):
                raise ValueError('Invalid bed geometry')
        if len(bounds) != 4 or any(type(value) is not int for value in bounds) or bounds[0] >= bounds[1] or bounds[2] >= bounds[3]:
            raise ValueError('Invalid terrain bounds')
        object.__setattr__(self,'ground',ground)
        object.__setattr__(self,'walls',walls)
        object.__setattr__(self,'beds',beds)
        object.__setattr__(self,'bounds',bounds)
        object.__setattr__(self,'_validation_cells',len(cells))
        # Unit-cell endpoints are exactly representable as floats within this
        # range. Keep the original scan for unusual out-of-range test geometry.
        safe=2**52-1
        object.__setattr__(self,'_indexable_ground',all(-safe<=x<=safe and -safe<=z<=safe
                                                      for x,z in counted(ground,'terrain_index_cells')))

    def _charge_validation(self):
        charge_visits('terrain_validation_cells',self._validation_cells)
        charge_visits('terrain_validation_beds',len(self.beds))
        charge_visits('terrain_index_cells',len(self.ground))

    @classmethod
    def _from_validated(cls, view):
        """A fresh obstacle view of already validated, immutable inputs."""
        if not view._indexable_ground:
            return cls(view.ground,view.walls,view.beds,view.bounds)
        view._charge_validation()
        new = object.__new__(cls)
        for name in ('ground','walls','beds','bounds','_indexable_ground','_validation_cells',
                     '_placed_blocks','_ground_source','_ordered_support','_shared_obstacles'):
            object.__setattr__(new,name,getattr(view,name))
        object.__setattr__(new,'_obstacles',None)
        return new

    @classmethod
    def from_world(cls, state: dict, map_data: dict, *, _reuse=None):
        # The arrow phase can lend a view of the same immutable terrain and beds.
        # Charge the same visits as the original fresh view, including on failure.
        if _reuse is not None and _reuse._indexable_ground:
            charge_visits('terrain_load_cells',len(state['terrain']))
            charge_visits('terrain_load_beds',len(map_data['teams']))
            _reuse._charge_validation()
            return _reuse
        source=state['terrain']
        cache=_terrain_cache.get()
        if cache is not None:
            bounds=map_data['bounds']
            map_geometry=(bounds['min_x'],bounds['max_x'],bounds['min_z'],bounds['max_z'],
                          tuple((team['team_id'],team['bed']['x'],team['bed']['z'],
                                 state['teams'][team['team_id']]['bed_state']['status'])
                                for team in map_data['teams']))
            if cache.source is source and cache.map_geometry == map_geometry:
                charge_visits('terrain_load_cells',len(source))
                charge_visits('terrain_load_beds',len(map_data['teams']))
                return cls._from_validated(cache.view)
        proof=cache.validation.terrain if cache is not None and cache.validation is not None else None
        proven=(cls is Terrain and proof is not None and proof.source is source and map_data is cache.map
                and all(abs(edge)<=2**52-1 for edge in map_geometry[:4]))
        if proven:
            charge_visits('terrain_load_cells',len(source))
            ground=frozenset(proof.ground)
            walls=frozenset((x,z) for x,_,z,_ in proof.walls)
            placements={(x,y,z):source[f'{x},{y},{z}'] for x,y,z in proof.placed}
        else:
            ground,walls=set(),set()
            placements={} if cache is not None else None
            for key in counted(source,'terrain_load_cells'):
                x,y,z=(int(part) for part in key.split(','))
                if y == -1:
                    ground.add((x,z))
                elif y == 0:
                    walls.add((x,z))
                if placements is not None and source[key]['kind']!='original':
                    placements[x,y,z]=source[key]
        beds=[]
        for team in counted(map_data['teams'],'terrain_load_beds'):
            if state['teams'][team['team_id']]['bed_state']['status']=='present':
                beds.append((team['team_id'],team['bed']['x'],team['bed']['z']))
        b=map_data['bounds']
        if proven:
            view=object.__new__(cls)
            object.__setattr__(view,'ground',ground)
            object.__setattr__(view,'walls',walls)
            object.__setattr__(view,'beds',tuple(sorted(beds)))
            object.__setattr__(view,'bounds',map_geometry[:4])
            object.__setattr__(view,'_validation_cells',len(ground)+len(walls-ground))
            object.__setattr__(view,'_indexable_ground',True)
            object.__setattr__(view,'_obstacles',None)
            object.__setattr__(view,'_shared_obstacles',None)
            object.__setattr__(view,'_ground_source',source)
            object.__setattr__(view,'_ordered_support',None)
            view._charge_validation()
        else:
            view=cls(frozenset(ground),frozenset(walls),tuple(sorted(beds)),
                     (b['min_x'],b['max_x'],b['min_z'],b['max_z']))
        if cache is not None and view._indexable_ground:
            object.__setattr__(view,'_placed_blocks',placements)
            if cls is Terrain and map_data is cache.map:
                object.__setattr__(view,'_shared_obstacles',_TerrainObstacles())
            cache.source,cache.map_geometry,cache.view=source,map_geometry,view
        return view

    def contains(self, point: Vec2) -> bool:
        charge('terrain_contains')
        x0,x1,z0,z1=self.bounds
        return x0 <= point.x < x1 and z0 <= point.z < z1

    def ground_at(self, x: int, z: int) -> bool:
        charge('terrain_ground_queries')
        return (x,z) in self.ground

    def supported(self, box: AABB) -> bool:
        # The box needs a positive area of overlap, not full coverage.
        if type(box) is AABB and self._indexable_ground:
            left,right=math.floor(box.min_x),math.ceil(box.max_x)
            bottom,top=math.floor(box.min_z),math.ceil(box.max_z)
            # Very large boxes are cheaper to compare with the existing cells.
            if (right-left)*(top-bottom)<=len(self.ground):
                cells=((x,z) for x in range(left,right) for z in range(bottom,top))
                return any(cell in self.ground for cell in counted(cells,'support_cells'))
        ground=self.ground
        if self._ground_source is not None:
            # The wide-box fallback stops at the first supporting cell. Use
            # the same set insertion order as the original terrain loader.
            ground=self._ordered_support
            if ground is None:
                loaded=set()
                for key in self._ground_source:
                    x,y,z=(int(part) for part in key.split(','))
                    if y == -1:
                        loaded.add((x,z))
                ground=frozenset(loaded)
                object.__setattr__(self,'_ordered_support',ground)
        return any(box.overlaps(AABB(x,x+1,z,z+1)) for x,z in counted(ground,'support_cells'))

    def obstacles(self):
        """Stable order by grid coordinate, then kind/ID."""
        if self._obstacles is None:
            shared = self._shared_obstacles
            ordered = None if shared is None else shared.ordered
            if ordered is None:
                values=[((x,z,'wall',''),AABB(x,x+1,z,z+1)) for x,z in counted(self.walls,'obstacle_build')]
                values.extend(((x,z,'bed',team),AABB(x,x+1,z,z+1))
                              for team,x,z in counted(self.beds,'obstacle_build'))
                charge('obstacle_sort',len(values))
                ordered=tuple(sorted(values,key=lambda item:item[0]))
                if shared is not None:
                    shared.ordered = ordered
            else:
                charge_visits('obstacle_build',len(ordered))
                charge('obstacle_sort',len(ordered))
            object.__setattr__(self,'_obstacles',ordered)
        return self._obstacles

    def iter_obstacles(self):
        return counted(self.obstacles(),'obstacle_candidates')

    def free(self, box: AABB) -> bool:
        return all(not box.overlaps(obstacle) for _,obstacle in self.iter_obstacles())

    def line_of_sight(self, start: Vec2, end: Vec2, *, ignore: tuple | None = None, _cache=None) -> bool:
        if _cache is not None:
            ray=(start,end,ignore)
            cached=_cache.get(ray)
            if cached is not None:
                clear,visited=cached
                charge_visits('obstacle_candidates',visited)
                return clear
        shared = self._shared_obstacles
        if shared is not None and type(self) is Terrain and type(start) is Vec2 and type(end) is Vec2:
            native = shared.line_of_sight(self.obstacles(), start, end, ignore)
            if native is not None:
                clear,visited = native
                charge_visits('obstacle_candidates',visited)
                if _cache is not None:
                    _cache[ray]=(clear,visited)
                return clear
        delta=None
        clear=True
        visited=0
        for visited,(key,box) in enumerate(self.iter_obstacles(),1):
            if key == ignore:
                continue
            if delta is None:
                delta=end-start
            if _segment_enters_interior(start,delta,box):
                clear=False
                break
        if _cache is not None:
            _cache[ray]=(clear,visited)
        return clear

    def safe_drop(self, center: Vec2, width: float, depth: float) -> bool:
        box=AABB.centered(center,width,depth)
        return self.contains(center) and self.supported(box) and self.free(box)
