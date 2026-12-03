"""Indexes over the engine's copy-on-write feedback ledgers."""
from bisect import bisect_left, bisect_right


class _TickIndex:
    def __init__(self, rows):
        self.groups={}
        for tick,row in rows:
            self.groups.setdefault(tick,[]).append(row)
        self.ticks=sorted(self.groups)

    def between(self,since,now):
        if now<=since:return ()
        if now==since+1:return self.groups.get(now,())
        first=bisect_right(self.ticks,since)
        last=bisect_right(self.ticks,now)
        return [row for tick in self.ticks[first:last] for row in self.groups[tick]]


class _FeedbackIndex:
    """Reuse only exact, validated ledgers owned by one L2 world."""

    def __init__(self):
        self._rounds=None
        self._requests={}
        self._outcomes={}

    def _round_index(self,history):
        old=self._rounds
        if old is None or old[0] is not history:
            old=self._rounds=(history,_TickIndex((tick,name) for name,tick in history.items()))
        return old[1]

    def append_round(self, history, parent, round_id, tick):
        old = self._rounds
        if old is None or old[0] is not parent:
            return
        index = old[1]
        if index.ticks and tick < index.ticks[-1]:
            return
        if tick not in index.groups:
            index.ticks.append(tick)
            index.groups[tick] = []
        index.groups[tick].append(round_id)
        self._rounds = history,index

    def previous(self,history,now,exclude=None):
        rounds=self._round_index(history)
        index=bisect_left(rounds.ticks,now)-1
        if index>=0 and exclude is not None and rounds.groups[rounds.ticks[index]]==[exclude]:
            index-=1
        return now if index<0 else rounds.ticks[index]

    def round_ids(self,history,tick):
        return self._round_index(history).groups.get(tick,())

    def requests(self,pid,rows,since,now):
        if not rows or since>=now:return ()
        old=self._requests.get(pid)
        if old is None or old[0] is not rows:
            values=((key,entry['result']) for key,entry in rows.items())
            index=_TickIndex((result['processed_tick'],(key,result)) for key,result in values
                             if result['processed_tick'] is not None)
            old=self._requests[pid]=(rows,index)
        return old[1].between(since,now)

    def outcomes(self,pid,rows,since,now):
        if not rows or since>=now:return ()
        old=self._outcomes.get(pid)
        if old is None or old[0] is not rows:
            index=_TickIndex((value['at_tick'],(position,value)) for position,value in enumerate(rows))
            old=self._outcomes[pid]=(rows,index)
        return old[1].between(since,now)
