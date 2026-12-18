"""Tests for deterministic CSV -> physical timeline -> visualizer integration.

No pygame installation or graphical display is needed for these tests.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.visualization.pygame_replay_data import load_scenario, available, EPS


class TestPygameReplay(unittest.TestCase):
    def test_all_available_scenarios_are_consistent(self):
        options = available(ROOT)
        self.assertGreaterEqual(len(options), 7)
        for options_tuple in options:
            with self.subTest(scenario=options_tuple):
                scene = load_scenario(ROOT, *options_tuple)
                self.assertEqual(scene.validate(), [])
                self.assertGreater(scene.makespan, 0)
                self.assertGreater(len(scene.segments), 0)
                self.assertGreater(len(scene.trips), 0)
                if scene.declared_makespan is not None:
                    self.assertAlmostEqual(scene.declared_makespan, scene.makespan, delta=.001)
                if scene.declared_tardiness is not None:
                    self.assertAlmostEqual(scene.tardiness, scene.declared_tardiness, delta=.01)

    def test_small_wait_times_trace_to_actual_intervals(self):
        sc = load_scenario(ROOT, 'small', 'reactive', 2, 'baseline')
        self.assertEqual(len(sc.operations), 6)
        self.assertEqual(len(sc.trips), 6)
        self.assertAlmostEqual(sc.queue_wait, 5.)
        self.assertAlmostEqual(sc.edge_wait, 6.)
        self.assertEqual(sc.delayed_entries, 3)
        self.assertEqual(len(sc.active_edge_wait(1)), 1)  # AGV2 waits at LU
        self.assertEqual(sc.active_edge_wait(1)[0].agv, 2)
        self.assertEqual(len(sc.active_queue_wait(1)), 1)  # J3 waits for AGV1
        self.assertEqual(sc.active_queue_wait(1)[0].job, 3)
        self.assertAlmostEqual(sc.wait_elapsed(1., 'queue'), 1.)
        self.assertAlmostEqual(sc.wait_elapsed(1., 'edge'), 1.)
        self.assertAlmostEqual(sc.wait_elapsed(100., 'edge'), sc.edge_wait)

    def test_small_agv_position_at_dynamic_arrival(self):
        sc = load_scenario(ROOT, 'small','reactive',2,'baseline')
        self.assertEqual(sc.jobs_released(3.99), 3)
        self.assertEqual(sc.jobs_released(4), 4)
        self.assertEqual(sc.position_at(1,4)[1], 'M0')
        self.assertEqual(sc.position_at(2,4)[1], 'M0')
        self.assertEqual(sc.position_at(1,1)[0], 'moving')
        self.assertEqual(sc.position_at(1,1)[2].movement, 'loaded')
        self.assertAlmostEqual(sc.position_at(1,1)[3], .5)
        self.assertEqual(sc.position_at(1,20)[1], 'M1')

    def test_reference_small_makespan_and_tardiness(self):
        sc = load_scenario(ROOT,'small','reactive',2,'baseline')
        self.assertAlmostEqual(sc.makespan,19.)
        self.assertAlmostEqual(sc.tardiness,12.)
        self.assertEqual(sc.done_jobs(10), 0)
        self.assertEqual(sc.done_jobs(19), 4)

    def test_replanned_small_replays_same_recorded_schedule(self):
        baseline = load_scenario(ROOT,'small','reactive',2,'baseline')
        replanned = load_scenario(ROOT,'small','reactive',2,'rescheduled')
        before={(o.job,o.index,o.machine,o.start,o.end) for o in baseline.operations}
        after={(o.job,o.index,o.machine,o.start,o.end) for o in replanned.operations}
        self.assertEqual(before,after)

    def test_benchmark_replan_has_real_changes(self):
        before=load_scenario(ROOT,'benchmark','reactive',2,'baseline')
        after=load_scenario(ROOT,'benchmark','reactive',2,'rescheduled')
        self.assertEqual(len(before.operations),235)
        self.assertEqual(len(after.operations),235)
        self.assertAlmostEqual(before.makespan,997.666667,delta=.001)
        self.assertAlmostEqual(after.makespan,962.333333,delta=.001)
        self.assertNotEqual(
            [(o.machine,o.start) for o in before.operations],
            [(o.machine,o.start) for o in after.operations])


if __name__=='__main__':
    unittest.main()
