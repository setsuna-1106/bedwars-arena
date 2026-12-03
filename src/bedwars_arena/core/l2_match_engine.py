"""L2 phase engine with scheduled and natural outcomes and explicit limits."""
from .geometry_work import try_charge_nonzero_series
from .l2_outcome import game_end, global_beds, natural_outcome
from .l2_s2_building_engine import L2S2BuildingEngine
from .messages import PHASES


class L2MatchEngine(L2S2BuildingEngine):
    """Mechanisms plus scheduled and natural match outcomes."""
    boundary_engine='match-v1'

    def _phase_plan(self,tick,phase):
        if phase==90: return natural_outcome(self._state,self.definitions,tick)
        return super()._phase_plan(tick,phase)

    def _finish_quiet_tail(self,tick,work,budget):
        """Advance the remaining phases when every handler is in its no-op branch."""
        if (type(self) is not L2MatchEngine or not self.__dict__.keys().isdisjoint(_PHASE_HOOKS)
                or any(owner.__dict__.get(name) is not method for owner,name,method in _PHASE_METHODS)):
            return None
        state=self._state
        execution=state['execution']
        previous=self._validation_cache.json_state
        if previous is None or execution['pending_requests'] or execution['pending_intents']:
            return None
        tasks=execution['pending_tasks']
        if tasks is not previous['execution']['pending_tasks'] or tasks and tasks[0]['execute_at']<=tick:
            return None
        players,teams=state['players'],state['teams']
        if (state['result'] is not None or players is not previous['players'] or teams is not previous['teams']
                or any(team['trap_queue'] for team in teams.values())):
            return None
        participating=set()
        for player in players.values():
            life=player['life']
            if life['kind']!='alive' or life['interaction'] is not None:
                return None
            participating.add(player['team_id'])
        if len(participating)<2:
            return None

        # The idle handlers still visit four roster passes in phase 35,
        # five in phase 45 and two in phase 50. Phase 80 visits each team.
        roster_size=len(players)
        if work+11*roster_size+(roster_size+1)*len(teams)>budget:
            return None
        phases=len(PHASES)-PHASES.index(35)
        visits=(('phase_task_scans',phases*len(tasks)),
                ('scheduler_head_checks',phases if tasks else 0),
                ('tnt_task_scans',len(tasks)),('combat_attacker_checks',roster_size))
        if not try_charge_nonzero_series(visits,since=3):
            return None

        # Boundary validation still runs. Its fault must restore the phase
        # immediately preceding 90, as in the ordinary world loop.
        revision=execution['revision']+phases
        rollback={**state,'execution':{**execution,'cursor':{'tick':tick,'phase':80},'revision':revision-1}}
        self._state={**state,'execution':{**execution,'cursor':{'tick':tick,'phase':90},'revision':revision}}
        return rollback

    def _handle_task(self,task):
        if task.kind=='global_bed_destruction': return global_beds(self._state,self.definitions,task)
        if task.kind=='game_end': return game_end(self._state,self.definitions,task)
        return super()._handle_task(task)


# The ordinary loop remains authoritative when a phase hook is customized.
_PHASE_HOOKS = ('_enter_phase','_queue_behind','_phase_plan','_process_gameplay_phase',
                '_scheduled_for','_handle_intents')
_PHASE_METHODS = tuple((owner,name,owner.__dict__.get(name))
                       for owner in L2MatchEngine.__mro__ if owner is not object for name in _PHASE_HOOKS)
