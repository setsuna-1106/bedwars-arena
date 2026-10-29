"""L2 request syntax and groups; legality and gameplay effects remain in core."""
import math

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


def group(request):
    return request['payload']['channel'] if request['kind'] == 'cancel' else GROUPS[request['kind']]


def request_error(request):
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
        _json(request)
    except (ValueError,TypeError,OverflowError):
        return 'MALFORMED'
    return None
