"""Single-frame L2 PPO features and a versioned observation-only action space."""
from math import floor, hypot

import numpy as np

from bedwars_arena.interfaces.l2_actions import CHEST_ITEMS, ITEMS, PRODUCTS, RESOURCES, TRAPS, UPGRADES


ENCODING_VERSION='l2-ppo-observation-v1'
ACTION_VERSION='l2-ppo-discrete-v1'
GRID_SIDE=24
GRID_CHANNELS=10
ITEMS=tuple(sorted(ITEMS))
PRODUCTS=tuple(sorted(PRODUCTS))
CHEST_ITEMS=tuple(sorted(CHEST_ITEMS))
RESOURCES=tuple(sorted(RESOURCES))
UPGRADES=tuple(sorted(UPGRADES))
TRAPS=tuple(sorted(TRAPS))
DIRECTIONS=((1,0),(1,1),(0,1),(-1,1),(-1,0),(-1,-1),(0,-1),(1,-1))
OBJECT_LIMIT=16
PLAYER_FEATURES=17+len(ITEMS)
FEATURE_SIZE=GRID_SIDE*GRID_SIDE*GRID_CHANNELS+12*PLAYER_FEATURES+4*5+OBJECT_LIMIT*7+11

# A single categorical decision can produce one continuous channel update and,
# when a visible target needs facing, a simultaneous turn. The fixed slots are
# ordered from this player's public view; they are not internal entity IDs.
ACTIONS=(('hold',),('cancel','movement'),('cancel','interaction'))+\
    tuple(('move',x,z) for x,z in DIRECTIONS)+tuple(('turn',x,z) for x,z in DIRECTIONS)+\
    (('select',None),)+tuple(('select',item) for item in ITEMS)+\
    (('attack',),('shoot',))+tuple(('consume',item) for item in ('golden_apple','speed_potion','invisibility_potion'))+\
    tuple(('break_bed',slot) for slot in range(3))+tuple(('break_block',slot) for slot in range(16))+\
    tuple(('place_block',layer,x,z) for layer in ('bridge','wall') for x,z in DIRECTIONS)+\
    tuple(('place_tnt',x,z) for x,z in ((0,0),)+DIRECTIONS)+\
    tuple(('buy',product) for product in PRODUCTS)+tuple(('buy_upgrade',name) for name in UPGRADES)+\
    tuple(('buy_trap',name) for name in TRAPS)+\
    tuple(('drop_resource',item,amount) for item in RESOURCES for amount in ('one','all'))+\
    tuple(('chest_transfer',slot,direction,item,amount) for slot in range(4)
          for direction in ('deposit','withdraw') for item in CHEST_ITEMS for amount in ('one','all'))


def _clip(value,scale=1): return max(-1.0,min(1.0,float(value)/scale))


def _position(value,lower,upper): return _clip(2*(value-lower)/(upper-lower)-1)


def _validate(obs):
    if (not isinstance(obs,dict) or obs.get('protocol_version')!=1 or
            set(obs['rules']['inventory']['items'])!=set(ITEMS) or
            set(obs['rules']['shop']['products'])!=set(PRODUCTS) or
            len(obs['static_map']['teams'])!=4 or len(obs['teammates'])!=3):
        raise ValueError('Incompatible L2 PPO observation or catalog')
    bounds=obs['static_map']['bounds']
    if bounds['max_x']<=bounds['min_x'] or bounds['max_z']<=bounds['min_z']:
        raise ValueError('Invalid L2 PPO map bounds')
    me=next((player for player in obs['teammates'] if player['player_id']==obs['self_player_id']),None)
    if me is None or me['team_id']!=obs['team_id']: raise ValueError('Missing L2 PPO player')
    return me


def encode_observation(obs):
    """Encode visible cells, public team state, teammates and visible objects only."""
    me=_validate(obs); bounds=obs['static_map']['bounds']; xmin,xmax=bounds['min_x'],bounds['max_x']
    zmin,zmax=bounds['min_z'],bounds['max_z']; grid=np.zeros((GRID_CHANNELS,GRID_SIDE,GRID_SIDE),dtype=np.float64)
    bin_area=(xmax-xmin)*(zmax-zmin)/(GRID_SIDE*GRID_SIDE)
    def put(channel,x,z):
        ix=int((x-xmin)*GRID_SIDE/(xmax-xmin)); iz=int((z-zmin)*GRID_SIDE/(zmax-zmin))
        if 0<=ix<GRID_SIDE and 0<=iz<GRID_SIDE: grid[channel,iz,ix]+=1/bin_area
    ground={'original':1,'wool':2,'wood':3,'end_stone':4};wall={'wool':5,'wood':6,'end_stone':7}
    for cell in obs['visible_cells']:
        x,z=cell['x'],cell['z'];put(0,x,z)
        if cell['ground'] is not None: put(ground[cell['ground']['material']],x,z)
        if cell['wall'] is not None: put(wall[cell['wall']['material']],x,z)
        if cell['bed'] is not None: put(8 if cell['bed']==obs['team_id'] else 9,x,z)
    np.clip(grid,0,1,out=grid)
    allies=[me]+sorted((p for p in obs['teammates'] if p['player_id']!=me['player_id']),key=lambda p:p['player_id'])
    enemies=sorted(obs['visible_enemies'],key=lambda p:(p['team_id'],p['player_id']))
    if len(enemies)>9: raise ValueError('Too many visible L2 enemies')
    players=[]
    for player in allies+enemies:
        ally=player['team_id']==obs['team_id']; life=player.get('life','alive')
        pos=player.get('position',{'x':0,'z':0}); facing=player.get('facing',{'x':0,'z':0})
        effects={effect['kind'] for effect in player.get('effects',[])}; inv=player.get('inventory',{})
        players.extend([1.0,float(player['player_id']==me['player_id']),float(ally),float(life=='alive'),
            float(life=='respawning'),float(life=='eliminated'),_position(pos['x'],xmin,xmax),
            _position(pos['z'],zmin,zmax),_clip(facing['x']),_clip(facing['z']),
            _clip(player.get('health',0),20),_clip(player.get('absorption',0),20),
            _clip(player.get('armor_tier',0),2),float('spawn_protection' in effects),
            float('speed' in effects),float('invisibility' in effects),float('mining_fatigue' in effects)])
        players.extend(_clip(inv.get(item,0),64) for item in ITEMS)
    players.extend([0.0]*(PLAYER_FEATURES*(12-len(allies)-len(enemies))))
    public={team['team_id']:team for team in obs['teams']}; team_features=[]
    for team in obs['static_map']['teams']:
        info=public[team['team_id']]; bed=team['bed']
        team_features.extend([float(team['team_id']==obs['team_id']),float(info['bed_status']=='present'),
                              _clip(info['remaining_players'],3),_position(bed['x'],xmin,xmax),
                              _position(bed['z'],zmin,zmax)])
    pos=me.get('position',{'x':0,'z':0})
    objects=sorted(obs['visible_objects'],key=lambda obj:((obj['position']['x']-pos['x'])**2+
                   (obj['position']['z']-pos['z'])**2,obj['reference']))[:OBJECT_LIMIT]
    object_features=[]
    for obj in objects:
        p=obj['position']; object_features.extend([1.0,_position(p['x'],xmin,xmax),_position(p['z'],zmin,zmax),
            float(obj['kind']=='ground_item'),float(obj['kind']=='arrow'),float(obj['kind']=='tnt'),
            _clip(obj.get('quantity',0),64)])
    object_features.extend([0.0]*(7*(OBJECT_LIMIT-len(objects))))
    own=next(team for team in obs['static_map']['teams'] if team['team_id']==obs['team_id'])
    direction=('north','east','south','west'); upgrades=obs['own_team']['upgrades'];traps=obs['own_team']['traps']
    globals_=[_clip(obs['observed_tick'],18000)]+[float(own['direction']==value) for value in direction]+\
             [_clip(upgrades.get(name,0),2) for name in UPGRADES]+[_clip(traps.count(name),3) for name in TRAPS]
    result=np.concatenate((grid.ravel(),np.asarray(players,dtype=np.float64),np.asarray(team_features,dtype=np.float64),
                           np.asarray(object_features,dtype=np.float64),np.asarray(globals_,dtype=np.float64)))
    if result.shape!=(FEATURE_SIZE,) or not np.isfinite(result).all(): raise ValueError('Invalid L2 PPO feature vector')
    return result


def _blocks(obs,position):
    values=[]
    for cell in obs['visible_cells']:
        for layer in ('ground','wall'):
            block=cell[layer]
            if block is None or 'reference' not in block: continue
            distance=hypot(cell['x']+.5-position['x'],cell['z']+.5-position['z'])
            if distance<=obs['rules']['building']['range_blocks']:
                values.append((distance,cell['x'],cell['z'],layer,block['reference']))
    return sorted(values)


def _targets(obs,me):
    position=me['position']; enemies=sorted(obs['visible_enemies'],key=lambda p:(
        (p['position']['x']-position['x'])**2+(p['position']['z']-position['z'])**2,p['player_id']))
    beds=[team for team in obs['static_map']['teams'] if team['team_id']!=obs['team_id']]
    chests=sorted(obs['accessible_chests'],key=lambda entry:entry['team_id'])
    cells={(cell['x'],cell['z']):cell for cell in obs['visible_cells']}
    return enemies,beds,_blocks(obs,position),chests,cells


def action_mask(obs):
    """Conservative candidate mask from public information; core rechecks legality."""
    me=_validate(obs); result=np.zeros(len(ACTIONS),dtype=np.bool_); result[0]=True
    if not obs['action_required'] or me['life']!='alive': return result
    inventory=me['inventory']; enabled=obs['action_mask']['actions']; position=me['position']
    enemies,beds,blocks,chests,cells=_targets(obs,me); team_states={t['team_id']:t for t in obs['teams']}
    for index,action in enumerate(ACTIONS[1:],1):
        kind=action[0]
        if kind in ('move','turn','cancel'): result[index]=enabled[kind]
        elif kind=='select': result[index]=enabled['select_item'] and action[1] in obs['action_mask']['selectable_items']
        elif kind=='attack': result[index]=enabled[kind] and bool(enemies) and hypot(
            enemies[0]['position']['x']-position['x'],enemies[0]['position']['z']-position['z'])<=3
        elif kind=='shoot': result[index]=enabled[kind]
        elif kind=='consume': result[index]=enabled[kind] and me['held_item']==action[1]
        elif kind=='break_bed':
            bed=beds[action[1]]; p=bed['bed']; result[index]=enabled[kind] and team_states[bed['team_id']]['bed_status']=='present' and \
                hypot(p['x']+.5-position['x'],p['z']+.5-position['z'])<=obs['rules']['building']['range_blocks']
        elif kind=='break_block': result[index]=enabled[kind] and action[1]<len(blocks)
        elif kind in ('place_block','place_tnt'):
            x,z=(action[2],action[3]) if kind=='place_block' else (action[1],action[2])
            cell=cells.get((floor(position['x'])+x,floor(position['z'])+z))
            result[index]=enabled[kind] and cell is not None and cell['bed'] is None and \
                (cell['ground'] is None if kind=='place_block' and action[1]=='bridge' else
                 cell['ground'] is not None and cell['wall'] is None)
        elif kind=='buy':
            product=obs['rules']['shop']['products'][action[1]]
            result[index]=enabled[kind] and inventory.get(product['currency'],0)>=product['price']
        elif kind=='buy_upgrade': result[index]=action[1] in obs['action_mask']['upgrade_targets']
        elif kind=='buy_trap': result[index]=obs['action_mask']['trap_options'].get(action[1],False)
        elif kind=='drop_resource': result[index]=enabled[kind] and inventory.get(action[1],0)>0
        elif kind=='chest_transfer' and enabled[kind] and action[1]<len(chests):
            source=inventory if action[2]=='deposit' else chests[action[1]]['inventory']
            result[index]=source.get(action[3],0)>0
    return result


def decode_action(obs,index):
    if type(index) is not int or not 0<=index<len(ACTIONS): raise ValueError('Invalid L2 PPO action index')
    if not action_mask(obs)[index]: raise ValueError('Masked L2 PPO action')
    action=ACTIONS[index];kind=action[0];me=_validate(obs)
    if kind=='hold': return []
    position=me['position'];enemies,beds,blocks,chests,_=_targets(obs,me); target=None
    if kind=='select': kind='select_item';payload={'item':action[1]}
    elif kind in ('move','turn'): payload={'x':action[1],'z':action[2]}
    elif kind=='cancel': payload={'channel':action[1]}
    elif kind in ('attack','shoot'):
        payload={}
        if kind=='attack': target=enemies[0]['position']
    elif kind=='consume': payload={'item':action[1]}
    elif kind=='break_bed':
        bed=beds[action[1]];payload={'team_id':bed['team_id']};target={'x':bed['bed']['x']+.5,'z':bed['bed']['z']+.5}
    elif kind=='break_block':
        _,x,z,_,reference=blocks[action[1]];payload={'reference':reference};target={'x':x+.5,'z':z+.5}
    elif kind=='place_block':
        x,z=floor(position['x'])+action[2],floor(position['z'])+action[3]
        payload={'x':x,'z':z,'layer':action[1]};target={'x':x+.5,'z':z+.5}
    elif kind=='place_tnt':
        x,z=floor(position['x'])+action[1],floor(position['z'])+action[2]
        payload={'x':x,'z':z};target={'x':x+.5,'z':z+.5}
    elif kind=='buy': payload={'product':action[1]}
    elif kind=='buy_upgrade': payload={'upgrade':action[1],'target_level':obs['action_mask']['upgrade_targets'][action[1]]}
    elif kind=='buy_trap': payload={'trap_type':action[1],'max_cost':obs['rules']['traps']['prices'][len(obs['own_team']['traps'])]}
    elif kind=='drop_resource':
        available=me['inventory'][action[1]];payload={'resource':action[1],'quantity':1 if action[2]=='one' else available}
    elif kind=='chest_transfer':
        chest=chests[action[1]];source=me['inventory'] if action[2]=='deposit' else chest['inventory']
        payload={'team_id':chest['team_id'],'direction':action[2],'item':action[3],
                 'quantity':1 if action[4]=='one' else source[action[3]]}
    else: raise ValueError('Unknown L2 PPO action')
    prefix=f"l2ppo-{obs['self_player_id']}-{obs['observed_tick']}-{index}"
    requests=[]
    if target is not None:
        dx,dz=target['x']-position['x'],target['z']-position['z'];length=hypot(dx,dz)
        if length: requests.append({'request_id':prefix+'-turn','kind':'turn','payload':{'x':dx/length,'z':dz/length}})
    requests.append({'request_id':prefix+'-action','kind':kind,'payload':payload})
    return requests
