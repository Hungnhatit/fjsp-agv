"""Mk08 event replan correctness, physical freeze and exported experiment evidence."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))

from main import build_benchmark
from src.simulation.benchmark_rescheduling import run_benchmark_replan
from tools.experiments.run_benchmark_revision import run
from src.reporting.result_export import read_csv
from src.simulation.validation import validate_simulation


class BenchmarkRevisionTests(unittest.TestCase):
    def test_replan_changes_only_physically_mutable_commits(self):
        inst, dyn, net, _ = build_benchmark(50)
        base_sim, baseline, selected, alternatives, errors = run_benchmark_replan(
            inst, dyn, net, policy='reactive', agv_count=2, event_time=50)
        self.assertEqual(errors, [])
        self.assertEqual(len(alternatives), 6)
        self.assertIsNotNone(selected)
        self.assertGreater(len(selected.changes), 0)
        self.assertLess(selected.result.metrics.makespan, baseline.metrics.makespan)
        self.assertEqual(validate_simulation(selected.sim, selected.result), [])
        self.assertEqual(selected.result.metrics.arrival_events, 1)
        self.assertEqual(selected.result.metrics.schedule_changes, len(selected.changes))
        old_ops = {(r.job,r.operation):r for r in baseline.records}
        new_ops = {(r.job,r.operation):r for r in selected.result.records}
        for k in selected.frozen_operations:
            self.assertEqual(old_ops[k], new_ops[k])
        old_trips = {(t.job,t.operation):t for t in baseline.trips}
        new_trips = {(t.job,t.operation):t for t in selected.result.trips}
        for k in selected.frozen_trips:
            self.assertEqual(old_trips[k], new_trips[k])
        # No newly decided operation may travel back before the event time.
        for r in selected.result.records:
            if (r.job, r.operation) not in selected.frozen_operations:
                self.assertGreaterEqual(r.start, 50 - 1e-6)
        self.assertTrue(any('in transit' in x
                            for x in selected.state['agv_positions'].values()))

    def test_original_baseline_is_available_as_fallback(self):
        inst, dyn, net, _ = build_benchmark(50)
        sim, baseline, selected, alternatives, errors = run_benchmark_replan(
            inst, dyn, net, policy='fixed', agv_count=4)
        self.assertEqual(validate_simulation(sim, baseline), [])
        self.assertEqual(len(alternatives), 6)
        self.assertFalse(errors)
        self.assertIsNone(selected)  # No strictly improving bounded candidate.

    def test_delivered_material_cannot_move_at_early_event(self):
        inst, dyn, net, _ = build_benchmark(25)
        _, baseline, _, alternatives, errors = run_benchmark_replan(
            inst, dyn, net, policy='reactive', agv_count=2, event_time=25)
        self.assertFalse(errors)
        self.assertGreater(alternatives[0].state['delivered_mutable'], 0)
        prior_trips = {(t.job,t.operation): t for t in baseline.trips}
        prior_ops = {(r.job,r.operation): r for r in baseline.records}
        for candidate in alternatives:
            new_trips = {(t.job,t.operation): t for t in candidate.result.trips}
            new_ops = {(r.job,r.operation): r for r in candidate.result.records}
            for task, trip in prior_trips.items():
                if trip.loaded_end <= 25 and trip.empty_start < 25:
                    self.assertEqual(trip, new_trips[task])
                    self.assertEqual(prior_ops[task].machine, new_ops[task].machine)
            for op in candidate.result.records:
                if (op.job,op.operation) not in candidate.frozen_operations:
                    self.assertGreaterEqual(op.start, 25 - 1e-6)

    def test_experiment_exported_and_sensitivity_is_reproducible(self):
        with tempfile.TemporaryDirectory() as tmp:
            outcome = run(Path(tmp), fleets=(2,), policies=('reactive',),
                          arrival_time=50, with_sensitivity=True, with_excel=False)
            folder = outcome['source']
            for filename in ('replan_comparison.csv', 'replan_candidates.csv',
                             'replan_changes.csv','replan_operations.csv',
                             'replan_agv_trips.csv','replan_edge_traffic.csv',
                             'event_state.csv','sensitivity.csv','replan_validation.csv'):
                self.assertTrue((folder/filename).exists(), filename)
            self.assertEqual(len(read_csv(folder/'sensitivity.csv')), 6)
            self.assertEqual(len(read_csv(folder/'replan_candidates.csv')), 7)
            changes = read_csv(folder/'replan_changes.csv')
            self.assertTrue(len(changes) > 0)
            self.assertTrue(all(float(r['before_start']) >= 50 for r in changes))
            self.assertEqual({r['status'] for r in read_csv(folder/'sensitivity.csv')}, {'PASS'})


if __name__ == '__main__':
    unittest.main()
