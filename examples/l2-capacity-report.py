"""Measure a saved L2 checkpoint without restoring or migrating it."""
import argparse
import json
from pathlib import Path

from bedwars_arena.core.l2_capacity import measure_l2_capacity


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',required=True)
    parser.add_argument('--output',required=True,help='New JSON result')
    args=parser.parse_args();source=Path(args.checkpoint)
    checkpoint=json.loads(source.read_text(encoding='utf-8'))
    if not isinstance(checkpoint,dict) or checkpoint.get('kind')!='bedwars-l2-runner-checkpoint':
        raise ValueError('Expected an L2 Runner checkpoint')
    records={key:checkpoint['runner'][key] for key in ('rounds','frames','external_inputs','snapshots')}
    result=measure_l2_capacity(checkpoint['match'],records=records)
    result['checkpoint_file_bytes']=source.stat().st_size
    result['note']='Measurements only; this does not validate, restore or migrate the checkpoint.'
    target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x',encoding='utf-8') as out: json.dump(result,out,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))


if __name__=='__main__': main()
