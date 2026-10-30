"""Calculate conditional L2 capacity bounds without selecting formal limits."""
import argparse
import json
from pathlib import Path

from bedwars_arena.core.l2_definitions import load_l2_definitions


def analyze(definitions,*,horizon,packet_bytes):
    if type(horizon) is not int or horizon<1 or type(packet_bytes) is not int or packet_bytes<1:
        raise ValueError('Horizon and packet size must be positive integers')
    profile=definitions.profile.data;map_data=definitions.map.data
    players=len(definitions.scenario.data['players'])
    lifetime=profile['ground_items']['lifetime_ticks'];attempts={};accumulation={}
    for generator in map_data['generators']:
        kind=generator['kind'];rule=profile['generators'][kind]
        period=(min(profile['upgrades']['forge_iron_periods']) if kind=='base_iron' else
                min(profile['upgrades']['forge_gold_periods']) if kind=='base_gold' else rule['period_ticks'])
        quantity=rule['quantity'];capacity=rule['capacity']
        attempts[generator['generator_id']]=(horizon+period-1)//period
        accumulation[generator['generator_id']]=min(capacity,((lifetime+period-1)//period)*quantity)
    # Every parseable new request must contain at least an object with a valid
    # one-character request_id. Envelope and separators only increase bytes.
    minimum_request_bytes=len(json.dumps({'request_id':'a'},separators=(',',':')).encode())
    requests_per_packet=packet_bytes//minimum_request_bytes
    largest_resource_stack=max(profile['inventory']['items'][item]['stack_limit']
                               for item in ('iron','gold','diamond','emerald'))
    entity_limit=profile['ground_items']['entity_limit']
    drop_entities=(profile['inventory']['stack_capacity']*largest_resource_stack+entity_limit-1)//entity_limit
    return {'horizon_ticks':horizon,'players':players,'packet_bytes':packet_bytes,
            'generator_attempt_upper_by_stream':attempts,
            'generator_attempt_upper_total':sum(attempts.values()),
            'no_pickup_generated_units_upper_by_stream':accumulation,
            'no_pickup_generated_units_upper_total':sum(accumulation.values()),
            'accepted_requests_six_groups_scenario':horizon*players*6,
            'minimum_parseable_request_bytes':minimum_request_bytes,
            'parseable_new_requests_per_packet_upper':requests_per_packet,
            'one_packet_per_player_per_round_request_upper':horizon*players*requests_per_packet,
            'late_or_retry_packets_bound_by_single_packet_limit':False,
            'drop_only_loose_entity_upper':players*drop_entities*lifetime,
            'assumptions':[
                'Generator upper bounds use the fastest configured periods, independent streams and unit quantities.',
                'No-pickup accumulation excludes other sources, upgrades to capacity and movement between regions.',
                'Input totals assume one packet per player per tick and exclude additional late/retry packets.',
                'Drop-only bound ignores resource conservation and does not cover other entity sources.',
                'These conditional estimates do not constitute a formal execution configuration.']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--horizon',type=int,default=18000)
    parser.add_argument('--packet-bytes',type=int,required=True)
    parser.add_argument('--output',help='Optional new JSON result')
    args=parser.parse_args();result=analyze(load_l2_definitions(),horizon=args.horizon,packet_bytes=args.packet_bytes)
    text=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    if args.output:
        target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('x',encoding='utf-8') as out:out.write(text)
    print(text,end='')


if __name__=='__main__': main()
