"""L2 request syntax and groups; legality and gameplay effects remain in core."""
import math
import json
from threading import Lock

from bedwars_arena.core.time import MAX_SAFE_INTEGER, identifier, integer
from bedwars_arena.core.scheduler import _json

GROUPS = {'turn':'turn', 'select_item':'select_item', 'move':'movement',
          'attack':'interaction', 'break_block':'interaction', 'break_bed':'interaction',
          'place_block':'interaction', 'chest_transfer':'interaction', 'consume':'interaction',
          'shoot':'interaction', 'place_tnt':'interaction', 'buy':'buy',
          'buy_upgrade':'buy', 'buy_trap':'buy', 'drop_resource':'drop_resource'}
ORDER = {'turn':0,'select_item':1,'movement':2,'interaction':3,'buy':4,'drop_resource':5}
PHASE = {'turn':20,'select_item':20,'movement':20,'interaction':20,'buy':40,'drop_resource':45}
RESOURCES = {'iron','gold','diamond','emerald'}
CHEST_ITEMS = RESOURCES | {'wool','wood','end_stone'}
ITEMS = CHEST_ITEMS | {'wooden_sword','iron_sword','diamond_sword','shears','axe_1','axe_2',
                       'pickaxe_1','pickaxe_2','bow','arrow','tnt','golden_apple',
                       'speed_potion','invisibility_potion'}
PRODUCTS = (ITEMS - RESOURCES - {'wooden_sword','shears'}) | {'armor_1','armor_2'}
UPGRADES = {'sharpened_swords','reinforced_armor','maniac_miner','forge'}
TRAPS = {'mining_fatigue','reveal'}
_SHAPE_CACHE_MAX_ENTRIES=65536
_SHAPE_CACHE_MAX_CHARS=512
_accepted_shape_cache={}
_accepted_shape_lock=Lock()


def _shape_metrics(request):
    """Measure one JSON request and its payload's nested container shape."""
    payload=request['payload']
    if not isinstance(payload,dict):raise ValueError('Payload must be an object')
    size=len(json.dumps(request,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8'))
    max_depth=max_items=max_string=0;stack=[(payload,1)]
    while stack:
        value,depth=stack.pop()
        if isinstance(value,dict):
            max_depth=max(max_depth,depth);max_items=max(max_items,len(value))
            for key,child in value.items():
                if not isinstance(key,str):raise ValueError('Payload keys must be strings')
                max_string=max(max_string,len(key.encode('utf-8')))
                stack.append((child,depth+1))
        elif isinstance(value,(list,tuple)):
            max_depth=max(max_depth,depth);max_items=max(max_items,len(value))
            stack.extend((child,depth+1) for child in value)
        elif isinstance(value,str):
            max_string=max(max_string,len(value.encode('utf-8')))
        elif value is not None and type(value) not in (bool,int,float):
            raise ValueError('Payload contains an unsupported value')
    return (max_depth,max_items,max_string,size)


def _shape_exceeds(metrics,limits):
    depth,items,string_bytes,request_bytes=metrics
    return (depth>limits['payload_depth'] or items>limits['container_items'] or
            string_bytes>limits['string_utf8_bytes'] or request_bytes>limits['request_utf8_bytes'])


def shape_error(request,limits):
    try:
        return 'MALFORMED' if _shape_exceeds(_shape_metrics(request),limits) else None
    except (KeyError,TypeError,ValueError,UnicodeError,OverflowError,RecursionError):
        return 'MALFORMED'


def _remember_accepted_shape(fingerprint, metrics):
    if len(fingerprint)<=_SHAPE_CACHE_MAX_CHARS:
        with _accepted_shape_lock:
            if len(_accepted_shape_cache)<_SHAPE_CACHE_MAX_ENTRIES:
                _accepted_shape_cache.setdefault(fingerprint,metrics)


def accepted_shape_error(fingerprint,limits):
    """Recheck current limits against cached immutable request metadata."""
    result=_accepted_shape_cache.get(fingerprint) if len(fingerprint)<=_SHAPE_CACHE_MAX_CHARS else None
    if result is None:
        try:
            request=json.loads(fingerprint)['request']
            result=(request_error(request) is None,_shape_metrics(request))
        except (KeyError,TypeError,ValueError,UnicodeError,OverflowError,RecursionError):
            result=(False,None)
        _remember_accepted_shape(fingerprint,result)
    valid,metrics=result
    return 'MALFORMED' if not valid or _shape_exceeds(metrics,limits) else None


def group(request):
    return request['payload']['channel'] if request['kind'] == 'cancel' else GROUPS[request['kind']]


def request_error(request, *, _checked_json=False):
    """Check public syntax only. An accepted request has not consumed anything."""
    if not isinstance(request,dict) or set(request) != {'request_id','kind','payload'}:
        return 'MALFORMED'
    try:
        identifier(request['request_id'],'request id')
        kind,payload = request['kind'],request['payload']
        if not isinstance(kind,str) or kind not in GROUPS and kind != 'cancel':
            return 'UNKNOWN_ACTION'
        if not isinstance(payload,dict): return 'MALFORMED'
        if kind in ('turn','move'):
            if set(payload) != {'x','z'} or not all(type(payload[k]) in (int,float) and math.isfinite(payload[k]) for k in ('x','z')):
                return 'MALFORMED'
            if kind == 'turn' and payload['x'] == payload['z'] == 0: return 'MALFORMED'
        elif kind == 'select_item':
            if set(payload) != {'item'} or payload['item'] is not None and payload['item'] not in ITEMS:
                return 'MALFORMED'
        elif kind in ('attack','shoot'):
            if payload: return 'MALFORMED'
        elif kind == 'break_block':
            if set(payload) != {'reference'}: return 'MALFORMED'
            identifier(payload['reference'],'public reference')
        elif kind == 'break_bed':
            if set(payload) != {'team_id'}: return 'MALFORMED'
            identifier(payload['team_id'],'team id')
        elif kind in ('place_block','place_tnt'):
            expected = {'x','z','layer'} if kind == 'place_block' else {'x','z'}
            if set(payload) != expected or kind == 'place_block' and payload['layer'] not in ('bridge','wall'):
                return 'MALFORMED'
            if any(type(payload[k]) is not int or not -MAX_SAFE_INTEGER <= payload[k] <= MAX_SAFE_INTEGER for k in ('x','z')):
                return 'MALFORMED'
        elif kind == 'cancel':
            if set(payload) != {'channel'} or payload['channel'] not in ('movement','interaction'):
                return 'MALFORMED'
        elif kind == 'buy':
            if set(payload) != {'product'} or payload['product'] not in PRODUCTS: return 'MALFORMED'
        elif kind == 'buy_upgrade':
            if set(payload) != {'upgrade','target_level'} or payload['upgrade'] not in UPGRADES: return 'MALFORMED'
            integer(payload['target_level'],'target_level',1)
        elif kind == 'buy_trap':
            if set(payload) != {'trap_type','max_cost'} or payload['trap_type'] not in TRAPS: return 'MALFORMED'
            integer(payload['max_cost'],'max_cost')
        elif kind == 'drop_resource':
            if set(payload) != {'resource','quantity'} or payload['resource'] not in RESOURCES: return 'MALFORMED'
            integer(payload['quantity'],'quantity',1)
        elif kind == 'chest_transfer':
            if set(payload) != {'team_id','direction','item','quantity'} or payload['direction'] not in ('deposit','withdraw') or payload['item'] not in CHEST_ITEMS:
                return 'MALFORMED'
            identifier(payload['team_id'],'team id'); integer(payload['quantity'],'quantity',1)
        elif kind == 'consume':
            if set(payload) != {'item'} or payload['item'] not in ('golden_apple','speed_potion','invisibility_potion'):
                return 'MALFORMED'
        if not _checked_json:
            _json(request)
    except (ValueError,TypeError,OverflowError):
        return 'MALFORMED'
    return None


_REQUEST_CHECK = request_error
_SHAPE_CHECK = shape_error


def _check_flat_input(request, fingerprint, limits):
    """Check one receiver-built fingerprint without encoding its request twice."""
    if (request_error is not _REQUEST_CHECK or shape_error is not _SHAPE_CHECK or
            type(request) is not dict or request.keys() != {'request_id','kind','payload'} or
            type(request['request_id']) is not str or type(request['kind']) is not str or
            any(type(key) is not str for key in request)):
        return None
    payload = request['payload']
    if type(payload) is not dict:
        return None
    max_string = 0
    try:
        decoded = json.loads(fingerprint)
        recorded = decoded['request']
        if recorded.keys() != request.keys() or recorded['request_id'] != request['request_id'] or recorded['kind'] != request['kind']:
            return None
        recorded_payload = recorded['payload']
        if type(recorded_payload) is not dict or len(recorded_payload) != len(payload):
            return None
        for key,value in payload.items():
            if type(key) is not str:
                return None
            # A custom sibling request might have changed a caller-owned
            # object after its fingerprint was made. Only certify what the
            # actual encoded bytes still describe.
            previous = recorded_payload[key]
            if type(previous) is not type(value) or previous != value:
                return None
            max_string = max(max_string,len(key.encode('utf-8')))
            if type(value) is str:
                max_string = max(max_string,len(value.encode('utf-8')))
            elif type(value) is int:
                if not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
                    return None
            elif type(value) is float:
                if (not math.isfinite(value) or value == 0.0 and
                        math.copysign(1.0,value) != math.copysign(1.0,previous)):
                    return None
            elif value is not None and type(value) is not bool:
                return None
        # The compact fingerprint has a final sorted 'request' field after
        # its scalar bindings. Its value is the canonical request verbatim.
        separator = ',"request":'
        start = fingerprint.index(separator) + len(separator)
        size = len(fingerprint)-start-1 if fingerprint.isascii() else len(fingerprint[start:-1].encode('utf-8'))
        bindings = (decoded['player_id'],decoded['match_id'],decoded['decision_round_id'],recorded['request_id'],
                    integer(decoded['observed_tick'],'observed_tick'),integer(decoded['life_index'],'life_index',1))
        if any(type(value) is not str for value in bindings[:4]):
            return None
    except (AttributeError,KeyError,TypeError,UnicodeError,ValueError):
        return None
    metrics = (1,len(payload),max_string,size)
    reason = 'MALFORMED' if _shape_exceeds(metrics,limits) else request_error(request,_checked_json=True)
    return reason, metrics, bindings
