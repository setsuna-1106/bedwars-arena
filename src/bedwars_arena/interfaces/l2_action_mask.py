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


def action_mask(observation,enabled_actions,*,_break_block_scan=None):
    """Return public eligibility hints; never inspect world state or internal IDs."""
    enabled=set(enabled_actions); pid=observation['self_player_id']; team_id=observation['team_id']
    me=next(player for player in observation['teammates'] if player['player_id']==pid)
    alive=me['life']=='alive'; inventory=me.get('inventory',{}); held=me.get('held_item')
    rules=observation['rules']; items=rules['inventory']['items']
    allowed={kind:False for kind in ALL_ACTIONS}
    selected=[]; upgrades={}; traps={kind:False for kind in rules['traps']['kinds']}
    if alive:
        for kind in ('turn','select_item','move','cancel'):
            allowed[kind]=kind in enabled
        selected=[None]+sorted(inventory) if 'select_item' in enabled else []
        held_rules=None if held is None else items[held]
        allowed['attack']='attack' in enabled and (held_rules is None or held_rules['melee_damage'] is not None)
        allowed['shoot']='shoot' in enabled and held=='bow' and inventory.get('arrow',0)>0
        allowed['consume']='consume' in enabled and held in ('golden_apple','speed_potion','invisibility_potion') and inventory.get(held,0)>0
        allowed['place_tnt']='place_tnt' in enabled and held=='tnt' and inventory.get('tnt',0)>0
        allowed['place_block']='place_block' in enabled and held in ('wool','wood','end_stone') and inventory.get(held,0)>0
        if 'break_block' in enabled and (held_rules is None or held_rules['break_allowed']):
            if _break_block_scan is None:
                allowed['break_block']=any(
                    any(cell[layer] is not None and 'reference' in cell[layer] for layer in ('ground','wall'))
                    for cell in counted(observation['visible_cells'],'mask_cell_candidates'))
            else:
                found,visits=_break_block_scan
                charge_visits('mask_cell_candidates',visits)
                allowed['break_block']=found
        enemy_bed=any(team['team_id']!=team_id and team['bed_status']=='present' for team in observation['teams'])
        allowed['break_bed']='break_bed' in enabled and enemy_bed and (held_rules is None or held_rules['break_allowed'])
        own=next(team for team in observation['static_map']['teams'] if team['team_id']==team_id)
        pos=me['position']; shop=own['shop']
        charge('mask_shop_distance')
        near=math.hypot(pos['x']-shop['x'],pos['z']-shop['z'])<=rules['shop']['range_blocks']
        diamond=inventory.get('diamond',0); levels=observation['own_team']['upgrades']
        for upgrade,cost_key in UPGRADE_COSTS.items():
            level=levels.get(upgrade,0); costs=rules['upgrades'][cost_key]
            if level<len(costs) and near and diamond>=costs[level] and 'buy_upgrade' in enabled:
                upgrades[upgrade]=level+1
        allowed['buy_upgrade']=bool(upgrades)
        queue=len(observation['own_team']['traps']); trap_rules=rules['traps']
        can_trap=(near and queue<trap_rules['capacity'] and diamond>=trap_rules['prices'][queue]
                  and 'buy_trap' in enabled)
        traps={kind:can_trap for kind in trap_rules['kinds']}
        allowed['buy_trap']=can_trap
        allowed['buy']='buy' in enabled and near
        allowed['drop_resource']='drop_resource' in enabled and any(inventory.get(k,0) for k in ('iron','gold','diamond','emerald'))
        allowed['chest_transfer']='chest_transfer' in enabled and bool(observation['accessible_chests'])
    return {'schema_version':1,'semantics':'known_information_only','hold':bool(alive and enabled),
            'actions':allowed,'selectable_items':selected,'upgrade_targets':upgrades,'trap_options':traps}
