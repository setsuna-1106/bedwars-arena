"""L2 capacity and atomic ground-item creation shared by phase processors."""
from .geometry import AABB, Vec2
from .messages import ScheduledTask
from .terrain import Terrain
from .time import integer


def capacity_for(inventory, item, profile):
    catalog=profile['inventory']['items']; limit=catalog[item]['stack_limit']
    occupied=sum((count+catalog[key]['stack_limit']-1)//catalog[key]['stack_limit']
                 for key,count in inventory.items())
    free=profile['inventory']['stack_capacity']-occupied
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
    existing=sum(e['kind']=='ground_item' for e in state['entities'].values())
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
