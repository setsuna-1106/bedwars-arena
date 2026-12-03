"""An optimistic L2 action mask derived solely from an authorized observation.

It filters only capabilities and facts known to this player. Core still checks
hidden geometry, race conditions, costs and target validity at execution.
"""
import math
from bedwars_arena.core.geometry_work import charge, charge_visits, counted


UPGRADE_COSTS={'sharpened_swords':'attack_cost','reinforced_armor':'armor_cost',
               'maniac_miner':'mining_cost','forge':'forge_cost'}
ALL_ACTIONS=('turn','select_item','move','cancel','attack','consume','break_bed',
             'shoot','place_tnt','buy_upgrade','buy_trap','buy','break_block',
             'place_block','chest_transfer','drop_resource')


def _render_mask(enabled,rules,alive,inventory,held,held_rules,enemy_bed,break_block,near,
                 levels,queue,chest):
    allowed=dict.fromkeys(ALL_ACTIONS,False)
    selected=[]; upgrades={}; can_trap=False
    if alive:
        for kind in ('turn','select_item','move','cancel'):
            allowed[kind]=kind in enabled
        selected=[None]+sorted(inventory) if 'select_item' in enabled else []
        allowed['attack']='attack' in enabled and (held_rules is None or held_rules['melee_damage'] is not None)
        allowed['shoot']='shoot' in enabled and held=='bow' and inventory.get('arrow',0)>0
        allowed['consume']='consume' in enabled and held in ('golden_apple','speed_potion','invisibility_potion') and inventory.get(held,0)>0
        allowed['place_tnt']='place_tnt' in enabled and held=='tnt' and inventory.get('tnt',0)>0
        allowed['place_block']='place_block' in enabled and held in ('wool','wood','end_stone') and inventory.get(held,0)>0
        allowed['break_block']=break_block
        allowed['break_bed']='break_bed' in enabled and enemy_bed and (held_rules is None or held_rules['break_allowed'])
        diamond=inventory.get('diamond',0)
        if near and 'buy_upgrade' in enabled:
            for upgrade,cost_key in UPGRADE_COSTS.items():
                level=levels.get(upgrade,0); costs=rules['upgrades'][cost_key]
                if level<len(costs) and diamond>=costs[level]:
                    upgrades[upgrade]=level+1
        allowed['buy_upgrade']=bool(upgrades)
        trap_rules=rules['traps']
        can_trap=(near and queue<trap_rules['capacity'] and diamond>=trap_rules['prices'][queue]
                  and 'buy_trap' in enabled)
        allowed['buy_trap']=can_trap
        allowed['buy']='buy' in enabled and near
        allowed['drop_resource']='drop_resource' in enabled and any(inventory.get(k,0) for k in ('iron','gold','diamond','emerald'))
        allowed['chest_transfer']='chest_transfer' in enabled and chest
    return {'schema_version':1,'semantics':'known_information_only','hold':bool(alive and enabled),
            'actions':allowed,'selectable_items':selected,'upgrade_targets':upgrades,
            'trap_options':dict.fromkeys(rules['traps']['kinds'],can_trap)}


def action_mask(observation,enabled_actions,*,_break_block_scan=None,_owned_cache=None):
    """Return public eligibility hints; never inspect world state or internal IDs."""
    enabled=enabled_actions if type(enabled_actions) is frozenset else set(enabled_actions)
    pid=observation['self_player_id']; team_id=observation['team_id']
    me=next(player for player in observation['teammates'] if player['player_id']==pid)
    alive=me['life']=='alive'
    rules=observation['rules']
    if not alive:
        return _render_mask(enabled,rules,False,{},None,None,False,False,False,{},0,False)
    inventory=me.get('inventory',{}); held=me.get('held_item')
    held_rules=None if held is None else rules['inventory']['items'][held]
    break_block=False
    if 'break_block' in enabled and (held_rules is None or held_rules['break_allowed']):
        if _break_block_scan is None:
            break_block=any(any(cell[layer] is not None and 'reference' in cell[layer] for layer in ('ground','wall'))
                            for cell in counted(observation['visible_cells'],'mask_cell_candidates'))
        else:
            break_block,visits=_break_block_scan
            charge_visits('mask_cell_candidates',visits)
    enemy_bed=any(team['team_id']!=team_id and team['bed_status']=='present' for team in observation['teams'])
    own=next(team for team in observation['static_map']['teams'] if team['team_id']==team_id)
    pos=me['position']; shop=own['shop']
    charge('mask_shop_distance')
    near=math.hypot(pos['x']-shop['x'],pos['z']-shop['z'])<=rules['shop']['range_blocks']
    levels=observation['own_team']['upgrades']; queue=len(observation['own_team']['traps'])
    chest=bool(observation['accessible_chests'])
    if _owned_cache is None:
        return _render_mask(enabled,rules,alive,inventory,held,held_rules,enemy_bed,break_block,near,levels,queue,chest)
    # Validated item quantities are positive. Only diamond prices use the
    # exact quantity; the other hints need the inventory keys.
    key=(enabled,held,tuple(inventory),inventory.get('diamond',0),enemy_bed,break_block,near,
         tuple(levels.items()),queue,chest)
    mask=_owned_cache.get(key)
    if mask is None:
        mask=_render_mask(enabled,rules,alive,inventory,held,held_rules,enemy_bed,break_block,near,levels,queue,chest)
        if len(_owned_cache)>=128:
            _owned_cache.clear()
        _owned_cache[key]=mask
    return mask
