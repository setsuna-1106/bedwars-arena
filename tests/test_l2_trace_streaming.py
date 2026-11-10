"""L2 trace export preserves records, isolation, and atomic failure behavior."""
import json
from pathlib import Path
import tempfile
import unittest

from bedwars_arena.core.l2_definitions import load_l2_definitions
from bedwars_arena.core.l2_match_engine import L2MatchEngine
from bedwars_arena.interfaces.l2_observations import L2MatchBoundary
from bedwars_arena.replay.l2_verify import read_trace, verify_trace
from bedwars_arena.runner.l2_match import L2MatchRunner
from test_l2_life import LIMITS
from test_l2_runner import Policy


class L2TraceStreamingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.definitions=load_l2_definitions()

    def runner(self):
        world=L2MatchEngine.create(self.definitions,seed=137,limits=LIMITS,match_id='trace-stream')
        policies={row['player_id']:Policy() for row in self.definitions.scenario.data['players']}
        runner=L2MatchRunner(L2MatchBoundary(world,episode_limit_ticks=2),policies,
                             soft_timeout_ms=10000,snapshot_interval_ticks=1)
        runner.run()
        return runner

    def test_export_matches_detached_record_and_replays(self):
        runner=self.runner();expected=runner.trace()
        text=json.dumps(expected,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n'
        detached=runner.trace();detached['rounds'][0]['batch'].clear()
        self.assertEqual(runner.trace(),expected)
        with tempfile.TemporaryDirectory(prefix='l2-stream-test-') as directory:
            target=runner.write_trace(Path(directory)/'run')
            self.assertEqual((target/'trace.json').read_text(encoding='utf-8'),text)
            saved=read_trace(target)
            self.assertEqual(saved,expected)
            self.assertEqual(verify_trace(saved,self.definitions)['checked_ticks'],2)

    def test_failed_serialization_leaves_no_partial_export(self):
        runner=self.runner()
        runner.rounds[0]['faults']['unserializable']=object()
        with tempfile.TemporaryDirectory(prefix='l2-stream-failure-') as directory:
            root=Path(directory);target=root/'run'
            with self.assertRaises(TypeError):runner.write_trace(target)
            self.assertFalse(target.exists())
            self.assertEqual(list(root.iterdir()),[])


if __name__=='__main__':unittest.main()
