"""Native kernels for private, immutable stock policy inputs."""

import ctypes
from functools import lru_cache
import os

from bedwars_arena.core._l2_data_native import (
    _CELL_KEYS,
    _PythonAPI,
    _RouteGrid,
    _load_python_library,
    _load_route_grid_kernels,
)
from bedwars_arena.core._l2_visibility_native import _LIBRARY_ENV


_ROUTE_MEMO_SIZE = 8192


class _RouteMemoEntry(ctypes.Structure):
    _fields_ = [('cell', ctypes.c_void_p), ('code', ctypes.c_uint32)]


_RouteMemo = _RouteMemoEntry * _ROUTE_MEMO_SIZE


@lru_cache(maxsize=1)
def _stock_kernels(path):
    loaded = _load_python_library(path)
    if loaded is None:
        return None
    library, api = loaded
    prepare = library.bedwars_l2_prepare_cached_routes
    prepare.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.c_void_p, ctypes.py_object,
                        ctypes.py_object, _RouteMemo, ctypes.c_size_t, _RouteGrid]
    prepare.restype = ctypes.c_int32
    _, route, _ = _load_route_grid_kernels(path)
    guard = library.bedwars_l2_check_stock_namespace
    guard.argtypes = [ctypes.POINTER(_PythonAPI), ctypes.c_void_p, *([ctypes.py_object] * 6)]
    guard.restype = ctypes.c_int32
    type_dict = getattr(ctypes.pythonapi, 'PyType_GetDict', None)
    return prepare, route, guard, type_dict, api


def _configured_kernels():
    path = os.environ.get(_LIBRARY_ENV)
    return _stock_kernels(path) if path else None


def new_route_memo():
    kernels = _configured_kernels()
    if kernels is None:
        return None
    return _RouteMemo(), [None] * _ROUTE_MEMO_SIZE


def prepare_cached_routes(cells, memo):
    kernels = _configured_kernels()
    if kernels is None:
        return None
    prepare, route, _, _, api = kernels
    entries, anchors = memo
    grid = _RouteGrid()
    if prepare(api, _CELL_KEYS, cells, anchors, entries, _ROUTE_MEMO_SIZE, grid):
        return route, grid
    return None


def unchanged_policy(owners, expected, module, helpers, session, defaults):
    kernels = _configured_kernels()
    if kernels is None:
        return None
    _, _, guard, type_dict, api = kernels
    if type_dict is None:
        return None
    return bool(guard(api, type_dict, owners, expected, module, helpers, session, defaults))
