"""Generate a trace-based performance comparison of the project's three policies.

Run: python -m tools.experiments.compare_policies --case benchmark --agvs 2
"""
from __future__ import annotations

import argparse
from main import ROOT
from src.experiments.policy_diagnostics import policy_diagnostics
from tools.experiments._research_common import case_config
from tools.experiments.run_tabu_search import write_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=["small", "benchmark", "custom"], default="small")
    parser.add_argument("--agvs", type=int, default=None)
    parser.add_argument("--arrival-time", type=float, default=50)
    args = parser.parse_args()
    instance, dynamic, network, _, fleet, arrival, speed = case_config(args.case, args.arrival_time)
    fleet = args.agvs or fleet
    overall, jobs, operations, report = policy_diagnostics(
        instance, network, fleet=fleet, dynamic_job=dynamic,
        arrival_time=arrival, speed=speed,
    )
    root = ROOT / "results" / "research" / "policies" / args.case / f"{fleet}agv"
    root.mkdir(parents=True, exist_ok=True)
    write_rows(root / "policy_summary.csv", overall)
    write_rows(root / "job_completion.csv", jobs)
    write_rows(root / "operation_trace.csv", operations)
    (root / "comparison.md").write_text(report, encoding="utf-8")
    for item in overall:
        print(f"{item['policy']:<14} Cmax={item['makespan']:<10.2f} edge_wait={item['edge_wait']:<9.2f} final={item['last_operation']}")
    print("Report:", root / "comparison.md")


if __name__ == "__main__":
    main()
