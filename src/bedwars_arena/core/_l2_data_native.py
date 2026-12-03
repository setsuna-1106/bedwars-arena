"""Native operations on exact Python JSON containers with the GIL held."""

from copy import deepcopy
import ctypes
from enum import IntEnum
from functools import lru_cache
import os
import sys
import sysconfig

from ._l2_visibility_native import _LIBRARY_ENV, _load_library


_OPERATIONS = (
    'PyObject_Type', 'Py_IncRef', 'Py_DecRef',
    'PyDict_Copy', 'PyDict_Next', 'PyDict_SetItem', 'PyDict_Size',
    'PyList_GetSlice', 'PyList_Size', 'PyList_GetItem', 'PyList_SetItem',
    'PyUnicode_GetLength', 'PyLong_AsLongLongAndOverflow',
    'PyDict_GetItemWithError', 'PyBytes_FromStringAndSize', 'PyFloat_AsDouble',
    'PyUnicode_AsUTF8AndSize', 'PyErr_Clear', 'PyObject_Repr', 'PySet_Add',
)
_TYPES = (dict, list, str, int, float, bool)


class _PythonAPI(ctypes.Structure):
    # Must match PythonApi in l2_data_native.rs.
    _fields_ = [(name, ctypes.c_void_p) for name in _OPERATIONS]
    _fields_ += [(t.__name__, ctypes.py_object) for t in _TYPES]
    _fields_ += [('none', ctypes.py_object)]


class JsonPreflight(IntEnum):
    FALLBACK = 0
    OVERSIZE = 1
    ENCODE = 2
    STREAM = 3


class _CellKeys(ctypes.Structure):
    _fields_ = [(name, ctypes.py_object) for name in
                ('cells','x','z','ground','wall','bed','material','original','bed_codes','reference')]


_CELL_KEYS = ctypes.byref(_CellKeys('visible_cells','x','z','ground','wall','bed','material','original',
                                  {'red':1,'blue':2,'green':3,'yellow':4}, 'reference'))


@lru_cache(maxsize=1)
def _load_python_library(path):
    if sys.implementation.name != 'cpython' or sysconfig.get_config_var('Py_GIL_DISABLED'):
        return None
    geometry = _load_library(path)
    # PyDLL keeps the GIL and propagates errors from any failing C-API call.
    library = ctypes.PyDLL(geometry._name, handle=geometry._handle)
    borrowed_type = getattr(ctypes.pythonapi, 'Py_TYPE', None)
    bind_type = getattr(library, 'bedwars_l2_bind_borrowed_type', None)
    if borrowed_type is not None and bind_type is not None:
        bind_type.argtypes = [ctypes.c_void_p]
        bind_type.restype = None
        bind_type(borrowed_type)
    api = _PythonAPI(*(ctypes.cast(getattr(ctypes.pythonapi, name), ctypes.c_void_p)
                       for name in _OPERATIONS), *_TYPES, None)
    return library,ctypes.byref(api)


@lru_cache(maxsize=1)
def _load_data_kernels(path):
    loaded=_load_python_library(path)
    if loaded is None:return None
    library,api=loaded
    copy_json = library.bedwars_l2_copy_json
    copy_json.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.py_object, ctypes.py_object]
    copy_json.restype = ctypes.c_int32
    preflight = library.bedwars_l2_json_preflight
    preflight.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.py_object, ctypes.c_int64]
    preflight.restype = ctypes.c_int32
    plain = library.bedwars_l2_plain_state_json
    plain.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.py_object, ctypes.py_object]
    plain.restype = ctypes.c_int32
    return copy_json, preflight, plain, api


def _data_kernels():
    path = os.environ.get(_LIBRARY_ENV)
    return _load_data_kernels(path) if path else None


def copy_l2_json(value):
    """Detach engine-owned JSON, retaining deepcopy semantics for other objects."""
    kernels = _data_kernels()
    if kernels is not None:
        copy_json, _, _, api = kernels
        output = [None]
        if copy_json(api, value, output):
            return output[0]
    return deepcopy(value)


@lru_cache(maxsize=1)
def _load_changed_copy(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library, api = loaded
    copy = library.bedwars_l2_copy_changed_json
    copy.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.py_object, ctypes.py_object, ctypes.py_object]
    copy.restype = ctypes.c_int32
    return copy, api


def copy_l2_changed_json(value, prior):
    """Detach a plan update while preserving paths identical to a verified owned row."""
    if value is prior:
        return prior
    path = os.environ.get(_LIBRARY_ENV)
    loaded = _load_changed_copy(path) if path else None
    if loaded is not None:
        copy, api = loaded
        output = [None]
        if copy(api,value,prior,output):
            return output[0]
    return deepcopy(value)


def json_preflight(value, limit):
    """Select an encoder or prove oversize using the canonical size bounds."""
    kernels = _data_kernels()
    if kernels is not None and type(limit) is int and 0 <= limit <= 2**63 - 1:
        _, preflight, _, api = kernels
        return JsonPreflight(preflight(api, value, limit))
    return JsonPreflight.FALLBACK


def plain_state_json(value, previous):
    """Recognize plain safe JSON, borrowing only previously validated objects."""
    kernels = _data_kernels()
    if kernels is None:
        return None
    _, _, plain, api = kernels
    return bool(plain(api, value, previous))


@lru_cache(maxsize=1)
def _load_projection_kernels(path):
    loaded=_load_python_library(path)
    if loaded is None:return None
    library,api=loaded
    common=[ctypes.POINTER(_PythonAPI),ctypes.POINTER(_CellKeys),ctypes.py_object]
    copy=library.bedwars_l2_copy_projection
    copy.argtypes=[*common,ctypes.py_object]; copy.restype=ctypes.c_int32
    encode=library.bedwars_l2_encode_projection_cells
    encode.argtypes=[*common,ctypes.py_object]; encode.restype=ctypes.c_int32
    route=library.bedwars_l2_visible_route
    route.argtypes=[*common,ctypes.c_int32,ctypes.c_int32,ctypes.c_double,ctypes.c_double,
                    ctypes.POINTER(ctypes.c_int32)]
    route.restype=ctypes.c_int32
    return copy,encode,route,api


def _projection_kernels():
    path=os.environ.get(_LIBRARY_ENV)
    return _load_projection_kernels(path) if path else None


def copy_l2_projection(value):
    """Detach a frame-owned projection with independent cell dictionaries."""
    kernels=_projection_kernels()
    if kernels is not None:
        copy,_,_,api=kernels
        output=[None]
        if copy(api,_CELL_KEYS,value,output):return output[0]
    return copy_l2_json(value)


def encode_projection_cells(cells):
    kernels=_projection_kernels()
    if kernels is not None:
        _,encode,_,api=kernels
        output=[None]
        if encode(api,_CELL_KEYS,cells,output):return output[0]
    return None


def bounded_route_coordinates(start,target):
    return all(-120<=coordinate<=120 for coordinate in start) and all(
            type(coordinate) in (int,float) and abs(coordinate)<=120 and (coordinate*2)%1==0
            for coordinate in target)


def visible_route(cells,start,target):
    """Return (handled, first step) for a bounded, exact native route."""
    kernels=_projection_kernels()
    if kernels is not None and bounded_route_coordinates(start,target):
        _,_,route,api=kernels
        point=(ctypes.c_int32*2)()
        status=route(api,_CELL_KEYS,cells,*start,*target,point)
        if status:return True,tuple(point) if status==2 else None
    return False,None


_ROUTE_SIDE=241
_RouteGrid=ctypes.c_uint8*((_ROUTE_SIDE*_ROUTE_SIDE+7)//8)


@lru_cache(maxsize=1)
def _load_route_grid_kernels(path):
    loaded=_load_python_library(path)
    if loaded is None:
        return None
    library,api=loaded
    prepare=library.bedwars_l2_prepare_visible_routes
    prepare.argtypes=[ctypes.POINTER(_PythonAPI),ctypes.POINTER(_CellKeys),ctypes.py_object,_RouteGrid]
    prepare.restype=ctypes.c_int32
    route=library.bedwars_l2_route_on_grid
    route.argtypes=[_RouteGrid,ctypes.c_int32,ctypes.c_int32,ctypes.c_double,ctypes.c_double,
                    ctypes.POINTER(ctypes.c_int32)]
    route.restype=ctypes.c_int32
    return prepare,route,api


def prepare_visible_routes(cells):
    """Prepare a walkable grid from a private immutable observation view."""
    path=os.environ.get(_LIBRARY_ENV)
    kernels=_load_route_grid_kernels(path) if path else None
    if kernels is None:
        return None
    prepare,route,api=kernels
    grid=_RouteGrid()
    return (route,grid) if prepare(api,_CELL_KEYS,cells,grid) else None


def route_on_grid(prepared,start,target):
    """Query a prepared grid with coordinates checked by bounded_route_coordinates."""
    route,grid=prepared
    point=(ctypes.c_int32*2)()
    return tuple(point) if route(grid,*start,*target,point)==2 else None


class _TerrainKeys(ctypes.Structure):
    _fields_ = [(name, ctypes.py_object) for name in ('instance_id', 'kind')]


_TERRAIN_KEYS = ctypes.byref(_TerrainKeys('instance_id', 'kind'))


@lru_cache(maxsize=1)
def _load_terrain_kernel(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library, api = loaded
    scan = library.bedwars_l2_scan_terrain
    scan.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.POINTER(_TerrainKeys),
                     ctypes.py_object, ctypes.py_object, ctypes.POINTER(ctypes.c_int32),
                     ctypes.c_uint64, ctypes.py_object, ctypes.py_object]
    scan.restype = ctypes.c_int32
    return scan, api


def scan_terrain(terrain, originals, bounds, next_id):
    """Check plain terrain and collect placed keys in the original iteration order."""
    path = os.environ.get(_LIBRARY_ENV)
    if not path or type(terrain) is not dict or not len(originals) <= len(terrain) <= 16_384:
        return None
    if not all(type(edge) is int and -2**31 <= edge < 2**31 for edge in bounds):
        return None
    kernel = _load_terrain_kernel(path)
    if kernel is None:
        return None
    scan, api = kernel
    ids = set()
    placed = [None] * (len(terrain) - len(originals))
    if scan(api, _TERRAIN_KEYS, terrain, originals, (ctypes.c_int32 * 4)(*bounds),
            next_id, ids, placed) and len(ids) == len(terrain):
        return ids, placed
    return None


@lru_cache(maxsize=1)
def _load_size_kernel(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library, api = loaded
    size = library.bedwars_l2_json_utf8_size
    size.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.py_object]
    size.restype = ctypes.c_ssize_t
    bounded = library.bedwars_l2_json_utf8_size_bounded
    bounded.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.py_object, ctypes.c_size_t]
    bounded.restype = ctypes.c_ssize_t
    return size, bounded, api


def json_utf8_size(value, *, limit=None):
    """Return a supported compact UTF-8 JSON size within the optional limit."""
    path = os.environ.get(_LIBRARY_ENV)
    kernels = _load_size_kernel(path) if path else None
    if kernels is not None:
        size, bounded, api = kernels
        if limit is None:
            result = size(api, value)
        elif type(limit) is int and 0 <= limit <= sys.maxsize:
            result = bounded(api, value, limit)
        else:
            return None
        if result >= 0:
            return result
    return None


@lru_cache(maxsize=1)
def _load_object_changes(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library, api = loaded
    changes = library.bedwars_l2_json_object_changes
    changes.argtypes = [ctypes.POINTER(_PythonAPI), *([ctypes.py_object] * 3)]
    changes.restype = ctypes.c_int32

    def compare(current, previous):
        result = {}
        return result if changes(api, current, previous, result) else None

    return compare


def owned_json_object_changes():
    """Return a sparse comparison for validated, engine-owned plain objects."""
    path = os.environ.get(_LIBRARY_ENV)
    return _load_object_changes(path) if path else None


class _VisibleObjectKeys(ctypes.Structure):
    _fields_ = [(name, ctypes.py_object) for name in
                ('kind','item','position','quantity','reference','velocity','x','z')]


_VISIBLE_OBJECT_KEYS = ctypes.byref(_VisibleObjectKeys(
    'kind','item','position','quantity','reference','velocity','x','z'))


@lru_cache(maxsize=1)
def _load_visible_object_encoder(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library, api = loaded
    encode = library.bedwars_l2_encode_visible_objects
    encode.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.POINTER(_VisibleObjectKeys),
                       ctypes.py_object, ctypes.py_object]
    encode.restype = ctypes.c_int32

    def encode_objects(objects):
        output = [None]
        return output[0] if encode(api, _VISIBLE_OBJECT_KEYS, objects, output) else None

    return encode_objects


def owned_visible_object_encoder():
    """Bind canonical encoding for the engine's private visible object list."""
    path = os.environ.get(_LIBRARY_ENV)
    return _load_visible_object_encoder(path) if path else None


class _PickupKeys(ctypes.Structure):
    _fields_ = [(name, ctypes.py_object) for name in
                ('kind','life','spatial','ready','expires','x','y','z')]


_PICKUP_KEYS = ctypes.byref(_PickupKeys(
    'kind','life','spatial','pickup_ready_at','expires_at','x','y','z'))


@lru_cache(maxsize=1)
def _load_pickup_rows(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library,api = loaded
    scan = library.bedwars_l2_pickup_rows
    scan.argtypes = [ctypes.POINTER(_PythonAPI),ctypes.POINTER(_PickupKeys),ctypes.c_int64,
                     ctypes.py_object,ctypes.py_object,ctypes.py_object,
                     ctypes.POINTER(ctypes.c_double),ctypes.POINTER(ctypes.c_uint16)]
    scan.restype = ctypes.c_ssize_t
    return scan,api


def scan_pickup_rows(players, roster, entities, tick, physics, ground):
    """Select ready ground rows inside alive players' exact pickup boxes."""
    capacity = len(roster)*len(entities)
    path = os.environ.get(_LIBRARY_ENV)
    loaded = _load_pickup_rows(path) if path and 0 < capacity <= 65_536 else None
    if loaded is None:
        return None
    scan,api = loaded
    height = ground['pickup_vertical_expansion']
    geometry = (ctypes.c_double * 5)(physics['player_width']/2,physics['player_depth']/2,
                                    ground['pickup_horizontal_expansion'],
                                    -height,physics['player_height']+height)
    output = (ctypes.c_uint16 * capacity)()
    count = scan(api,_PICKUP_KEYS,tick,players,roster,entities,geometry,output)
    return None if count < 0 else memoryview(output).cast('B').cast('H')[:count]


@lru_cache(maxsize=1)
def _load_snapshot_kernels(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library, api = loaded
    create = library.bedwars_l2_new_snapshot_encoder
    create.argtypes = []
    create.restype = ctypes.c_void_p
    close = library.bedwars_l2_drop_snapshot_encoder
    close.argtypes = [ctypes.c_void_p]
    close.restype = None
    encode = library.bedwars_l2_encode_snapshot
    encode.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.c_void_p, ctypes.py_object,
                       ctypes.py_object, ctypes.c_size_t, ctypes.py_object]
    encode.restype = ctypes.c_int32
    return create, close, encode, api


class _SnapshotEncoder:
    """Pair native byte proofs with the live engine-owned snapshot tree."""

    def __init__(self, create, close, encode, api):
        from weakref import finalize

        self._encode = encode
        self._api = api
        self._cache = create()
        finalize(self, close, self._cache)
        self._previous = None

    def __call__(self, snapshot, limit):
        if type(limit) is not int or not 0 <= limit <= sys.maxsize:
            return None
        output = [None]
        if self._encode(self._api, self._cache, snapshot, self._previous, limit, output):
            self._previous = snapshot
            return output[0]
        return None


def owned_snapshot_encoder():
    """Build a byte cache for consecutive immutable snapshots in one Runner."""
    path = os.environ.get(_LIBRARY_ENV)
    kernels = _load_snapshot_kernels(path) if path else None
    return _SnapshotEncoder(*kernels) if kernels is not None else None


class _ProjectionBatchEncoder(_SnapshotEncoder):
    def __call__(self, snapshot, limit):
        if type(snapshot) is not dict or len(snapshot)>64 or type(limit) is not int or not 0 <= limit <= sys.maxsize:
            return None
        output = [None]*len(snapshot)
        if self._encode(self._api,self._cache,snapshot,self._previous,limit,output):
            self._previous=snapshot
            return output
        return None


@lru_cache(maxsize=1)
def _load_projection_batch_kernels(path):
    bound = _load_snapshot_kernels(path)
    if bound is None:
        return None
    create,close,old,api = bound
    library,_ = _load_python_library(path)
    encode = library.bedwars_l2_encode_projections
    encode.argtypes = old.argtypes
    encode.restype = old.restype
    return create,close,encode,api


def owned_projection_batch_encoder():
    """Render canonical player projections in their current dictionary order."""
    path = os.environ.get(_LIBRARY_ENV)
    kernels = _load_projection_batch_kernels(path) if path else None
    return _ProjectionBatchEncoder(*kernels) if kernels is not None else None


@lru_cache(maxsize=1)
def _load_request_history_size(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library, api = loaded
    measure = library.bedwars_l2_request_history_size
    measure.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.py_object, ctypes.py_object,
                        ctypes.c_ssize_t, ctypes.c_size_t]
    measure.restype = ctypes.c_ssize_t
    return measure, api


def request_history_size(value, prior, old_size, limit):
    """Measure a request ledger against the reliable byte count of its parent."""
    if not (0 <= old_size <= sys.maxsize and 0 <= limit <= sys.maxsize):
        return None
    path = os.environ.get(_LIBRARY_ENV)
    loaded = _load_request_history_size(path) if path else None
    if loaded is None:
        return None
    measure, api = loaded
    result = measure(api, value, prior, old_size, limit)
    return result if result >= 0 else None
