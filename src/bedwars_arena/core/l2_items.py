"""L2 capacity and atomic ground-item creation shared by phase processors."""
from ._l2_data_native import scan_pickup_rows
from ._l2_visibility_native import scan_pickup_pairs
from .geometry import AABB, Vec2
from .geometry_work import charge, charge_visits, counted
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
    profile=definitions.profile._data_view(); ground=profile['ground_items']
    terrain=Terrain.from_world(state,definitions.map._data_view())
    box=AABB.centered(Vec2(x,z),ground['width'],ground['depth'])
    x0,x1,z0,z1=terrain.bounds
    return (x0<=box.min_x and box.max_x<=x1 and z0<=box.min_z and box.max_z<=z1 and
            terrain.safe_drop(Vec2(x,z),ground['width'],ground['depth']))


def create_ground(plan,state,definitions,*,tick,item,quantity,x,z,delay,source):
    integer(quantity,'ground quantity',1); integer(delay,'pickup delay')
    profile=definitions.profile._data_view(); rules=profile['ground_items']
    if item not in profile['container']['allowed_items'] or not safe_ground(state,definitions,x,z):
        raise ValueError('Invalid L2 ground item or position')
    limit=rules['entity_limit']; needed=(quantity+limit-1)//limit
    existing=sum(e['kind']=='ground_item' for eid,e in counted(state['entities'].items(),'ground_existing_scans',since=3)
                 if eid not in plan.entities)
    pending=sum(e is not None and e['kind']=='ground_item'
                for e in counted(plan.entities.values(),'ground_pending_scans',since=3))
    if existing+pending+needed>state['execution_limits']['ground_entities']:
        raise ValueError('L2 ground entity budget exceeded')
    if not isinstance(source,dict) or set(source)!={'kind','source_id'}:
        raise ValueError('Invalid L2 ground source')
    # Every creation is a distinct batch; only its split entities may coalesce.
    source={**source,'batch_id':plan.allocate()}; ids=[]
    while quantity:
        charge('ground_entity_creations',since=3)
        count=min(quantity,limit); quantity-=count
        entity_id=plan.allocate(); expires=tick+rules['lifetime_ticks']
        plan.entities[entity_id]={'entity_id':entity_id,'kind':'ground_item','item_key':item,
            'quantity':count,'spatial':{'x':x,'y':rules['center_y'],'z':z},
            'created_at':tick,'pickup_ready_at':tick+delay,'expires_at':expires,'source':source.copy()}
        plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='expire_ground_item',
            created_at=tick,execute_at=expires,phase=0,source_order=0,payload={'entity_id':entity_id}))
        ids.append(entity_id)
    return ids


class _GroundPhaseIndex:
    """Ground rows for one validated, engine-owned entity table."""

    def __init__(self):
        self.source = None
        self.items = ()
        self.single_batches = True
        self._ordered = None

    def read(self, entities):
        if entities is not self.source:
            items = tuple(entity for entity in entities.values() if entity['kind']=='ground_item')
            batches = {entity['source']['batch_id'] for entity in items}
            self.source = entities
            self.items = items
            self.single_batches = len(batches)==len(items)
            self._ordered = None
        return self.items

    def ordered(self, entities):
        items = self.read(entities)
        if self._ordered is None:
            self._ordered = sorted(items,key=_pickup_order)
        return self._ordered


def _pickup_order(entity):
    return entity['created_at'],entity['entity_id']


def merge_ground(state,definitions,tick,*,budget,_index=None):
    """Conservatively combine compatible stationary entities at phase 30."""
    from copy import deepcopy
    from .l2_life import _require_phase
    _require_phase(state,tick,30)
    integer(budget,'remaining merge work'); work=0

    def account(count=1):
        nonlocal work
        charge('ground_merge_checks',count,since=3)
        work+=count
        if work>budget: raise ValueError('Work budget exceeded')

    def visit(count):
        nonlocal work
        actual = min(count,budget-work+1)
        charge_visits('ground_merge_checks',actual,since=3)
        work += actual
        if work>budget: raise ValueError('Work budget exceeded')

    entities = state['entities']
    if _index is not None:
        visit(len(entities))
        ground = _index.read(entities)
        if _index.single_batches:
            # Every group is a singleton. Their order cannot affect the
            # outcome and each charged visit still precedes the work check.
            visit(len(ground))
            return None,work
    else:
        ground = entities.values()

    groups={}
    for entity in ground:
        if _index is None: account()
        if entity['kind']!='ground_item': continue
        source=entity['source']; pos=entity['spatial']
        key=(entity['item_key'],source['kind'],source['source_id'],source['batch_id'],
             entity['created_at'],entity['pickup_ready_at'],entity['expires_at'],pos['x'],pos['y'],pos['z'])
        groups.setdefault(key,[]).append(entity)
    plan=ChangeSet.from_state(state); limit=definitions.profile._data_view()['ground_items']['entity_limit']; removed=[]
    for key,entries in sorted(groups.items()):
        if len(entries)==1:
            account()
            continue
        entries=sorted(entries,key=lambda entry:(entry['created_at'],entry['entity_id']))
        remaining=[deepcopy(entry) for entry in entries]
        for index,receiver in enumerate(remaining):
            account()
            if receiver['quantity']==0: continue
            for donor in remaining[index+1:]:
                account()
                if receiver['quantity']>=limit: break
                if donor['quantity']==0: continue
                amount=min(limit-receiver['quantity'],donor['quantity'])
                receiver['quantity']+=amount; donor['quantity']-=amount
                plan.entities[receiver['entity_id']]=deepcopy(receiver)
                plan.entities[donor['entity_id']]=deepcopy(donor) if donor['quantity'] else None
                if donor['quantity']==0:
                    removed.append(donor['entity_id'])
                plan.emit(kind='ground_items_merged',tick=tick,phase=30,
                    payload={'receiver_id':receiver['entity_id'],'donor_id':donor['entity_id'],
                             'batch_id':key[3],'item':key[0],'quantity':amount})
    if removed:
        tasks=state['execution']['pending_tasks']; account(len(tasks))
        expiry={task['payload'].get('entity_id'):task['id'] for task in tasks if task['kind']=='expire_ground_item'}
        plan.cancel_tasks.extend(expiry[eid] for eid in removed)
    return (plan if plan.entities else None),work


def _pickup_box(position,physics,ground):
    expansion=ground['pickup_horizontal_expansion']
    return AABB.centered(Vec2(position['x'],position['z']),physics['player_width'],physics['player_depth']).expanded(
        expansion,expansion)


def pickup_candidates(state,profile,tick,roster,entities,*,_borrow_state=False):
    """Yield possible transfers with their original player-major work index."""
    physics,ground=profile['physics'],profile['ground_items']
    if _borrow_state:
        pairs=scan_pickup_rows(state['players'],roster,entities,tick,physics,ground)
        if pairs is not None:
            for pair in pairs:
                row,col=divmod(pair,len(entities))
                yield pair+1,roster[row],entities[col]['entity_id']
            return
    height=ground['pickup_vertical_expansion']
    items=[(index,row['entity_id'],Vec2(row['spatial']['x'],row['spatial']['z']))
           for index,row in enumerate(entities) if row['pickup_ready_at']<=tick<row['expires_at']
           and -height<=row['spatial']['y']<=physics['player_height']+height]
    if not items:return
    players=[(index,pid,_pickup_box(life['spatial'],physics,ground)) for index,pid in enumerate(roster)
             if (life:=state['players'][pid]['life'])['kind']=='alive']
    pairs=scan_pickup_pairs([(box.min_x,box.max_x,box.min_z,box.max_z) for _,_,box in players],
                            [(point.x,point.z) for _,_,point in items])
    if pairs is not None:
        for pair in pairs:
            row,col=divmod(pair,len(items))
            player_index,pid,_=players[row]
            entity_index,eid,_=items[col]
            yield player_index*len(entities)+1+entity_index,pid,eid
        return
    for player_index,pid,box in players:
        start=player_index*len(entities)+1
        for entity_index,eid,point in items:
            if box.contains_closed(point):
                yield start+entity_index,pid,eid


def pickup(state,definitions,tick,player_id,entity_id,_profile=None):
    """Attempt one ordinary ground transfer; the caller fixes traversal order."""
    from .l2_life import _require_phase
    from .legality import _pending_void
    _require_phase(state,tick,32)
    player=state['players'][player_id]; entity=state['entities'].get(entity_id)
    if player['life']['kind']!='alive' or _pending_void(state,player) or entity is None or entity['kind']!='ground_item':
        return None
    if not entity['pickup_ready_at']<=tick<entity['expires_at']:
        return None
    profile=definitions.profile._data_view() if _profile is None else _profile
    physics=profile['physics']; ground=profile['ground_items']
    position=player['life']['spatial']; item_pos=entity['spatial']
    box=_pickup_box(position,physics,ground)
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
