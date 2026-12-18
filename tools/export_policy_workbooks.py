"""Export one Excel workbook per policy from existing simulation CSVs.

Run:
    python tools/export_policy_workbooks.py --case small
    python tools/export_policy_workbooks.py --case benchmark
    python tools/export_policy_workbooks.py --case all

Requires openpyxl (installed through requirements.txt).
"""
from __future__ import annotations
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.reporting.policy_workbooks import export_policy_workbooks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("small", "benchmark", "all"), default="all")
    args = parser.parse_args()
    for case in (("small", "benchmark") if args.case == "all" else (args.case,)):
        output = ROOT / "results" / ".source_data" / case
        visible = ROOT / "results" / case
        if not (output / "per_run.csv").exists():
            parser.error(f"Missing {output / 'per_run.csv'}; run python main.py --case {case} first")
        try:
            paths = export_policy_workbooks(output, case=case, destination=visible)
        except RuntimeError as exc:
            parser.error(str(exc))
        for path in paths:
            print(f"Saved: {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
