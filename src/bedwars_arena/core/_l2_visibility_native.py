"""Optional Rust kernels for visibility, ground support and projectile geometry."""

from array import array
import ctypes
from functools import lru_cache
from hashlib import sha256
from itertools import chain, compress
import math
import os
from pathlib import Path

from .geometry_work import charge, charge_visits, geometry_budget_allows
from .physics import _first_support_loss


_SOURCE = Path(__file__).with_name('l2_visibility_native.rs')
_SOURCES = (_SOURCE, _SOURCE.with_name('l2_data_native.rs'))
_LIBRARY_ENV = 'BEDWARS_L2_VISIBILITY_LIBRARY'


class _Work(ctypes.Structure):
    _fields_ = [(name, ctypes.c_size_t) for name in
                ('bed_checks', 'observer_checks', 'rays', 'obstacle_checks', 'queries')]


class _PathSupport(ctypes.Structure):
    _fields_ = [('loss', ctypes.c_double), ('intervals', ctypes.c_size_t), ('candidates', ctypes.c_size_t)]


def _source_digest(sources):
    digest = sha256()
    for content in sources:
        digest.update(len(content).to_bytes(8, 'big'))
        digest.update(content)
    return digest.hexdigest()


@lru_cache(maxsize=1)
def _load_library(path):
    library = ctypes.CDLL(str(Path(path).expanduser().resolve(strict=True)))
    source = library.bedwars_l2_visibility_source
    source.argtypes = []
    source.restype = ctypes.c_char_p
    if source() != _source_digest(file.read_bytes() for file in _SOURCES).encode('ascii'):
        raise ValueError('Rust L2 library was built from different source')
    scan = library.bedwars_l2_visible_cells
    ints = ctypes.POINTER(ctypes.c_int32)
    size = ctypes.c_size_t
    doubles = ctypes.POINTER(ctypes.c_double)
    scan.argtypes = [ints, size, doubles, size, ints, size, size,
                     ctypes.c_double, ctypes.POINTER(ctypes.c_uint8), ctypes.POINTER(_Work)]
    scan.restype = ctypes.c_int32
    scan_rects=library.bedwars_l2_visible_rectangles
    scan_rects.argtypes=[ints,size,doubles,size,ints,size,size,ctypes.c_double,ints,size,ctypes.POINTER(_Work)]
    scan_rects.restype=ctypes.c_int32
    scan_points=library.bedwars_l2_visible_points
    scan_points.argtypes=[doubles,size,doubles,size,ints,size,ctypes.c_double,
                         ctypes.POINTER(ctypes.c_uint8),ctypes.POINTER(_Work)]
    scan_points.restype=ctypes.c_int32
    path_support = library.bedwars_l2_path_support
    path_support.argtypes = [ints, size, *([ctypes.c_double] * 6), ctypes.POINTER(_PathSupport)]
    path_support.restype = ctypes.c_int32
    projectile_sweep = library.bedwars_l2_projectile_sweep
    projectile_sweep.argtypes = [ints, size, *([ctypes.c_double] * 4)]
    projectile_sweep.restype = ctypes.c_double
    pickup_pairs = library.bedwars_l2_pickup_pairs
    pickup_pairs.argtypes = [doubles, size, doubles, size, ctypes.POINTER(ctypes.c_uint8)]
    pickup_pairs.restype = None
    return library


def _configured_library():
    path = os.environ.get(_LIBRARY_ENV)
    return _load_library(path) if path else None


def configured_scanner():
    library = _configured_library()
    return library.bedwars_l2_visible_rectangles if library is not None else None


def _int_buffer(rows):
    if array('i').itemsize != ctypes.sizeof(ctypes.c_int32):
        return None
    try:
        values = array('i', chain.from_iterable(rows))
    except OverflowError:
        return None
    return (ctypes.c_int32 * len(values)).from_buffer(values)


def _pack_obstacles(terrain):
    obstacles=[(x,z,0) for x,z in terrain.walls]
    obstacles.extend((x,z,index) for index,(_,x,z) in enumerate(terrain.beds,1))
    obstacles.sort(key=lambda block:(block[0],block[1],block[2]==0,block[2]))
    return _int_buffer(obstacles)


def _scan_inputs(upper,observers,terrain,radius,*,_packed=None,_entities=False):
    bed_count = len(terrain.beds)
    obstacle_count = len(terrain.walls) + bed_count
    checks=1 if _entities else bed_count
    upper_work=upper*(checks+1+len(observers)*(1+obstacle_count))+2*obstacle_count
    # A declined batch leaves the meter and the terrain's lazy obstacle view
    # untouched, so Python can report a budget fault at the original visit.
    if (upper_work > 2_000_000 or not geometry_budget_allows(upper_work) or
            not 0 < radius <= 120 or any(abs(point.x)>120 or abs(point.z)>120 for point in observers)):
        return None
    obstacle_buffer=_pack_obstacles(terrain) if _packed is None else _packed()
    if obstacle_buffer is None:
        return None
    observer_buffer = (ctypes.c_double * (2 * len(observers)))(
        *(value for point in observers for value in (point.x,point.z)))
    return observer_buffer,len(observers),obstacle_buffer,obstacle_count,bed_count,radius**2


def _charge_scan(terrain,work):
    if work.rays:
        terrain.obstacles()
    charge('visibility_queries',work.queries)
    for kind,count in (('visibility_bed_checks',work.bed_checks),
                       ('visibility_observers',work.observer_checks),
                       ('obstacle_candidates',work.obstacle_checks)):
        if count:
            charge(kind,count)


def scan_visible_cells(scan,cells,observers,terrain,radius):
    """Return ordered cells, or defer to Python for an exact boundary check."""
    if not cells:return (),_Work()
    inputs=_scan_inputs(len(cells),observers,terrain,radius)
    if inputs is None:return None
    cell_buffer=_int_buffer(cells)
    if cell_buffer is None:return None
    visible=(ctypes.c_uint8*len(cells))(); work=_Work()
    if scan(cell_buffer,len(cells),*inputs,visible,ctypes.byref(work))!=1:return None
    _charge_scan(terrain,work)
    return tuple(compress(cells,visible)), work


def scan_visible_rectangles(scan,rectangles,observers,terrain,radius,*,_packed=None):
    """Scan the union of clipped rectangles without constructing Python candidate cells."""
    rectangles=[rect for rect in rectangles if rect[0]<=rect[1] and rect[2]<=rect[3]]
    if not rectangles:return (),_Work()
    width=max(rect[1] for rect in rectangles)-min(rect[0] for rect in rectangles)+1
    depth=max(rect[3] for rect in rectangles)-min(rect[2] for rect in rectangles)+1
    if width*depth>14400 or len(rectangles)>3 or len(observers)>3:return None
    capacity=min(width*depth,sum((r-l+1)*(t-b+1) for l,r,b,t in rectangles))
    inputs=_scan_inputs(capacity,observers,terrain,radius,_packed=_packed)
    if inputs is None:return None
    packed=_int_buffer(rectangles)
    if packed is None:return None
    result=(ctypes.c_int32*(2*capacity))(); work=_Work()
    count=scan(packed,len(rectangles),*inputs,result,capacity,ctypes.byref(work))
    if count<0:return None
    _charge_scan(terrain,work)
    coords=iter(memoryview(result).cast('B').cast('i')[:2*count])
    return tuple(zip(coords,coords)),work


def scan_visible_points(points,observers,terrain,radius,*,_packed=None):
    """Return a native visibility mask, with a no-work Python fallback."""
    library=_configured_library()
    if library is None or not points or len(observers)>3:return None
    inputs=_scan_inputs(len(points),observers,terrain,radius,_packed=_packed,_entities=True)
    if inputs is None:return None
    observers_buffer,observations,obstacles,length,_,squared=inputs
    count=len(points)
    targets=(ctypes.c_double*(2*count))(*chain.from_iterable(points))
    mask=(ctypes.c_uint8*count)();work=_Work()
    if not library.bedwars_l2_visible_points(targets,count,observers_buffer,observations,
                                               obstacles,length,squared,mask,ctypes.byref(work)):
        return None
    charge_visits('visibility_entity_candidates',count)
    _charge_scan(terrain,work)
    return mask,work


def _support_candidates(terrain,start,delta,half_x,half_z):
    """Conservatively bound the cells whose open intervals can meet the sweep."""
    end_x,end_z=start.x+delta.x,start.z+delta.z
    if (not terrain._indexable_ground or
            not all(abs(value)<=2**40 for value in (start.x,start.z,end_x,end_z,half_x,half_z)) or
            min(half_x,half_z)<0):
        return None
    # Keep an extra cell at either end of each axis. This includes intervals
    # touching t=0 or t=1 and permits rounding when computing the sweep bounds.
    left=math.floor(min(start.x,end_x)-half_x)-1
    right=math.ceil(max(start.x,end_x)+half_x)+1
    bottom=math.floor(min(start.z,end_z)-half_z)-1
    top=math.ceil(max(start.z,end_z)+half_z)+1
    if (right-left)*(top-bottom)>=len(terrain.ground):return None
    return [(x,z) for x in range(left,right) for z in range(bottom,top) if (x,z) in terrain.ground]


def prepare_path_support(terrain):
    """Reuse the packed ground for all movement sweeps in this phase."""
    library = _configured_library()
    count = len(terrain.ground)
    if library is None or count > 14_400:
        return _first_support_loss
    scan = library.bedwars_l2_path_support
    packed = None
    pack_attempted = False

    def first_loss(start, delta, view, half_x, half_z):
        nonlocal packed, pack_attempted
        # There is at most one interval per cell in each accounting pass.
        if view is terrain and geometry_budget_allows(4 * count):
            candidates=_support_candidates(terrain,start,delta,half_x,half_z)
            if candidates is None:
                if not pack_attempted:
                    packed=_int_buffer(terrain.ground)
                    pack_attempted=True
                cells,cell_count=packed,count
            else:
                cells,cell_count=_int_buffer(candidates),len(candidates)
            result = _PathSupport()
            if cells is not None and scan(cells,cell_count,start.x,start.z,delta.x,delta.z,
                                           half_x, half_z, ctypes.byref(result)) == 1:
                charge_visits('support_path_cells', count)
                charge('support_interval_scan', result.intervals)
                if result.loss != 0.0:
                    charge('support_interval_sort', result.intervals)
                    charge_visits('support_interval_candidates', result.candidates)
                return None if result.loss > 1.0 else result.loss
        return _first_support_loss(start, delta, view, half_x, half_z)

    return first_loss


def prepare_projectile_sweep(obstacles):
    library = _configured_library()
    count = len(obstacles)
    if library is None or count > 14_404:
        return None
    packed = _int_buffer(key[:2] for key, _ in obstacles)
    if packed is None:
        return None
    sweep = library.bedwars_l2_projectile_sweep

    def first_hit(start, delta):
        return sweep(packed, count, start.x, start.z, delta.x, delta.z)

    return first_hit


def scan_pickup_pairs(boxes, items):
    """Return a native player-major overlap mask or defer to Python."""
    if not boxes or not items or len(boxes)*len(items)>65536:
        return None
    library = _configured_library()
    if library is None:
        return None
    packed_boxes = (ctypes.c_double*(4*len(boxes)))(*chain.from_iterable(boxes))
    packed_items = (ctypes.c_double*(2*len(items)))(*chain.from_iterable(items))
    result = (ctypes.c_uint8*(len(boxes)*len(items)))()
    library.bedwars_l2_pickup_pairs(packed_boxes,len(boxes),packed_items,len(items),result)
    return bytes(result)


def main():
    import argparse
    import subprocess
    import sys
    from tempfile import TemporaryDirectory

    parser = argparse.ArgumentParser(description='Build the optional Rust L2 library')
    parser.add_argument('--output', type=Path, required=True, help='Directory for the shared library')
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    names = {'darwin':'libbedwars_l2_visibility.dylib','win32':'bedwars_l2_visibility.dll'}
    name = names.get(sys.platform,'libbedwars_l2_visibility.so')
    sources = {file.name: file.read_bytes() for file in _SOURCES}
    env = {**os.environ, 'BEDWARS_L2_VISIBILITY_SOURCE_SHA256':_source_digest(sources.values())}
    with TemporaryDirectory(prefix='.visibility-',dir=output) as directory:
        temporary = Path(directory)
        for filename, content in sources.items():
            (temporary / filename).write_bytes(content)
        subprocess.run(['rustc','--edition=2021','--crate-type=cdylib','-C','opt-level=3','-C','panic=abort',
                        str(temporary / _SOURCE.name),'-o',str(temporary / name)],
                       cwd=temporary,env=env,check=True)
        os.replace(temporary / name,output / name)
    print(output / name)


if __name__ == '__main__':
    main()
