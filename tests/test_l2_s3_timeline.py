"""Real-tick S3 timing with guarded unsupported subsystems and recovery."""
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import L2Boundary
from l2_s3_fixture import step, submit
from test_l2_life import LIMITS


class L2S3TimelineTests(unittest.TestCase):
    def test_100_hit_180_heal_then_hit_and_snapshot_recovery(self):
        defs=load_l2_definitions()
        preset={'players':{'red_1':{'x':0,'z':0,'facing_x':1,'facing_z':0,'protection_ticks':0},
                           'blue_1':{'x':1,'z':0,'facing_x':-1,'facing_z':0,'protection_ticks':0,'health':14}}}
        state=L2Boundary.create(defs,seed=17,limits=LIMITS,match_id='s3-timeline',preset=preset).state
        def request(rid,kind,payload): return {'request_id':rid,'kind':kind,'payload':payload}
        for _ in range(99): state,_=step(state,defs)
        self.assertEqual(state['players']['blue_1']['life']['vitality']['health'],15)
        state=submit(state,defs,'r99',{'red_1':[request('attack1','attack',{})]})
        state,facts=step(state,defs)
        self.assertEqual(state['players']['blue_1']['life']['vitality']['health'],11)
        self.assertEqual(state['players']['blue_1']['life']['regeneration']['next_trigger_at'],180)
        self.assertEqual([f['kind'] for f in facts if f['kind']=='melee_hit'],['melee_hit'])
        state=submit(state,defs,'r100',{'red_1':[request('cancel','cancel',{'channel':'interaction'})]})
        for _ in range(79): state,_=step(state,defs)
        self.assertEqual(state['tick'],179)
        state=submit(state,defs,'r179',{'red_1':[request('attack2','attack',{})]})
        state,facts=step(state,defs)
        self.assertEqual([f['kind'] for f in facts if f['kind'] in ('natural_heal','melee_hit')],
                         ['natural_heal','melee_hit'])
        self.assertEqual(state['players']['blue_1']['life']['vitality']['health'],8)
        self.assertEqual(state['players']['blue_1']['life']['regeneration']['next_trigger_at'],260)
        snapshot=L2Boundary(defs,state).snapshot()
        restored=L2Boundary.restore(snapshot,defs).state
        first,first_facts=step(state,defs); second,second_facts=step(restored,defs)
        self.assertEqual(first,second); self.assertEqual(first_facts,second_facts)


if __name__=='__main__': unittest.main()
