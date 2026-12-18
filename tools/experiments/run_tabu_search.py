"""Run an auditable first-stage Machine Assignment Tabu Search.

Examples:
    python -m tools.experiments.run_tabu_search --case small --policy reactive
    python -m tools.experiments.run_tabu_search --case benchmark --policy reactive --agvs 2 --iterations 4 --candidates 6
    python -m tools.experiments.run_tabu_search --case custom --stochastic-trials 20
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from main import ROOT
from src.algorithms.tabu_search import MachineAssignmentTabuSearch
from src.experiments.stochastic_travel import paired_travel_sensitivity
from src.visualization.plotting import draw_gantt
from src.reporting.result_export import export_run
from tools.experiments._research_common import case_config


def write_rows(path: Path, records: list[dict]):
    if not records:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=["small", "benchmark", "custom"], default="small")
    parser.add_argument("--policy", choices=["fixed", "reactive", "traffic_aware"], default="reactive")
    parser.add_argument("--agvs", type=int, default=None)
    parser.add_argument("--arrival-time", type=float, default=50.0)
    parser.add_argument("--iterations", type=int, default=12)
    parser.add_argument("--candidates", type=int, default=16)
    parser.add_argument("--tenure", type=int, default=5)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--stochastic-trials", type=int, default=0)
    parser.add_argument("--uncertainty", type=float, default=0.15,
                        help="Maximum fractional deviation for each fixed road distance (e.g. 0.15)")
    args = parser.parse_args()

    instance, dyn, network, _, default_agvs, arrival, speed = case_config(args.case, args.arrival_time)
    fleet = args.agvs or default_agvs
    study = MachineAssignmentTabuSearch(
        instance, network, policy=args.policy, agv_count=fleet, speed=speed,
        dynamic_job=dyn, dynamic_time=arrival,
        iterations=args.iterations, candidates_per_iteration=args.candidates,
        tabu_tenure=args.tenure, seed=args.seed,
    )
    outcome = study.run()
    outdir = ROOT / "results" / "research" / "tabu" / args.case / f"{args.policy}_{fleet}agv"
    outdir.mkdir(parents=True, exist_ok=True)
    write_rows(outdir / "search_history.csv", outcome.history)
    # Raw normalized AGV/operation/edge traces for reproducibility and audit.
    export_run(outdir, "heuristic", args.case, fleet, outcome.baseline.result)
    export_run(outdir, "tabu_best", args.case, fleet, outcome.best.result)
    draw_gantt(outcome.baseline.simulator, outcome.baseline.result, outdir / "baseline_gantt.png")
    draw_gantt(outcome.best.simulator, outcome.best.result, outdir / "tabu_gantt.png")
    assignments = [
        {"job": job, "operation": operation,
         "baseline_machine": outcome.baseline.choices[(job, operation)],
         "optimized_machine": outcome.best.choices[(job, operation)],
         "changed": outcome.best.choices[(job, operation)] != outcome.baseline.choices[(job, operation)]}
        for job, operation in sorted(outcome.best.choices)
    ]
    write_rows(outdir / "machine_assignments.csv", assignments)
    metrics = {
        "scope": "Offline full-horizon search over machine assignments; NOT paper's full Integrated Tabu Search",
        "case": args.case, "policy": args.policy, "agvs": fleet,
        "iterations_requested": args.iterations,
        "iterations_completed": len(outcome.history)-1,
        "evaluated_feasible_unique_schedules": outcome.evaluated,
        "runtime_seconds": outcome.elapsed_seconds,
        "baseline": {"makespan": outcome.baseline.result.metrics.makespan,
                     "tardiness": outcome.baseline.result.metrics.total_tardiness,
                     "edge_wait": outcome.baseline.result.metrics.edge_wait,
                     "queue_wait": outcome.baseline.result.metrics.transport_queue_wait},
        "tabu_best": {"makespan": outcome.best.result.metrics.makespan,
                      "tardiness": outcome.best.result.metrics.total_tardiness,
                      "edge_wait": outcome.best.result.metrics.edge_wait,
                      "queue_wait": outcome.best.result.metrics.transport_queue_wait},
    }
    (outdir / "summary.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"Case={args.case}, policy={args.policy}, fleet={fleet}; validated schedules: {outcome.evaluated}")
    print(f"Baseline makespan: {metrics['baseline']['makespan']:.3f}")
    print(f"Tabu best makespan: {metrics['tabu_best']['makespan']:.3f}")
    print(f"Results: {outdir}")
    if args.stochastic_trials:
        paired = paired_travel_sensitivity(
            instance, network, outcome.best.choices, policy=args.policy,
            agvs=fleet, speed=speed, dynamic_job=dyn, arrival_time=arrival,
            trials=args.stochastic_trials, uncertainty=args.uncertainty, seed=args.seed + 1000,
        )
        write_rows(outdir / "travel_sensitivity.csv", paired)
        avg_base = sum(x["baseline_makespan"] for x in paired) / len(paired)
        avg_tabu = sum(x["tabu_makespan"] for x in paired) / len(paired)
        print(f"Travel-time scenario sensitivity: {len(paired)} paired trials; mean Cmax baseline={avg_base:.2f}, fixed tabu assignment={avg_tabu:.2f}")
        print("CAUTION: Each trial samples constant road distances for one full run, not time-varying stochastic travel.")


if __name__ == "__main__":
    main()
