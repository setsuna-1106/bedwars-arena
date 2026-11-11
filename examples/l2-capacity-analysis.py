"""Calculate conditional L2 capacity bounds without selecting formal limits."""
import argparse
import json
from pathlib import Path

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import validate_limits
from bedwars_arena.runner.l2_match import (L2MatchRunner, _external_record_reservation,
                                           _round_record_reservation)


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


def analyze_execution_limits(definitions,limits,*,horizon,decision_interval=1,snapshot_interval=500):
    """Expose conservative input and record bounds for a fresh standard run."""
    for value in (horizon,decision_interval,snapshot_interval):
        if type(value) is not int or value<1:raise ValueError('Intervals and horizon must be positive integers')
    limits=validate_limits(limits)
    if limits['schema_version']<17:raise ValueError('Aggregate L2 input limits require schema 17 or newer')
    players=len(definitions.scenario.data['players'])
    rounds=(horizon+decision_interval-1)//decision_interval
    requests=limits['input_shape_limits']['requests_per_packet']
    fallback=len(L2MatchRunner._fallback('seat','round'))
    extras=limits['input_record_counts']['external_inputs']
    round_reserve=_round_record_reservation(limits,players)
    external_reserve=_external_record_reservation(limits)
    indexed=1+horizon//snapshot_interval
    primary_upper=rounds*players*(requests+fallback)
    external_upper=extras*requests
    return {'horizon_ticks':horizon,'decision_interval_ticks':decision_interval,
            'snapshot_interval_ticks':snapshot_interval,'players':players,'rounds_upper':rounds,
            'input':{'requests_per_primary_upper':requests,'fallback_requests_per_seat':fallback,
                     'primary_and_fallback_request_entries_upper':primary_upper,
                     'external_packet_record_cap':extras,
                     'external_request_entries_upper':external_upper,
                     'combined_request_entries_upper':primary_upper+external_upper,
                     'combined_message_and_request_ledger_cap':limits['seen_messages_and_requests'],
                     'player_round_utf8_bytes':limits['input_aggregate_limits']['player_round_utf8_bytes'],
                     'round_utf8_bytes':limits['input_aggregate_limits']['round_utf8_bytes']},
            'records':{'round_count_cap':limits['input_record_counts']['rounds'],
                       'round_count_covers_horizon':limits['input_record_counts']['rounds']>=rounds,
                       'round_reservation_bytes':round_reserve,
                       'round_budget_bytes':limits['round_record_utf8_bytes'],
                       'rounds_guaranteed_if_each_uses_full_reservation':limits['round_record_utf8_bytes']//round_reserve,
                       'round_bytes_for_all_full_reservations':rounds*round_reserve,
                       'external_reservation_bytes':external_reserve,
                       'external_budget_bytes':limits['external_record_utf8_bytes'],
                       'externals_guaranteed_if_each_uses_full_reservation':limits['external_record_utf8_bytes']//external_reserve,
                       'frame_count_cap':limits['frame_record_limits']['count'],
                       'frame_count_covers_horizon':limits['frame_record_limits']['count']>=horizon,
                       'snapshot_index_count_upper':indexed,
                       'snapshot_index_count_cap':limits['snapshot_index_limits']['count'],
                       'snapshot_count_covers_horizon':limits['snapshot_index_limits']['count']>=indexed,
                       'snapshot_index_bytes_cap':limits['snapshot_index_limits']['utf8_bytes'],
                       'single_match_snapshot_bytes_cap':limits['match_snapshot_utf8_bytes']},
            'assumptions':[
                'A fresh episode uses the fixed roster, one primary packet per active seat per decision and at most one two-request fallback.',
                'External entries use the total configured record count; bounds include rejected and duplicate attempts and may not be jointly reachable.',
                'Request-entry bounds cover individually processed items, not the contents of an oversized raw packet rejected as a whole.',
                'Request-entry upper bounds ignore envelope bytes and other limits; they are not expected traffic or a proof that capacity will be reached.',
                'Full-reservation counts are sufficient guarantees; smaller actual records can permit more entries, so exceeding them does not imply failure.',
                'Count coverage alone does not guarantee byte, work, memory, disk, callback or gameplay capacity.',
                'This analysis neither creates nor approves a formal execution profile.']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--horizon',type=int,default=18000)
    parser.add_argument('--packet-bytes',type=int,required=True)
    parser.add_argument('--limits',help='Optional schema 17+ execution limits JSON to analyze')
    parser.add_argument('--decision-interval',type=int,default=1)
    parser.add_argument('--snapshot-interval',type=int,default=500)
    parser.add_argument('--output',help='Optional new JSON result')
    args=parser.parse_args();definitions=load_l2_definitions()
    result=analyze(definitions,horizon=args.horizon,packet_bytes=args.packet_bytes)
    if args.limits:
        limits=json.loads(Path(args.limits).read_text(encoding='utf-8'))
        result['execution_limits']=analyze_execution_limits(definitions,limits,horizon=args.horizon,
            decision_interval=args.decision_interval,snapshot_interval=args.snapshot_interval)
    text=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    if args.output:
        target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('x',encoding='utf-8') as out:out.write(text)
    print(text,end='')


if __name__=='__main__': main()
