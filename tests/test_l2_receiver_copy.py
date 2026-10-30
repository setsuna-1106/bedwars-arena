"""Copy-on-write L2 input staging agrees with fully detached intake."""
from copy import deepcopy
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_state import L2Boundary
from bedwars_arena.interfaces import l2_actions
from bedwars_arena.interfaces.receiver import receive
from test_l2_life import LIMITS
from test_l2_s3_engine import req


class L2ReceiverCopyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def packet(self,pid='red_1',requests=None,**overrides):
        packet={'protocol_version':1,'match_id':'receiver-copy','player_id':pid,'decision_round_id':'r0',
                'observed_tick':0,'life_index':1,'requests':[] if requests is None else requests}
        packet.update(overrides);return packet

    def receive(self,state,packet,share):
        return receive(state,self.definitions,packet,action_spec=l2_actions,
                       max_bytes=LIMITS['input_bytes_per_player_per_round'],_share_unmodified=share)

    def test_new_duplicate_conflicting_stale_and_malformed_inputs_match(self):
        world=L2Boundary.create(self.definitions,seed=119,limits=LIMITS,match_id='receiver-copy')
        world.open_round('r0');initial=world.state
        move=req('m1','move',{'x':1,'z':0});processed,_=self.receive(initial,self.packet(requests=[move]),False)
        cases=[(initial,self.packet(requests=[move])),
               (initial,self.packet(requests=[req('a','move',{'x':1,'z':0}),req('b','move',{'x':0,'z':1})])),
               (initial,self.packet(requests=[req('bad','unknown',{})])),
               (initial,self.packet(requests=[move],life_index=2)),
               (initial,self.packet(requests=[move],decision_round_id='old')),
               (processed,self.packet(requests=[move])),
               (processed,self.packet(requests=[req('m1','move',{'x':-1,'z':0})])),
               (processed,self.packet('red_2',[req('x','move',{'x':0,'z':1})]))]
        for state,packet in cases:
            with self.subTest(packet=packet):
                original=deepcopy(state);full,full_reply=self.receive(state,packet,False)
                shared,shared_reply=self.receive(state,packet,True)
                self.assertEqual(state,original);self.assertEqual(shared,full);self.assertEqual(shared_reply,full_reply)

    def test_internal_staging_does_not_modify_prior_round_or_other_player_ledger(self):
        world=L2Boundary.create(self.definitions,seed=120,limits=LIMITS,match_id='receiver-copy')
        world.open_round('r0');initial=world.state
        first,_=self.receive(initial,self.packet(requests=[req('a','turn',{'x':1,'z':0})]),True)
        before=deepcopy(first)
        second,_=self.receive(first,self.packet('red_2',[req('b','move',{'x':0,'z':1})]),True)
        self.assertEqual(first,before)
        self.assertEqual(first['execution']['round']['submitted'],['red_1'])
        self.assertEqual(second['execution']['round']['submitted'],['red_1','red_2'])
        self.assertNotIn('red_2',first['execution']['request_records'])
        self.assertNotIn('red_1',initial['execution']['request_records'])


if __name__=='__main__': unittest.main()
