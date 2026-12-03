"""A prepared journal keeps the original fingerprints and byte-limit errors."""

import json
import unittest

from bedwars_arena.core._l2_data_native import json_utf8_size, request_history_size
from bedwars_arena.core.l2_capacity import _HistorySizes, enforce_transaction_limits, transaction_usage
from bedwars_arena.core.messages import Intent, ScheduledTask, _message_fingerprint
from bedwars_arena.core.scheduler import _json
from bedwars_arena.core.transactions import ChangeSet


class L2JournalEncodingTests(unittest.TestCase):
    def plan(self, text='发出"🙂"\n'):
        plan = ChangeSet(1, 1, 0)
        task = ScheduledTask.create(task_id=plan.allocate(),kind='expiry',created_at=0,
                                    execute_at=4,phase=25,source_order=0,
                                    payload={'id':'i0000000000000001','value':-0.0})
        plan.add_tasks.append(task)
        cause = {'category':'task','id':task.task_id}
        plan.add_intents.append(Intent.create(intent_id=plan.allocate(),kind='notice',created_at=1,
                                              target_phase=45,payload={'text':text},caused_by=cause))
        plan.emit(kind='test',tick=1,phase=25,payload={'text':text,'nested':[True,None,1e-3]},caused_by=cause)
        return plan

    def test_fingerprints_byte_limits_and_detached_views(self):
        plan = self.plan()
        groups = plan.facts, plan.add_tasks, plan.add_intents
        expected = [[_json(message.to_dict()) for message in group] for group in groups]
        self.assertEqual(expected, [[_message_fingerprint(message) for message in group] for group in groups])
        size = transaction_usage(plan)
        native = json_utf8_size({})
        if native is not None:
            self.assertEqual(expected, enforce_transaction_limits(plan,size,_prepare=True))
        else:
            self.assertIsNone(enforce_transaction_limits(plan,size,_prepare=True))
        for name in size:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                enforce_transaction_limits(plan,{**size,name:size[name]-1},_prepare=True)
        plan.add_tasks[0].payload['value'] = 3
        self.assertEqual(plan.add_tasks[0].payload['value'], 0)

    def test_bounded_size_is_only_reported_when_exact_plain_json_fits(self):
        data = {'message':['â🙂\u0000',0,1e100,-1.25,-0.0,False,True,None]}
        size = len(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf8'))
        if json_utf8_size(data) is None:
            return
        self.assertEqual(json_utf8_size(data,limit=size),size)
        self.assertIsNone(json_utf8_size(data,limit=size-1))
        self.assertIsNone(json_utf8_size({'invalid':chr(0xD800)},limit=1000))
        self.assertIsNone(json_utf8_size({False:0},limit=1000))

    def test_request_history_delta_matches_canonical_sizing_and_limits(self):
        fingerprint = ('旧"🙂"\n' * 40).strip()
        retained = {'fingerprint':fingerprint,'result':{'action':None,'status':'accepted'}}
        prior = {'red_1':{str(n):retained for n in range(30)},'blue_1':{'0':retained}}
        changed = {**prior,'red_1':{
            **prior['red_1'],
            '0':{**retained,'result':{'action':'新的','status':'applied','number':-0.0}},
            'added':{'fingerprint':'added','result':False},
        }}
        del changed['red_1']['1']
        changes = [changed,{**changed,'blue_1':{}},{}]
        if json_utf8_size(prior) is None:
            return
        previous_size = len(_json(prior).encode('utf-8'))
        history = _HistorySizes()
        self.assertEqual(history.requests(prior,100000),previous_size)
        for rows in changes:
            exact = len(_json(rows).encode('utf-8'))
            self.assertEqual(request_history_size(rows,prior,previous_size,exact),exact)
            self.assertIsNone(request_history_size(rows,prior,previous_size,exact-1))
        for invalid in ({'new':{False:0}},{'new':chr(0xD800)}):
            self.assertIsNone(request_history_size(invalid,prior,previous_size,100000))

        plan = self.plan()
        plan.execution_updates['request_records'] = changed
        usage = transaction_usage(plan)
        exact = enforce_transaction_limits(plan,usage,_prepare=True)
        self.assertEqual(enforce_transaction_limits(plan,usage,_prepare=True,
                                                   _request_history=(prior,history)),exact)
        for name in usage:
            reduced = {**usage,name:usage[name]-1}
            with self.subTest(name=name), self.assertRaisesRegex(ValueError,name):
                enforce_transaction_limits(plan,reduced,_prepare=True,
                                           _request_history=(prior,history))

    def test_malformed_utf8_keeps_legacy_budget_error(self):
        plan = self.plan(chr(0xD800))
        limits = {'allocated_ids':100,'facts':100,'facts_utf8_bytes':1000,'plan_utf8_bytes':1000}
        for candidate in (limits,{**limits,'facts_utf8_bytes':20}):
            with self.subTest(limits=candidate):
                try:
                    enforce_transaction_limits(plan,candidate)
                except (UnicodeError, ValueError) as error:
                    with self.assertRaises(type(error)) as caught:
                        enforce_transaction_limits(plan,candidate,_prepare=True)
                    self.assertEqual(str(caught.exception),str(error))
                else:
                    self.fail('invalid UTF-8 was accepted')
