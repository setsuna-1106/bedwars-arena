"""Team-scoped opaque references, updated only from current team visibility."""
from copy import deepcopy
import re

from bedwars_arena.core.time import integer
from bedwars_arena.core.l2_capacity import _bytes
from bedwars_arena.core.geometry_work import counted

_ID = re.compile(r'i[0-9a-f]{16}')


class PublicReferenceState:
    def __init__(self,definitions,state,data=None):
        self._teams = tuple(team['team_id'] for team in definitions.map.data['teams'])
        if data is None:
            data = {'schema_version':1,'teams':{team:{'next':1,'instances':{}} for team in self._teams}}
        if not isinstance(data,dict) or set(data) != {'schema_version','teams'} or type(data['schema_version']) is not int or data['schema_version'] != 1:
            raise ValueError('Invalid public reference state')
        if not isinstance(data['teams'],dict) or set(data['teams']) != set(self._teams):
            raise ValueError('Public reference teams mismatch')
        next_id = state['execution']['next_id']
        limit = state['execution_limits']['public_references_per_team']
        for team,entry in data['teams'].items():
            if not isinstance(entry,dict) or set(entry) != {'next','instances'} or not isinstance(entry['instances'],dict):
                raise ValueError('Invalid public reference team')
            integer(entry['next'],'reference counter',1)
            if len(entry['instances']) > limit or entry['next'] != len(entry['instances']) + 1:
                raise ValueError('Public reference limit or counter invalid')
            limits=state['execution_limits']
            if limits['schema_version']>=3 and _bytes(entry)>limits['public_reference_bytes_per_team']:
                raise ValueError('Public reference utf8_bytes capacity exceeded')
            expected = {f'{team}-r{index:016x}' for index in
                        counted(range(1,entry['next']),'reference_sequence_expected',since=2)}
            if set(counted(entry['instances'].values(),'reference_sequence_values',since=2)) != expected:
                raise ValueError('Invalid public reference sequence')
            for instance in counted(entry['instances'],'reference_validations',since=2):
                if not isinstance(instance,str) or not _ID.fullmatch(instance) or int(instance[1:],16) >= next_id:
                    raise ValueError('Public reference uses unallocated instance')
        self._data = deepcopy(data)

    @property
    def data(self): return deepcopy(self._data)

    def update(self,visibility):
        updated = deepcopy(self._data)
        limit = visibility.state['execution_limits']['public_references_per_team']
        for team in self._teams:
            row = updated['teams'][team]
            for instance in counted(visibility.dynamic_instances(team),'public_reference_candidates'):
                if instance in row['instances']: continue
                if len(row['instances']) >= limit: raise ValueError('Public reference capacity exceeded')
                row['instances'][instance] = f"{team}-r{row['next']:016x}"
                row['next'] += 1
        return PublicReferenceState(visibility.definitions,visibility.state,updated)

    def reference(self,team_id,instance_id):
        if team_id not in self._teams: raise ValueError('Unknown reference team')
        return self._data['teams'][team_id]['instances'].get(instance_id)

    def _find_instance(self,team_id,reference):
        if team_id not in self._teams: raise ValueError('Unknown reference team')
        for instance,public in counted(self._data['teams'][team_id]['instances'].items(),
                                       'reference_lookup_candidates',since=2):
            if public == reference:return instance
        return None

    def resolve(self,team_id,reference,currently_visible_ids):
        """Hidden, stale, foreign and unknown references have the same result."""
        if team_id not in self._teams: raise ValueError('Unknown reference team')
        for instance,public in counted(self._data['teams'][team_id]['instances'].items(),
                                       'reference_lookup_candidates',since=2):
            if public == reference and instance in currently_visible_ids:
                return instance
        return None
