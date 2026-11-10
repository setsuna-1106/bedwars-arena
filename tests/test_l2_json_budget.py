"""Transaction byte checks reject oversize without first encoding all JSON."""
import json
import gc
import random
import tracemalloc
import unittest
from unittest.mock import patch

from bedwars_arena.core.l2_capacity import _json_exceeds_limit, enforce_transaction_limits
from bedwars_arena.core.messages import FactEvent, ScheduledTask
from bedwars_arena.core.transactions import ChangeSet


class L2JsonBudgetTests(unittest.TestCase):
    def test_streamed_counts_match_canonical_utf8_at_boundaries(self):
        shared={'猫':['🙂','quote"slash\\','\n\t',0,-0.0,12.5,None,True]}
        examples=[None,[],{},'',{'b':shared,'a':[shared,{'\x00':'控制'}]},
                  [1,2,{'a':False,'long':'é'*70}]]
        for value in examples:
            size=len(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                                allow_nan=False).encode('utf-8'))
            for limit in {0,max(0,size-1),size,size+1}:
                with self.subTest(value=value,limit=limit):
                    self.assertEqual(_json_exceeds_limit(value,limit),size>limit)

    def test_large_builtin_value_is_rejected_before_encoding(self):
        value={'requests':['猫'*1000000]}
        with patch.object(json.JSONEncoder,'iterencode',side_effect=AssertionError('encoded')):
            self.assertTrue(_json_exceeds_limit(value,4096))

    def test_large_accepted_value_uses_streamed_counting(self):
        shared='猫'*400000+'🙂\n\t"\\'
        value={'text':shared,'extra':[shared,-0.0,{'猫':True}]}
        size=len(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8'))
        with patch('bedwars_arena.core.l2_capacity._bytes',side_effect=AssertionError('full encoding')):
            self.assertFalse(_json_exceeds_limit(value,size))
            self.assertTrue(_json_exceeds_limit(value,size-1))

    def test_accepted_large_string_does_not_require_a_large_encoded_copy(self):
        value={'text':'猫'*5000000}
        gc.collect();tracemalloc.start()
        try:
            self.assertFalse(_json_exceeds_limit(value,20000000))
            _,peak=tracemalloc.get_traced_memory()
        finally:tracemalloc.stop()
        self.assertLess(peak,1000000)

    def test_large_mixed_values_match_standard_json(self):
        rng=random.Random(741)
        def make_value(depth):
            if depth and rng.random()<0.55:
                if rng.random()<0.5:
                    return {f'k{i}':make_value(depth-1) for i in range(rng.randrange(4))}
                return [make_value(depth-1) for _ in range(rng.randrange(5))]
            return rng.choice([None,True,False,-0.0,1e300,-340282366920938463463374607431768211456,
                               '猫🙂\n\t\\"',''])
        for _ in range(50):
            value={'prefix':'猫'*350000,'value':make_value(4)}
            size=len(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),
                                allow_nan=False).encode('utf-8'))
            for limit in (size-1,size,size+1):
                self.assertEqual(_json_exceeds_limit(value,limit),size>limit)

    def test_large_non_string_keys_and_nonfinite_values_keep_json_rules(self):
        value={2:'猫'*400000,1:'value'}
        size=len(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8'))
        self.assertFalse(_json_exceeds_limit(value,size))
        self.assertTrue(_json_exceeds_limit(value,size-1))
        with self.assertRaises(ValueError):
            _json_exceeds_limit({'text':'猫'*400000,'number':float('nan')},20000000)

    def test_circular_input_is_rejected_without_unbounded_walk(self):
        value=[];value.append(value)
        with self.assertRaisesRegex(ValueError,'Circular'):_json_exceeds_limit(value,100000000)

    def test_oversize_message_payloads_are_rejected_before_parsing(self):
        limits={'allocated_ids':100,'facts':100,'facts_utf8_bytes':100,'plan_utf8_bytes':100000}
        plan=ChangeSet(1,1,0)
        plan.emit(kind='message',tick=1,phase=20,payload={'text':'猫'*1000})
        with patch.object(FactEvent,'to_dict',side_effect=AssertionError('parsed')):
            with self.assertRaisesRegex(ValueError,'facts_utf8_bytes'):
                enforce_transaction_limits(plan,limits)
        plan=ChangeSet(1,1,0)
        plan.add_tasks.append(ScheduledTask.create(task_id=plan.allocate(),kind='task',created_at=0,
            execute_at=1,phase=25,source_order=0,payload={'text':'猫'*1000}))
        limits['plan_utf8_bytes']=100
        with patch.object(ScheduledTask,'to_dict',side_effect=AssertionError('parsed')):
            with self.assertRaisesRegex(ValueError,'plan_utf8_bytes'):
                enforce_transaction_limits(plan,limits)


if __name__=='__main__':unittest.main()
