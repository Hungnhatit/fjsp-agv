"""Verify compact Excel workbooks preserve revision evidence and numeric values."""
from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from main import run_case
from src.reporting.policy_workbooks import export_policy_workbooks


class ExcelPolicyWorkbookTests(unittest.TestCase):
    def test_small_compact_policy_workbooks(self):
        with tempfile.TemporaryDirectory() as temp:
            raw = Path(temp) / "raw"
            visible = Path(temp) / "visible"
            self.assertEqual(len(run_case("small", raw)), 3)
            # Generate actual worked-example evidence before presenting it.
            sys.path.insert(0, str(ROOT / "tools"))
            from tools.experiments.build_small_worked_example import build
            build(raw / "revision_evidence")
            files = export_policy_workbooks(raw, case="small", destination=visible)
            self.assertEqual({p.stem for p in files},
                             {"fixed", "reactive", "traffic_aware"})
            self.assertEqual(sorted(p.name for p in visible.iterdir()),
                             ["fixed.xlsx", "reactive.xlsx", "traffic_aware.xlsx"])
            expected = ["Summary", "Jobs", "Operations", "AGV_Trips",
                        "Edge_Traffic", "Events", "Settings"]
            for p in files:
                book = load_workbook(p)
                self.assertEqual(book.sheetnames[:6], expected[:6])
                self.assertNotIn("Edge_Wait", book.sheetnames)
                self.assertNotIn("Route_Microtest", book.sheetnames)
                self.assertEqual(book["Summary"]["B5"].value, 19)
                self.assertEqual(book["Summary"]["C5"].value, 12)
                self.assertEqual(book["Summary"]["F5"].value, 6)
                self.assertEqual(book["Summary"]["G5"].value, 3)
                self.assertEqual(book["Summary"]["I5"].value, 0)
                self.assertEqual(book["Summary"]["B4"].font.sz, 14)
                self.assertEqual(book["Summary"]["A1"].font.sz, 18)
                self.assertEqual(book["Jobs"]["A2"].font.sz, 13)
                self.assertTrue(book["Jobs"].sheet_view.showGridLines)
                self.assertIsNotNone(book["Jobs"]["A2"].border.bottom.style)
                self.assertEqual(book["Jobs"].max_column, 5)
                self.assertEqual(book["Jobs"].max_row, 5)
                self.assertEqual(book["Operations"].max_column, 9)
                self.assertEqual(book["AGV_Trips"].max_column, 12)
                self.assertEqual(book["Edge_Traffic"].max_column, 10)
                self.assertEqual(book["Events"].max_row, 3)  # only arrival + replan
                self.assertEqual(book["Settings"].max_column, 2)
                ops = list(book["Operations"].values)
                phase = {(row[0], row[1]): row[8] for row in ops[1:]}
                self.assertEqual(phase[("J1", "O1")], "Before arrival")
                self.assertEqual(phase[("J4", "O1")], "At/after arrival")
                jobs = {row[0]: row[4] for row in list(book["Jobs"].values)[1:]}
                self.assertEqual(jobs, {"J1": 0, "J2": 3, "J3": 5, "J4": 4})
                if p.stem == "reactive":
                    self.assertEqual(book.sheetnames, expected[:6] +
                                     ["State_t4", "Validation", "Settings"])
                    self.assertEqual(book["State_t4"].max_column, 7)
                    validation = list(book["Validation"].values)[1:]
                    self.assertTrue(validation)
                    self.assertTrue(all(row[4] == "PASS" for row in validation))
                else:
                    self.assertEqual(book.sheetnames, expected)
                book.close()

    def test_benchmark_compact_fleet_sheets(self):
        with tempfile.TemporaryDirectory() as temp:
            raw = Path(temp) / "raw"
            visible = Path(temp) / "visible"
            self.assertEqual(len(run_case("benchmark", raw)), 6)
            files = export_policy_workbooks(raw, case="benchmark", destination=visible)
            self.assertEqual(len(files), 3)
            book = load_workbook(visible / "reactive.xlsx")
            self.assertEqual(len(book.sheetnames), 12)
            for n in (2, 4):
                for prefix in ("Jobs", "Operations", "AGV_Trips", "Edge_Traffic", "Events"):
                    self.assertIn(f"{prefix}_{n}AGV", book.sheetnames)
                self.assertEqual(book[f"Jobs_{n}AGV"].max_row, 22)
                self.assertEqual(book[f"Operations_{n}AGV"].max_row, 236)
                self.assertEqual(book[f"Events_{n}AGV"].max_row, 3)
            self.assertEqual(book["Summary"]["B5"].value, 997.666667)
            self.assertEqual(book["Summary"]["B6"].value, 576)
            self.assertEqual(book["Summary"]["J5"].value, "PASS")
            self.assertEqual(book["Settings"].max_column, 2)
            book.close()


if __name__ == "__main__":
    unittest.main()
