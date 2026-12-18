"""Small rolling-horizon rescheduling verification, including changed schedules."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))

from main import build_small
from src.simulation.event_rescheduling import run_rescheduling
from src.simulation.validation import validate_simulation
from tools.experiments.run_small_rescheduling import run as export_replanning


class EventReschedulingTests(unittest.TestCase):
    def test_original_reoptimization_is_feasible_and_does_not_force_an_improvement(self):
        instance, new_job, network, _ = build_small()
        simulator, baseline, selected, candidates = run_rescheduling(instance, new_job, network)
        self.assertEqual(len(candidates), 4)
        self.assertEqual(selected.order, 'J2 first')
        self.assertEqual(selected.j4_machine, 0)
        self.assertEqual(selected.result.metrics.makespan, 19)
        self.assertEqual(selected.result.metrics.total_tardiness, 12)
        self.assertEqual(len(selected.changes), 0)
        self.assertEqual(selected.result.metrics.schedule_changes, 0)
        self.assertFalse(validate_simulation(selected.simulator, selected.result))
        self.assertEqual(selected.frozen_operations, [(1,1),(3,1)])
        self.assertEqual(selected.frozen_trips, [(1,1),(2,1),(3,1)])
        self.assertEqual(len([e for e in selected.result.event_log if e.get('event')=='rescheduling_evaluation']), 1)

    def test_controlled_scenario_genuinely_changes_committed_processing(self):
        instance, new_job, network, _ = build_small()
        instance.jobs[1].due_date = 100.0
        new_job.due_date = 11.0
        simulator, baseline, selected, candidates = run_rescheduling(instance, new_job, network)
        self.assertEqual(baseline.metrics.total_tardiness, 10)
        self.assertEqual(selected.result.metrics.total_tardiness, 9)
        self.assertEqual(baseline.metrics.makespan, selected.result.metrics.makespan)
        self.assertEqual(selected.order, 'J4 first')
        self.assertEqual(selected.result.metrics.schedule_changes, 1)
        self.assertEqual([(x['job'],x['operation'],x['before_start'],x['after_start'])
                          for x in selected.changes], [(2, 1, 7.0, 15.0)])
        self.assertFalse(validate_simulation(selected.simulator, selected.result))
        old_locked = [(r.job,r.operation,r.start,r.end) for r in baseline.records if (r.job,r.operation) in selected.frozen_operations]
        new_locked = [(r.job,r.operation,r.start,r.end) for r in selected.result.records if (r.job,r.operation) in selected.frozen_operations]
        self.assertEqual(sorted(old_locked),sorted(new_locked))

    def test_workbook_export_and_plot_files(self):
        with tempfile.TemporaryDirectory() as dirname:
            outcome = export_replanning(Path(dirname))
            self.assertTrue(outcome['workbook'].exists())
            self.assertTrue((Path(dirname)/'small/figures/06_rescheduling_original.png').exists())
            self.assertTrue((Path(dirname)/'small/figures/07_rescheduling_controlled_test.png').exists())
            from openpyxl import load_workbook
            wb = load_workbook(outcome['workbook'], read_only=True)
            self.assertEqual(wb.sheetnames,
                             ['Summary','Candidates','Operations','AGV_Trips','Edge_Traffic',
                              'State_t4','Validation','Controlled_Test'])
            wb.close()


if __name__ == '__main__':
    unittest.main()
