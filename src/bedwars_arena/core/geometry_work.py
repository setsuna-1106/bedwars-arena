"""Deterministic, scoped geometry work accounting for L2 world ticks."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar

from .time import integer


_current=ContextVar('bedwars_geometry_work',default=None)


class GeometryWork:
    def __init__(self,limit,revision=1,shareable=False):
        self.limit=integer(limit,'geometry work limit')
        self.revision=integer(revision,'geometry accounting revision',1)
        if self.revision not in (1,2):raise ValueError('Unsupported geometry accounting revision')
        self.shareable=shareable
        self.total=0;self.counts=Counter()

    def add(self,kind,count=1):
        self.total+=count;self.counts[kind]+=count
        if self.total>self.limit:raise ValueError('L2 geometry work budget exceeded')

    def report(self):
        return {'total':self.total,'counts':dict(self.counts),'limit':self.limit}


@contextmanager
def geometry_work(limit,*,revision=1,shareable=False,join_current=False):
    active=_current.get()
    if join_current and active is not None and active.shareable:
        if active.limit!=limit or active.revision!=revision:raise ValueError('Mismatched geometry accounting scope')
        yield active
        return
    meter=GeometryWork(limit,revision,shareable);token=_current.set(meter)
    try:yield meter
    finally:_current.reset(token)


def charge(kind,count=1,*,since=1):
    meter=_current.get()
    if meter is not None and meter.revision>=since:meter.add(kind,count)


def counted(values,kind,*,since=1):
    meter=_current.get()
    if meter is None or meter.revision<since:return iter(values)
    def iterate():
        for value in values:
            meter.add(kind)
            yield value
    return iterate()
