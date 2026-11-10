"""Sparse 2-D ground, wall and bed geometry for immutable world views."""
from dataclasses import dataclass, field
import math
from .geometry import AABB, Vec2, segment_enters_interior
from .geometry_work import charge, counted


@dataclass(frozen=True, slots=True)
class Terrain:
    ground: frozenset[tuple[int,int]]
    walls: frozenset[tuple[int,int]]
    # (team_id, x, z); bed status remains in TeamState, not in terrain.
    beds: tuple[tuple[str,int,int], ...]
    bounds: tuple[int,int,int,int]
    _indexable_ground: bool = field(init=False,repr=False,compare=False)
    _obstacles: tuple | None = field(default=None,init=False,repr=False,compare=False)

    def __post_init__(self):
        ground=frozenset(self.ground)
        walls=frozenset(self.walls)
        beds=tuple(tuple(bed) for bed in self.beds)
        bounds=tuple(self.bounds)
        for cell in counted(ground | walls,'terrain_validation_cells'):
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
        # Unit-cell endpoints are exactly representable as floats within this
        # range. Keep the original scan for unusual out-of-range test geometry.
        safe=2**52-1
        object.__setattr__(self,'_indexable_ground',all(-safe<=x<=safe and -safe<=z<=safe
                                                      for x,z in counted(ground,'terrain_index_cells')))

    @classmethod
    def from_world(cls, state: dict, map_data: dict):
        ground,walls=set(),set()
        for key in counted(state['terrain'],'terrain_load_cells'):
            x,y,z=(int(part) for part in key.split(','))
            if y == -1:
                ground.add((x,z))
            elif y == 0:
                walls.add((x,z))
        beds=[]
        for team in counted(map_data['teams'],'terrain_load_beds'):
            if state['teams'][team['team_id']]['bed_state']['status']=='present':
                beds.append((team['team_id'],team['bed']['x'],team['bed']['z']))
        b=map_data['bounds']
        return cls(frozenset(ground),frozenset(walls),tuple(sorted(beds)),
                   (b['min_x'],b['max_x'],b['min_z'],b['max_z']))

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
        return any(box.overlaps(AABB(x,x+1,z,z+1)) for x,z in counted(self.ground,'support_cells'))

    def obstacles(self):
        """Stable order by grid coordinate, then kind/ID."""
        if self._obstacles is None:
            values=[((x,z,'wall',''),AABB(x,x+1,z,z+1)) for x,z in counted(self.walls,'obstacle_build')]
            values.extend(((x,z,'bed',team),AABB(x,x+1,z,z+1))
                          for team,x,z in counted(self.beds,'obstacle_build'))
            charge('obstacle_sort',len(values))
            object.__setattr__(self,'_obstacles',tuple(sorted(values,key=lambda item:item[0])))
        return self._obstacles

    def iter_obstacles(self):
        return counted(self.obstacles(),'obstacle_candidates')

    def free(self, box: AABB) -> bool:
        return all(not box.overlaps(obstacle) for _,obstacle in self.iter_obstacles())

    def line_of_sight(self, start: Vec2, end: Vec2, *, ignore: tuple | None = None) -> bool:
        return all(key == ignore or not segment_enters_interior(start,end,box)
                   for key,box in self.iter_obstacles())

    def safe_drop(self, center: Vec2, width: float, depth: float) -> bool:
        box=AABB.centered(center,width,depth)
        return self.contains(center) and self.supported(box) and self.free(box)
