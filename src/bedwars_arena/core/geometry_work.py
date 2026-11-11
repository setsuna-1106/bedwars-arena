"""Deterministic, scoped geometry work accounting for L2 world ticks."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar

from .time import integer


_current=ContextVar('bedwars_geometry_work',default=None)


class GeometryWork:
    def __init__(self,limit,revision=1,shareable=False,extra_limit=None):
        self.limit=integer(limit,'geometry work limit')
        self.revision=integer(revision,'geometry accounting revision',1)
        if self.revision not in (1,2,3):raise ValueError('Unsupported geometry accounting revision')
        self.shareable=shareable
        self.extra_limit=None if extra_limit is None else integer(extra_limit,'reconstruction work limit')
        self.total=0;self.budgeted_total=0;self.extra_total=0;self.counts=Counter()

    def add(self,kind,count=1):
        self.total+=count;self.budgeted_total+=count;self.counts[kind]+=count
        if self.budgeted_total>self.limit:raise ValueError('L2 geometry work budget exceeded')

    def add_extra(self,kind,count=1):
        self.total+=count;self.extra_total+=count;self.counts[kind]+=count
        if self.extra_total>self.extra_limit:raise ValueError('L2 reconstruction history work budget exceeded')

    def report(self):
        result={'total':self.total,'counts':dict(self.counts),'limit':self.limit}
        if self.extra_limit is not None:
            result.update({'scope':'sealed_reconstruction','geometry_total':self.budgeted_total,
                           'history_total':self.extra_total,'history_limit':self.extra_limit})
        return result


@contextmanager
def geometry_work(limit,*,revision=1,shareable=False,join_current=False,extra_limit=None):
    active=_current.get()
    if join_current and active is not None and active.shareable:
        if active.limit!=limit or active.revision!=revision or active.extra_limit is not None or extra_limit is not None:
            raise ValueError('Mismatched geometry accounting scope')
        yield active
        return
    meter=GeometryWork(limit,revision,shareable,extra_limit);token=_current.set(meter)
    try:yield meter
    finally:_current.reset(token)


def charge(kind,count=1,*,since=1):
    meter=_current.get()
    if meter is not None and meter.revision>=since:
        (meter.add_extra if meter.extra_limit is not None and since>=3 else meter.add)(kind,count)


def counted(values,kind,*,since=1):
    meter=_current.get()
    if meter is None or meter.revision<since:return iter(values)
    add=meter.add_extra if meter.extra_limit is not None and since>=3 else meter.add
    def iterate():
        for value in values:
            add(kind)
            yield value
    return iterate()
