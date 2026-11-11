"""Recoverable Runner accounting for bounded L2 input by seat and round."""
import json

from bedwars_arena.core.l2_capacity import _packet_bytes


class InputAggregateLimit(ValueError):
    """A recorded input would exceed its seat or round capacity."""


class InputQuotaProvenanceMissing(ValueError):
    """A standalone snapshot does not contain the original round input log."""


class L2InputQuota:
    """Derive prior primary/fallback usage from immutable recorded rounds."""
    def __init__(self,limits,roster):
        self.limits=limits['input_aggregate_limits'];self.capture=limits['input_capture_utf8_bytes']
        self.roster=tuple(roster);self.rounds={};self.extra={}

    def add_round(self,row):
        if not isinstance(row,dict) or not isinstance(row.get('round_id'),str):
            raise ValueError('Invalid L2 input quota round')
        name=row['round_id']
        if name in self.rounds:raise ValueError('Duplicate L2 input quota round')
        self.rounds[name]=row

    def _size(self,encoded):
        size=_packet_bytes(encoded)
        if size is None:return self.capture
        if size>self.capture:raise ValueError('Recorded L2 input exceeds its capture bound')
        return size

    @staticmethod
    def _packet(encoded):
        if not isinstance(encoded,dict) or not isinstance(encoded.get('json'),str):return None
        try:
            value=json.loads(encoded['json'])
            return value if isinstance(value,dict) else None
        except (ValueError,TypeError,RecursionError):return None

    def _base(self,player_id,round_id):
        row=self.rounds.get(round_id)
        if row is None:
            raise InputQuotaProvenanceMissing('L2 round input provenance unavailable; restore a complete Runner checkpoint')
        found=unknown=0;total=0
        for encoded in row['batch']:
            packet=self._packet(encoded)
            if packet is None or not isinstance(packet.get('player_id'),str):
                unknown+=1;continue
            if packet['player_id']==player_id:
                found+=1;total+=self._size(encoded)
        if found>1:raise ValueError('Duplicate player in L2 input quota round')
        fallback=0
        for entry in row['replacements']:
            if entry.get('player_id')==player_id:
                fallback+=1;total+=self._size(entry['packet'])
        if fallback>1:raise ValueError('Duplicate fallback in L2 input quota round')
        # An unserializable primary has no recoverable seat identity. Charge
        # both possible captured packets to any otherwise unidentified seat.
        if not found and unknown:total=2*self.capture
        if total>2*self.capture:raise ValueError('Invalid L2 primary input quota usage')
        return total

    def charge(self,player_id,round_id,encoded):
        if player_id not in self.roster:raise ValueError('Unknown L2 input quota player')
        size=self._size(encoded);key=(player_id,round_id)
        used=self._base(player_id,round_id)+self.extra.get(key,0)
        if used+size>self.limits['player_round_utf8_bytes']:
            raise InputAggregateLimit('L2 player-round input utf8_bytes budget exceeded')
        total=sum(self._base(pid,round_id)+self.extra.get((pid,round_id),0) for pid in self.roster)
        if total+size>self.limits['round_utf8_bytes']:
            raise InputAggregateLimit('L2 round input utf8_bytes budget exceeded')
        self.extra[key]=self.extra.get(key,0)+size
