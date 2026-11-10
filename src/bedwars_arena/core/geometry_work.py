"""Deterministic, scoped geometry work accounting for L2 world ticks."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar

from .time import integer


_current=ContextVar('bedwars_geometry_work',default=None)


class GeometryWork:
    def __init__(self,limit):
        self.limit=integer(limit,'geometry work limit')
        self.total=0;self.counts=Counter()

    def add(self,kind,count=1):
        self.total+=count;self.counts[kind]+=count
        if self.total>self.limit:raise ValueError('L2 geometry work budget exceeded')

    def report(self):
        return {'total':self.total,'counts':dict(self.counts),'limit':self.limit}


@contextmanager
def geometry_work(limit):
    meter=GeometryWork(limit);token=_current.set(meter)
    try:yield meter
    finally:_current.reset(token)


def charge(kind,count=1):
    meter=_current.get()
    if meter is not None:meter.add(kind,count)


def counted(values,kind):
    meter=_current.get()
    if meter is None:return iter(values)
    def iterate():
        for value in values:
            meter.add(kind)
            yield value
    return iterate()
