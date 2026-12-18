"""Regression tests: output is CSV-only; route traces survive normalization."""
from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from main import run_case
from src.reporting.result_export import load_plot_data, read_csv


class CsvExportTests(unittest.TestCase):
    def test_small_csv_log_and_plot_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            rows = run_case("small", out)
            self.assertEqual(len(rows), 3)
            self.assertFalse(list(out.glob("*.json")))
            self.assertTrue((out / "settings.csv").exists())
            ops, trips, events = load_plot_data(out)
            self.assertEqual(len(ops), 6)
            self.assertEqual(len(trips), 6)
            self.assertEqual(len([e for e in events if e["event"] == "dynamic_arrival"]), 1)
            self.assertEqual([e["time"] for e in events if e["event"] == "dynamic_arrival"], ["4"])
            self.assertEqual(max(x["end"] for x in ops), 19)
            segments = read_csv(out / "reactive_2agv_edge_segments.csv")
            waits = read_csv(out / "reactive_2agv_edge_wait_events.csv")
            self.assertEqual(len(waits), 3)
            self.assertAlmostEqual(sum(float(w["duration"]) for w in waits), 6)
            for trip in trips:
                key = (f"J{trip['job']}", f"O{trip['operation']}")
                expected = [s for s in segments if (s["job"], s["operation"]) == key]
                observed = trip["empty_segments"] + trip["loaded_segments"]
                self.assertEqual(len(observed), len(expected))

    def test_benchmark_all_six_policy_traces_are_csv(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            rows = run_case("benchmark", out)
            self.assertEqual(len(rows), 6)
            self.assertFalse(list(out.glob("*.json")))
            self.assertEqual(len(read_csv(out / "per_run.csv")), 6)
            self.assertEqual(len(read_csv(out / "simulation_results.csv")), 6 * (21 + 1))
            self.assertEqual(len(list(out.glob("*_operations.csv"))), 6)
            self.assertEqual(len(list(out.glob("*_trips.csv"))), 6)
            self.assertEqual(len(list(out.glob("*_edge_segments.csv"))), 6)
            self.assertEqual(len(list(out.glob("*_edge_wait_events.csv"))), 6)
            self.assertEqual(len([p for p in out.glob("*_events.csv") if not p.name.endswith("_edge_wait_events.csv")]), 6)
            self.assertTrue(all(r["status"] == "PASS" for r in rows))


if __name__ == "__main__":
    unittest.main()
