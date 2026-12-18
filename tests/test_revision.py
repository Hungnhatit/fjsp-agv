"""Small worked example and Mk08 research-baseline regression tests."""
import copy
import csv
import json
import tempfile
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from main import build_small, build_benchmark
from src.data.benchmark_io import parse_fjsp_txt
from src.simulation.simulation import DynamicSimulator
from src.routing.transport import TransportNetwork
from src.simulation.validation import validate_simulation


class RevisionTests(unittest.TestCase):
    def simulate_small(self, policy="reactive"):
        inst, new_job, net, _ = build_small()
        sim = DynamicSimulator(inst, policy, agv_count=2,
                               dynamic_job=new_job, dynamic_time=4., network=net)
        return sim, sim.run()

    def test_tiny_expected_metrics(self):
        sim, result = self.simulate_small()
        self.assertEqual(validate_simulation(sim, result), [])
        m = result.metrics
        self.assertAlmostEqual(m.makespan, 19)
        self.assertAlmostEqual(m.total_tardiness, 12)
        self.assertAlmostEqual(m.transport_queue_wait, 5)
        self.assertAlmostEqual(m.edge_wait, 6)
        self.assertEqual(m.conflicts, 3)
        self.assertEqual(m.arrival_events, 1)
        self.assertEqual(m.schedule_changes, 0)

    def test_all_policies_share_hard_constraints(self):
        for policy in ("fixed", "reactive", "traffic_aware"):
            with self.subTest(policy=policy):
                sim, result = self.simulate_small(policy)
                self.assertEqual(validate_simulation(sim, result), [])

    def test_dynamic_arrival_reports_actual_processing_state(self):
        sim, result = self.simulate_small()
        arrival = next(e for e in result.event_log if e["event"] == "dynamic_arrival")
        self.assertEqual(arrival["time"], 4.)
        self.assertEqual(arrival["physically_processing_jobs"], [1])
        self.assertIn(2, arrival["committed_not_yet_processing_jobs"])
        self.assertIn(3, arrival["committed_not_yet_processing_jobs"])
        self.assertEqual(arrival["freeze_rule"],
                         "All committed operations and reservations stay unchanged")

    def test_metric_validation_detects_tampering(self):
        sim, result = self.simulate_small()
        result.metrics.edge_wait += 1
        errors = validate_simulation(sim, result)
        self.assertTrue(any("edge wait metric" in e for e in errors))

    def test_validation_detects_missing_required_transport(self):
        from main import build_small
        inst, dyn, net, cfg = build_small()
        sim = DynamicSimulator(inst, "reactive", agv_count=2,
                               dynamic_job=dyn, dynamic_time=4., network=net)
        result = sim.run()
        self.assertEqual(validate_simulation(sim, result), [])
        result.trips.pop()
        errors = validate_simulation(sim, result)
        self.assertTrue(any("missing required AGV trip" in e for e in errors))

    def test_bidirectional_edge_reservation(self):
        net = TransportNetwork([("A", "B", 2.0)], distance_scale=1.)
        a = net.reserve_path(["A", "B"], 0, 1, 1., "reactive")
        b = net.reserve_path(["B", "A"], 0, 2, 1., "reactive")
        self.assertEqual(a[1], 2.)
        self.assertEqual(b[1], 4.)
        self.assertEqual(b[3], 1)
        self.assertEqual(b[4], 2.)

    def test_mk08_source_and_conversion(self):
        original = (ROOT / "data/brandimarte_mk08.txt").read_text()
        parsed = parse_fjsp_txt(original)
        exported = json.loads((ROOT / "data/brandimarte_mk08.json").read_text())
        self.assertEqual(parsed, exported)
        self.assertEqual((len(parsed["jobs"]), parsed["machines"]), (20, 10))
        self.assertEqual(sum(map(len, parsed["jobs"])), 225)
        # The primary benchmark is published Mk08, not a repeated Mk01 stress set.
        self.assertTrue(all(0 <= x["machine"] < 10 for j in parsed["jobs"]
                            for op in j for x in op))

    def test_mk08_dynamic_traffic_run(self):
        inst, new_job, net, cfg = build_benchmark(50.)
        self.assertEqual(new_job.job_id, 21)
        self.assertEqual(len(new_job.operations), len(inst.jobs[0].operations))
        sim = DynamicSimulator(inst, "traffic_aware", agv_count=2,
                               dynamic_job=new_job, dynamic_time=50., network=net)
        result = sim.run()
        self.assertEqual(validate_simulation(sim, result), [])
        self.assertEqual(len(result.records), 235)
        self.assertEqual(result.metrics.arrival_events, 1)
        self.assertGreater(result.metrics.makespan, 0)

    def test_small_simulation_csv_export(self):
        # Running the small example must export job-level and policy totals.
        from main import run_case
        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir)
            run_case("small", out)
            csv_file = out / "simulation_results.csv"
            self.assertTrue(csv_file.exists())
            with csv_file.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))

            self.assertEqual(len(rows), 15)  # 3 policies x (4 jobs + TOTAL)
            for policy in ("fixed", "reactive", "traffic_aware"):
                selected = [row for row in rows if row["policy"] == policy]
                jobs = [row for row in selected if row["row_type"] == "JOB"]
                totals = [row for row in selected if row["row_type"] == "TOTAL"]
                self.assertEqual(len(jobs), 4)
                self.assertEqual(len(totals), 1)
                self.assertEqual({r["job"]: float(r["completion_time"]) for r in jobs},
                                 {"J1": 15, "J2": 11, "J3": 19, "J4": 16})
                self.assertEqual({r["job"]: float(r["tardiness"]) for r in jobs},
                                 {"J1": 0, "J2": 3, "J3": 5, "J4": 4})
                total = totals[0]
                self.assertEqual(float(total["total_tardiness"]), 12)
                self.assertEqual(float(total["makespan"]), 19)
                self.assertEqual(float(total["request_queue_wait"]), 5)
                self.assertEqual(float(total["edge_wait"]), 6)
                self.assertEqual(int(total["delayed_edge_entries"]), 3)
                self.assertEqual(total["validation_status"], "PASS")

    def test_static_solver_when_available(self):
        from src.algorithms.fjsp_solver import cp_model, solve_static_fjsp
        if cp_model is None:
            self.skipTest("Optional dependency OR-Tools not installed")
        instance, _, _, _ = build_small()
        result = solve_static_fjsp(instance, time_limit=10.)
        self.assertIn(result.status, ("OPTIMAL", "FEASIBLE"))
        from src.core.fjsp_core import validate_schedule
        self.assertEqual(validate_schedule(instance, result.schedule), [])


if __name__ == "__main__":
    unittest.main()
