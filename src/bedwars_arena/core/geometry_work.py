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
        self.budgeted_total=0;self.extra_total=0;self.counts=Counter()
        self.zero_charges=Counter()

    @property
    def total(self):
        return self.budgeted_total+self.extra_total

    def add(self,kind,count=1):
        self.budgeted_total+=count;self.counts[kind]+=count
        if self.budgeted_total>self.limit:raise ValueError('L2 geometry work budget exceeded')

    def add_extra(self,kind,count=1):
        self.extra_total+=count;self.counts[kind]+=count
        if self.extra_total>self.extra_limit:raise ValueError('L2 reconstruction history work budget exceeded')

    def report(self):
        result={'total':self.total,'counts':dict(self.counts),'limit':self.limit}
        if self.extra_limit is not None:
            result.update({'scope':'sealed_reconstruction','geometry_total':self.budgeted_total,
                           'history_total':self.extra_total,'history_limit':self.extra_limit})
        return result


_standard_add = GeometryWork.add
_standard_add_extra = GeometryWork.add_extra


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


@contextmanager
def unmetered_geometry():
    token = _current.set(None)
    try:
        yield
    finally:
        _current.reset(token)


def charge(kind,count=1,*,since=1):
    meter=_current.get()
    if meter is not None and meter.revision>=since:
        if count==0:meter.zero_charges[kind]+=1
        (meter.add_extra if meter.extra_limit is not None and since>=3 else meter.add)(kind,count)


def charge_visits(kind,count,*,since=1):
    """Account for cached unit visits up to the same first over-budget item."""
    meter=_current.get()
    if meter is not None and count and meter.revision>=since:
        if meter.extra_limit is not None and since>=3:
            remaining=meter.extra_limit-meter.extra_total
            meter.add_extra(kind,count if count<=remaining else min(count,max(1,remaining+1)))
        else:
            remaining=meter.limit-meter.budgeted_total
            meter.add(kind,count if count<=remaining else min(count,max(1,remaining+1)))


def geometry_budget_allows(count,*,since=1):
    """Check whether a bounded batch would fit before running it."""
    meter=_current.get()
    if meter is None or meter.revision<since:return True
    if meter.extra_limit is not None and since>=3:return count<=meter.extra_limit-meter.extra_total
    return count<=meter.limit-meter.budgeted_total


def try_charge_nonzero_series(charges, *, since=1):
    """Charge positive visits together if the entire sequence can finish."""
    meter=_current.get()
    if meter is None or meter.revision<since:
        return True
    extra=meter.extra_limit is not None and since>=3
    add=meter.add_extra if extra else meter.add
    if getattr(add,'__func__',None) is not (_standard_add_extra if extra else _standard_add):
        return False
    total=sum(count for _,count in charges)
    if extra:
        if total>meter.extra_limit-meter.extra_total:return False
        meter.extra_total+=total
    else:
        if total>meter.limit-meter.budgeted_total:return False
        meter.budgeted_total+=total
    for kind,count in charges:
        if count:meter.counts[kind]+=count
    return True


def geometry_snapshot():
    """Mark the start of repeatable work charged to the geometry pool."""
    meter=_current.get()
    return None if meter is None else (meter,dict.copy(meter.counts),dict.copy(meter.zero_charges),meter.extra_total)


def geometry_delta(snapshot,*,omit=()):
    if snapshot is None:return None
    meter,before,zeros,before_extra=snapshot
    extra=meter.extra_total-before_extra
    # The total alone cannot assign omitted counts to either budget.
    if extra and omit:return None
    zero_changes={key for key,value in meter.zero_charges.items() if value!=zeros.get(key,0)}
    counts={}
    prior=before.get
    for key,value in meter.counts.items():
        old=prior(key)
        if (old!=value or key in zero_changes) and key not in omit:
            counts[key]=value if old is None else value-old
    return meter,counts,extra


def replay_geometry(delta,*,allow_new_scope=False):
    """Account for cached work in its original scope, or let the caller repeat it."""
    meter=_current.get()
    if meter is None:return True
    if delta is None:return False
    source,counts,extra=delta
    if source is not meter and (not allow_new_scope or source.revision!=meter.revision or
                                source.extra_limit is not None or meter.extra_limit is not None):
        return False
    total=sum(counts.values())
    geometry=total-extra
    if geometry>meter.limit-meter.budgeted_total:return False
    if extra and (meter.extra_limit is None or extra>meter.extra_limit-meter.extra_total):return False
    meter.budgeted_total+=geometry;meter.extra_total+=extra;meter.counts.update(counts)
    for key,value in counts.items():
        if value==0:meter.zero_charges[key]+=1
    return True


def counted(values,kind,*,since=1):
    meter=_current.get()
    if meter is None or meter.revision<since:return iter(values)
    add=meter.add_extra if meter.extra_limit is not None and since>=3 else meter.add
    def iterate():
        for value in values:
            add(kind)
            yield value
    return iterate()
