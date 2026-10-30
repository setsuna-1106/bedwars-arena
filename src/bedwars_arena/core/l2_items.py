"""L2 capacity and atomic ground-item creation shared by phase processors."""
from .geometry import AABB, Vec2
from .messages import ScheduledTask
from .terrain import Terrain
from .time import integer
from .transactions import ChangeSet


def capacity_for(inventory, item, profile, *, capacity=None):
    catalog=profile['inventory']['items']; limit=catalog[item]['stack_limit']
    occupied=sum((count+catalog[key]['stack_limit']-1)//catalog[key]['stack_limit']
                 for key,count in inventory.items())
    free=(profile['inventory']['stack_capacity'] if capacity is None else capacity)-occupied
    current=inventory.get(item,0)
    return ((limit-current%limit)%limit if current else 0)+free*limit


def safe_ground(state, definitions, x, z):
    profile=definitions.profile.data; ground=profile['ground_items']
    terrain=Terrain.from_world(state,definitions.map.data)
    box=AABB.centered(Vec2(x,z),ground['width'],ground['depth'])
    x0,x1,z0,z1=terrain.bounds
    return (x0<=box.min_x and box.max_x<=x1 and z0<=box.min_z and box.max_z<=z1 and
            terrain.safe_drop(Vec2(x,z),ground['width'],ground['depth']))


def create_ground(plan,state,definitions,*,tick,item,quantity,x,z,delay,source):
    integer(quantity,'ground quantity',1); integer(delay,'pickup delay')
    profile=definitions.profile.data; rules=profile['ground_items']
    if item not in profile['container']['allowed_items'] or not safe_ground(state,definitions,x,z):
        raise ValueError('Invalid L2 ground item or position')
    limit=rules['entity_limit']; needed=(quantity+limit-1)//limit
    existing=sum(e['kind']=='ground_item' for eid,e in state['entities'].items() if eid not in plan.entities)
    pending=sum(e is not None and e['kind']=='ground_item' for e in plan.entities.values())
    if existing+pending+needed>state['execution_limits']['ground_entities']:
        raise ValueError('L2 ground entity budget exceeded')
    ids=[]
    while quantity:
        count=min(quantity,limit); quantity-=count
        entity_id=plan.allocate(); expires=tick+rules['lifetime_ticks']
        plan.entities[entity_id]={'entity_id':entity_id,'kind':'ground_item','item_key':item,
            'quantity':count,'spatial':{'x':x,'y':rules['center_y'],'z':z},
            'created_at':tick,'pickup_ready_at':tick+delay,'expires_at':expires,'source':source.copy()}
        plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='expire_ground_item',
            created_at=tick,execute_at=expires,phase=0,source_order=0,payload={'entity_id':entity_id}))
        ids.append(entity_id)
    return ids


def pickup(state,definitions,tick,player_id,entity_id):
    """Attempt one ordinary ground transfer; the caller fixes traversal order."""
    from .l2_life import _require_phase
    from .legality import _pending_void
    _require_phase(state,tick,32)
    player=state['players'][player_id]; entity=state['entities'].get(entity_id)
    if player['life']['kind']!='alive' or _pending_void(state,player) or entity is None or entity['kind']!='ground_item':
        return None
    if not entity['pickup_ready_at']<=tick<entity['expires_at']:
        return None
    profile=definitions.profile.data; physics=profile['physics']; ground=profile['ground_items']
    position=player['life']['spatial']; item_pos=entity['spatial']
    box=AABB.centered(Vec2(position['x'],position['z']),physics['player_width'],physics['player_depth']).expanded(
        ground['pickup_horizontal_expansion'],ground['pickup_horizontal_expansion'])
    if (not box.contains_closed(Vec2(item_pos['x'],item_pos['z'])) or
            not -ground['pickup_vertical_expansion']<=item_pos['y']<=physics['player_height']+ground['pickup_vertical_expansion']):
        return None
    item=entity['item_key']; quantity=min(entity['quantity'],capacity_for(player['life']['inventory'],item,profile))
    if quantity<=0: return None
    from copy import deepcopy
    plan=ChangeSet.from_state(state); updated=deepcopy(player); inventory=updated['life']['inventory']
    inventory[item]=inventory.get(item,0)+quantity; plan.players[player_id]=updated
    remaining=entity['quantity']-quantity
    if remaining:
        leftover=deepcopy(entity); leftover['quantity']=remaining; plan.entities[entity_id]=leftover
    else:
        plan.entities[entity_id]=None
    plan.emit(kind='item_picked_up',tick=tick,phase=32,
              payload={'player_id':player_id,'entity_id':entity_id,'item':item,'quantity':quantity})
    return plan
