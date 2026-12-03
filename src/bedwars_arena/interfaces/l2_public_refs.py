"""Team-scoped opaque references, updated only from current team visibility."""
from copy import deepcopy
from dataclasses import dataclass
import re

from bedwars_arena.core.time import integer
from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.geometry_work import charge_visits, counted

_ID = re.compile(r'i[0-9a-f]{16}')


@dataclass(frozen=True, slots=True)
class _ReferenceRow:
    highest_id: int
    size: int | None
    lookup: dict


class PublicReferenceState:
    def __init__(self,definitions,state,data=None):
        self._definitions=definitions
        self._teams = tuple(team['team_id'] for team in definitions.map.data['teams'])
        if data is None:
            data = {'schema_version':1,'teams':{team:{'next':1,'instances':{}} for team in self._teams}}
        if not isinstance(data,dict) or set(data) != {'schema_version','teams'} or type(data['schema_version']) is not int or data['schema_version'] != 1:
            raise ValueError('Invalid public reference state')
        if not isinstance(data['teams'],dict) or set(data['teams']) != set(self._teams):
            raise ValueError('Public reference teams mismatch')
        rows=self._validate(state,data['teams'],{})
        self._rows=rows if type(data) is dict and type(data['teams']) is dict else {}
        self._data = deepcopy(data)

    @staticmethod
    def _validate(state,rows,previous):
        next_id = state['execution']['next_id']
        limits=state['execution_limits']
        limit=limits['public_references_per_team']
        result={}
        for team,entry in rows.items():
            if not isinstance(entry,dict) or set(entry) != {'next','instances'} or not isinstance(entry['instances'],dict):
                raise ValueError('Invalid public reference team')
            integer(entry['next'],'reference counter',1)
            instances=entry['instances']; count=len(instances)
            if count > limit or entry['next'] != count+1:
                raise ValueError('Public reference limit or counter invalid')
            proof=previous.get(team)
            size=None if proof is None else proof.size
            if limits['schema_version']>=3 and size is None:size=_bytes(entry)
            if limits['schema_version']>=3 and size>limits['public_reference_bytes_per_team']:
                raise ValueError('Public reference utf8_bytes capacity exceeded')
            if proof is not None and proof.highest_id<next_id:
                charge_visits('reference_sequence_expected',count,since=2)
                charge_visits('reference_sequence_values',count,since=2)
                charge_visits('reference_validations',count,since=2)
                result[team]=proof if size==proof.size else _ReferenceRow(proof.highest_id,size,proof.lookup)
                continue
            expected = {f'{team}-r{index:016x}' for index in
                        counted(range(1,entry['next']),'reference_sequence_expected',since=2)}
            if set(counted(instances.values(),'reference_sequence_values',since=2)) != expected:
                raise ValueError('Invalid public reference sequence')
            highest=0; lookup={}
            plain=type(team) is str and type(entry) is dict and type(instances) is dict
            for visits,instance in enumerate(counted(instances,'reference_validations',since=2),1):
                if not isinstance(instance,str) or not _ID.fullmatch(instance) or int(instance[1:],16) >= next_id:
                    raise ValueError('Public reference uses unallocated instance')
                public=instances[instance]
                if type(instance) is not str or type(public) is not str:plain=False
                if plain:
                    highest=max(highest,int(instance[1:],16))
                    lookup[public]=(instance,visits)
            if plain:result[team]=_ReferenceRow(highest,size,lookup)
        return result

    def _checked(self,state):
        """Account for a prior validation of the same owned rows at a new boundary."""
        self._validate(state,self._data['teams'],self._rows)
        return self

    @property
    def data(self): return deepcopy(self._data)

    def update(self,visibility):
        teams=self._data['teams']; updated=teams.copy(); proven=self._rows.copy()
        limit = visibility.state['execution_limits']['public_references_per_team']
        for team in self._teams:
            row=teams[team]
            for instance in counted(visibility.dynamic_instances(team),'public_reference_candidates'):
                if instance in row['instances']: continue
                if len(row['instances']) >= limit: raise ValueError('Public reference capacity exceeded')
                if row is teams[team]:
                    row=updated[team]={'next':row['next'],'instances':row['instances'].copy()}
                    proven.pop(team,None)
                row['instances'][instance] = f"{team}-r{row['next']:016x}"
                row['next'] += 1
        data={'schema_version':1,'teams':updated}
        if visibility.definitions is not self._definitions or len(self._rows)!=len(teams):
            return PublicReferenceState(visibility.definitions,visibility.state,data)
        reference=object.__new__(PublicReferenceState)
        reference._definitions=self._definitions
        reference._teams=self._teams
        reference._rows=self._validate(visibility.state,updated,proven)
        reference._data=data if len(reference._rows)==len(updated) else deepcopy(data)
        return reference

    def reference(self,team_id,instance_id):
        if team_id not in self._teams: raise ValueError('Unknown reference team')
        return self._data['teams'][team_id]['instances'].get(instance_id)

    def _find_instance(self,team_id,reference):
        if team_id not in self._teams: raise ValueError('Unknown reference team')
        instances=self._data['teams'][team_id]['instances']
        proof=self._rows.get(team_id)
        if proof is not None and type(reference) is str:
            found=proof.lookup.get(reference)
            charge_visits('reference_lookup_candidates',len(instances) if found is None else found[1],since=2)
            return None if found is None else found[0]
        for instance,public in counted(instances.items(),
                                       'reference_lookup_candidates',since=2):
            if public == reference:return instance
        return None

    def resolve(self,team_id,reference,currently_visible_ids):
        """Hidden, stale, foreign and unknown references have the same result."""
        if team_id not in self._teams: raise ValueError('Unknown reference team')
        instances=self._data['teams'][team_id]['instances']
        proof=self._rows.get(team_id)
        if proof is not None and type(reference) is str and type(currently_visible_ids) is set:
            found=proof.lookup.get(reference)
            if found is None or found[0] not in currently_visible_ids:
                charge_visits('reference_lookup_candidates',len(instances),since=2)
                return None
            charge_visits('reference_lookup_candidates',found[1],since=2)
            return found[0]
        for instance,public in counted(instances.items(),
                                       'reference_lookup_candidates',since=2):
            if public == reference and instance in currently_visible_ids:
                return instance
        return None
