"""Measure deterministic terrain queries on a synthetic dense geometry fixture."""
from hashlib import sha256
import json
import random
import time

from bedwars_arena.core.geometry import AABB,Vec2
from bedwars_arena.core.terrain import Terrain
from bedwars_arena.core.world_state import runtime_info

rng=random.Random(1031)
ground=frozenset((x,z) for x in range(-24,24) for z in range(-24,24))
walls=frozenset((x,z) for x in range(-18,19,3) for z in range(-18,19,3))
terrain=Terrain(ground,walls,(('red',0,20),('blue',20,0),('green',0,-20),('yellow',-20,0)),
                (-60,60,-60,60))
boxes=[AABB.centered(Vec2(rng.uniform(-30,30),rng.uniform(-30,30)),0.6,0.6) for _ in range(500)]
segments=[(Vec2(rng.uniform(-24,24),rng.uniform(-24,24)),
           Vec2(rng.uniform(-24,24),rng.uniform(-24,24))) for _ in range(500)]
result={'runtime':runtime_info(),'ground_cells':len(ground),'walls':len(walls),'samples':[]}
for _ in range(3):
    start=time.perf_counter();supported=[terrain.supported(box) for box in boxes];support_time=time.perf_counter()-start
    start=time.perf_counter();sight=[terrain.line_of_sight(a,b) for a,b in segments];sight_time=time.perf_counter()-start
    digest=sha256(json.dumps([supported,sight],separators=(',',':')).encode()).hexdigest()
    result['samples'].append({'supported_seconds':support_time,'sight_seconds':sight_time,'output_sha256':digest})
print(json.dumps(result,indent=2))
