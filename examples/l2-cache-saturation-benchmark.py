"""Measure bounded immutable-ledger caches on a synthetic historical workload."""
import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
import time
import tracemalloc

from bedwars_arena.core import l2_state
from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.world_state import runtime_info
from bedwars_arena.interfaces import actions, l2_actions


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--entries',type=int,default=12000)
    args=parser.parse_args()
    if args.entries<1:parser.error('entries must be positive')
    state=json.loads(Path(args.checkpoint).read_text(encoding='utf-8'))['match']['world']['state']
    l2_state.validate_l2_state(state,load_l2_definitions(),boundary=True)
    message=next(json.loads(value) for value in state['execution']['seen_messages'].values()
                 if json.loads(value)['category']=='fact')
    request=next(json.loads(entry['fingerprint']) for values in state['execution']['request_records'].values()
                 for entry in values.values() if entry['result']['status']!='rejected' and
                 l2_actions.request_error(json.loads(entry['fingerprint'])['request']) is None)
    messages=[];fingerprints=[]
    for index in range(args.entries):
        message['id']=f'i{index+1:016x}';message['commit_id']=f'i{index+args.entries+1:016x}'
        messages.append(encode(message))
        request['decision_round_id']=f'synthetic-round-{index}'
        request['request']['request_id']=f'synthetic-request-{index}'
        fingerprints.append(encode(request))
    digest=sha256(('\n'.join(messages)+'\n'+'\n'.join(fingerprints)).encode('utf-8')).hexdigest()
    limits={'requests_per_packet':32,'payload_depth':4,'container_items':32,
            'string_utf8_bytes':512,'request_utf8_bytes':2048}
    jobs=(('messages',l2_state._message_cache,messages,l2_state._inspect_ledger_message),
          ('fingerprints',actions._fingerprint_cache,fingerprints,actions._inspect_request_fingerprint),
          ('accepted_shapes',l2_actions._accepted_shape_cache,fingerprints,
           lambda value:l2_actions.accepted_shape_error(value,limits)))
    results={}
    for name,cache,values,inspect in jobs:
        cache.clear();samples=[]
        for _ in range(2):
            start=time.perf_counter()
            for value in values:
                result=inspect(value)
                if name=='accepted_shapes' and result is not None:raise ValueError('Invalid synthetic request')
            samples.append(time.perf_counter()-start)
        cached=len(cache);cache.clear();gc.collect();tracemalloc.start()
        try:
            for value in values:inspect(value)
            current,peak=tracemalloc.get_traced_memory()
        finally:tracemalloc.stop()
        results[name]={'entries_cached':cached,'cold_seconds':samples[0],'warm_seconds':samples[1],
                       'cold_cache_traced_current_bytes':current,'cold_cache_traced_peak_bytes':peak}
    result={'runtime':runtime_info(),'fixture_tick':state['tick'],'synthetic_entries_per_cache':args.entries,
            'input_sha256':digest,'results':results,
            'note':'Entries are synthetic independent messages, not a resumed match or a long-game measurement. '
                   'Traced cache allocations exclude the input strings created before measurement.'}
    output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
