"""
Usage:
    python main.py --case small
    python main.py --case benchmark
    python main.py --case custom
    python main.py --case all --solver
    python main.py --case benchmark --revise-benchmark
"""

from __future__ import annotations
import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.data.custom_instance import build as build_custom, load as load_custom, CUSTOM_CONFIG
from src.data.benchmark_io import parse_fjsp_txt
from src.core.fjsp_core import (
    FJSPInstance,
    Job,
    Operation,
    MachineOption,
    assign_due_dates,
    load_json,
    validate_schedule,
)
from src.simulation.simulation import DynamicSimulator
from src.routing.transport import TransportNetwork
from src.simulation.validation import validate_simulation
from src.reporting.result_export import export_run, export_settings, write_csv

POLICIES = ("fixed", "reactive", "traffic_aware")
FIELDS = [
    "case",
    "instance",
    "production_jobs",
    "total_jobs",
    "machines",
    "operations",
    "agvs",
    "policy",
    "arrival_time",
    "status",
    "makespan",
    "total_tardiness",
    "mean_tardiness",
    "tardy_jobs",
    "request_queue_wait",
    "edge_wait",
    "delayed_edge_entries",
    "transport_requests",
    "skipped_transports",
    "arrival_events",
    "dispatch_replans",
    "schedule_changes",
    "deadlocks",
    "infeasible_routes",
    "decision_time_seconds",
    "validation_error",
]

# One readable CSV with job completion and policy-level simulation metrics.
# JOB rows show each job's results. TOTAL rows show policy summary metrics.
SIMULATION_CSV_FIELDS = [
    "case",
    "policy",
    "agvs",
    "row_type",
    "job",
    "release_time",
    "due_date",
    "completion_time",
    "tardiness",
    "operations_completed",
    "makespan",
    "total_tardiness",
    "request_queue_wait",
    "edge_wait",
    "delayed_edge_entries",
    "transport_requests",
    "arrival_events",
    "schedule_changes",
    "validation_status",
]


def job_from_config(raw: dict) -> Job:
    operations = [
        Operation(
            int(raw["id"]),
            i,
            [MachineOption(int(x["machine"]), float(x["processing"])) for x in options],
        )
        for i, options in enumerate(raw["operations"], 1)
    ]
    return Job(int(raw["id"]), operations, float(raw["release"]), float(raw["due"]))


# *----------------------------------------------------------------*
# Build a small FJSP instance with finite AGVs and a dynamic job arrival
# includes 3 machines, 2 AGVs, 4 jobs
# job 1, job 2, job 3 are available at t=0, while job 4 arrive at t=4
def build_small():
    # load job information, machine options, processing times, and the transportation network from the JSON configuration
    cfg = json.loads((ROOT / "data/small_case.json").read_text())
    instance = FJSPInstance(
        cfg["name"], cfg["machines"], [job_from_config(j) for j in cfg["jobs"]]
    )
    dynamic_job = job_from_config(cfg["dynamic_job"])
    return (
        instance,
        dynamic_job,
        TransportNetwork(cfg["edges"], cfg["distance_scale"]),
        cfg,
    )


# *----------------------------------------------------------------*
# Build a benchmark instance
def build_benchmark(arrival_time: float):
    raw_path = ROOT / "data/brandimarte_mk08.txt"
    json_path = ROOT / "data/brandimarte_mk08.json"

    # Independently parse the source text and verify the exported JSON is unchanged.
    original = parse_fjsp_txt(raw_path.read_text(encoding="utf-8"))
    converted = json.loads(json_path.read_text(encoding="utf-8"))
    if original != converted:
        raise ValueError("Published FJSP source and JSON do not match")
    cfg = json.loads((ROOT / "data/benchmark_scenario.json").read_text())
    checksum = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    if checksum != cfg["source_sha256_for_bundled_txt"]:
        raise ValueError("Bundled Mk08 text has been changed")
    inst = load_json(json_path, name="Brandimarte_Mk08")
    assign_due_dates(inst.jobs, cfg["due_factor"])
    # The newly arriving J21 is a marked experimental copy of J1.
    template = inst.jobs[0]
    new_id = len(inst.jobs) + 1
    copied = [
        Operation(new_id, op.index, list(op.options)) for op in template.operations
    ]
    dyn = Job(new_id, copied, release_time=arrival_time)
    assign_due_dates([dyn], cfg["due_factor"])
    network = TransportNetwork(cfg["edges"], cfg["distance_scale"])
    return inst, dyn, network, cfg


def job_result_rows(case: str, policy: str, agvs: int, jobs, result, summary: dict):
    """Build JOB and TOTAL rows directly from the simulation records.

    Completion time is the last recorded operation end for each job.
    A TOTAL row makes policy-level metrics accessible in the same CSV.
    """
    records_by_job = {}
    for record in result.records:
        records_by_job.setdefault(record.job, []).append(record)

    rows = []
    for job in sorted(jobs, key=lambda j: j.job_id):
        operations = records_by_job.get(job.job_id, [])
        if len(operations) != len(job.operations):
            raise ValueError(
                f"Cannot export J{job.job_id}: expected {len(job.operations)} "
                f"operation records, got {len(operations)}"
            )
        completion = max(record.end for record in operations)
        rows.append(
            {
                "case": case,
                "policy": policy,
                "agvs": agvs,
                "row_type": "JOB",
                "job": f"J{job.job_id}",
                "release_time": job.release_time,
                "due_date": job.due_date,
                "completion_time": completion,
                "tardiness": max(0.0, completion - job.due_date),
                "operations_completed": len(operations),
                "validation_status": summary["status"],
            }
        )

    total = sum(row["tardiness"] for row in rows)
    if abs(total - result.metrics.total_tardiness) > 1e-6:
        raise ValueError(
            f"Exported job tardiness ({total}) does not match "
            f"simulator total ({result.metrics.total_tardiness})"
        )
    rows.append(
        {
            "case": case,
            "policy": policy,
            "agvs": agvs,
            "row_type": "TOTAL",
            "job": "TOTAL",
            "tardiness": total,
            "operations_completed": len(result.records),
            "makespan": summary["makespan"],
            "total_tardiness": summary["total_tardiness"],
            "request_queue_wait": summary["request_queue_wait"],
            "edge_wait": summary["edge_wait"],
            "delayed_edge_entries": summary["delayed_edge_entries"],
            "transport_requests": summary["transport_requests"],
            "arrival_events": summary["arrival_events"],
            "schedule_changes": summary["schedule_changes"],
            "validation_status": summary["status"],
        }
    )
    return rows


def run_one(
    case: str,
    policy: str,
    agvs: int,
    arrival_time: float,
    export: Path,
    make_gantt: bool = False,
    simulation_csv_rows: list | None = None,
    gantt_dir: Path | None = None,
):
    if case == "small":
        instance, dyn, network, cfg = build_small()
        arrival_time = dyn.release_time
        agvs = cfg["agvs"]
    elif case == "custom":
        instance, dyn, network, cfg = build_custom(load_custom(ROOT / CUSTOM_CONFIG))
        arrival_time = dyn.release_time if dyn is not None else "N/A"
    else:
        instance, dyn, network, cfg = build_benchmark(arrival_time)
    sim = DynamicSimulator(
        instance,
        policy,
        agv_count=agvs,
        speed=float(cfg.get("speed", 1.0)) if case == "custom" else 1.0,
        network=network,
        dynamic_job=dyn,
        dynamic_time=arrival_time if dyn is not None else 0.0,
    )
    result = sim.run()
    errors = validate_simulation(sim, result)
    m = result.metrics
    if case == "small" and policy == "reactive":
        for key, expected in cfg["expected_reactive"].items():
            if abs(getattr(m, key) - expected) > 1e-8:
                errors.append(f"Expected {key}={expected}, observed {getattr(m, key)}")
    run_id = f"{policy}_{agvs}agv"
    export_run(export, run_id, case, agvs, result)
    if make_gantt:
        from src.visualization.plotting import draw_gantt

        gantt_output = gantt_dir if gantt_dir is not None else export
        gantt_output.mkdir(parents=True, exist_ok=True)
        draw_gantt(sim, result, gantt_output / f"{run_id}_gantt.png")
    row = {
        "case": case,
        "instance": instance.name,
        "production_jobs": len(instance.jobs),
        "total_jobs": len(instance.jobs) + int(dyn is not None),
        "machines": instance.machines,
        "operations": len(instance.operations) + (len(dyn.operations) if dyn is not None else 0),
        "agvs": agvs,
        "policy": policy,
        "arrival_time": arrival_time,
        "status": "PASS" if not errors else "FAIL",
        "makespan": m.makespan,
        "total_tardiness": m.total_tardiness,
        "mean_tardiness": m.mean_tardiness,
        "tardy_jobs": m.tardy_jobs,
        "request_queue_wait": m.transport_queue_wait,
        "edge_wait": m.edge_wait,
        "delayed_edge_entries": m.conflicts,
        "transport_requests": m.transport_requests,
        "skipped_transports": m.skipped_transports,
        "arrival_events": m.arrival_events,
        "dispatch_replans": m.dispatch_replans,
        "schedule_changes": m.schedule_changes,
        "deadlocks": "NA",
        "infeasible_routes": "NA",
        "decision_time_seconds": round(m.decision_time, 6),
        "validation_error": "; ".join(errors),
    }
    if simulation_csv_rows is not None:
        simulation_csv_rows.extend(
            job_result_rows(case, policy, agvs, [*instance.jobs, *([dyn] if dyn else [])], result, row)
        )
    return row


def run_case(
    case: str,
    output: Path,
    benchmark_fleets=(2, 4),
    arrival_time=50.0,
    make_excel: bool = False,
    workbook_dir: Path | None = None,
    gantt_dir: Path | None = None,
):
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    simulation_csv_rows = []
    agv_counts = [2] if case == "small" else ([load_custom(ROOT / CUSTOM_CONFIG)["agvs"]] if case == "custom" else list(benchmark_fleets))
    for count in agv_counts:
        for policy in POLICIES:
            row = run_one(
                case,
                policy,
                count,
                arrival_time,
                output,
                make_gantt=(gantt_dir is not None),  # CLI exports all Gantts; CSV-only calls stay fast
                simulation_csv_rows=simulation_csv_rows,
                gantt_dir=gantt_dir,
            )
            rows.append(row)
            print(
                f"{case:9s} {count} AGVs {policy:14s} "
                f"Cmax={row['makespan']:8.2f} edge_wait={row['edge_wait']:8.2f} "
                f"conflicts={row['delayed_edge_entries']:3d} {row['status']}"
            )
    write_csv(output / "per_run.csv", rows, FIELDS)
    # This is the single CSV to open for both per-job and summary results.
    write_csv(
        output / "simulation_results.csv", simulation_csv_rows, SIMULATION_CSV_FIELDS
    )
    metadata = {
        "case": case,
        "policies": POLICIES,
        "fleet_sizes": agv_counts,
        "arrival_time": 4 if case == "small" else (load_custom(ROOT / CUSTOM_CONFIG).get("dynamic_job") or {}).get("release", "N/A") if case == "custom" else arrival_time,
        "python": platform.python_version(),
        "scope": "event-driven dispatch; committed work frozen, not full rescheduling",
        "environment": "single-lane undirected edges, unrestricted node occupancy",
        "reproducible": "deterministic simulation decisions; wall-clock decision time varies",
    }
    if case == "custom":
        metadata["config_sha256"] = hashlib.sha256((ROOT / CUSTOM_CONFIG).read_bytes()).hexdigest()
    if case == "benchmark":
        metadata["benchmark"] = json.loads(
            (ROOT / "data/benchmark_scenario.json").read_text()
        )
    export_settings(
        output / "settings.csv",
        metadata,
        "data/small_case.json" if case == "small" else (str(CUSTOM_CONFIG) if case == "custom" else "data/benchmark_scenario.json"),
    )
    # Remove obsolete JSON output traces from previous project versions.
    for suffix in ("_operations.json", "_trips.json", "_events.json"):
        for obsolete in output.glob("*" + suffix):
            obsolete.unlink()
    (output / "settings.json").unlink(missing_ok=True)
    if make_excel:
        try:
            # Build traceable worked-example sheets before exporting the workbook.
            if case == "small" and workbook_dir is not None:
                from tools.experiments.build_small_worked_example import build

                build(output_dir=output / "revision_evidence")
            from src.reporting.policy_workbooks import export_policy_workbooks

            paths = export_policy_workbooks(
                output, case=case, fleet_sizes=agv_counts, destination=workbook_dir
            )
            print("Excel workbooks:", *(str(p) for p in paths))
        except RuntimeError as exc:
            # Do not silently report success or reuse a stale workbook.
            raise RuntimeError(
                f"Excel export failed: {exc}. "
                "Install dependencies with: python -m pip install -r requirements.txt "
                "(or run with --no-excel to generate only source CSVs)."
            ) from exc
    return rows


def static_solver_demo(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    from src.algorithms.fjsp_solver import solve_static_fjsp

    instance, _, _, _ = build_small()
    try:
        solution = solve_static_fjsp(instance, time_limit=30.0)
        violations = (
            validate_schedule(instance, solution.schedule) if solution.schedule else []
        )
        status = dict(
            status=solution.status,
            objective=solution.objective,
            bound=solution.best_bound,
            wall_seconds=solution.wall_time,
            solver_version=solution.solver_version,
            feasible=(not violations and bool(solution.schedule)),
            errors=violations,
            scope="Static FJSP only, 3 initial jobs, no AGVs",
        )
    except RuntimeError as exc:
        status = {
            "status": "SKIPPED",
            "reason": str(exc),
            "scope": "Static FJSP only, 3 initial jobs, no AGVs",
        }
    write_csv(
        output / "static_solver_small.csv",
        [
            {
                "parameter": key,
                "value": "; ".join(map(str, val)) if isinstance(val, list) else val,
            }
            for key, val in status.items()
        ],
        ["parameter", "value"],
    )
    (output / "static_solver_small.json").unlink(missing_ok=True)
    print("Static solver:", status)
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=["small", "benchmark", "custom", "all"], default="all")
    parser.add_argument(
        "--solver",
        action="store_true",
        help="Try static FJSP CP-SAT on small initial jobs",
    )
    parser.add_argument(
        "--no-excel",
        action="store_true",
        help="Skip the optional per-policy XLSX workbooks",
    )
    parser.add_argument(
        "--agvs", type=int, nargs="+", default=[2, 4], help="Benchmark AGV fleets"
    )
    parser.add_argument(
        "--arrival-time", type=float, default=50.0, help="Mk08 copied-job release time"
    )
    parser.add_argument(
        "--reschedule-small", action="store_true",
        help="Evaluate physical-state-safe event-triggered re-optimization at t=4",
    )
    parser.add_argument(
        "--revise-benchmark", action="store_true",
        help="Run validated Mk08 event-time re-optimization and sensitivity experiments",
    )
    parser.add_argument(
        "--no-benchmark-sensitivity", action="store_true",
        help="Skip additional sensitivity scenarios when --revise-benchmark is enabled",
    )
    args = parser.parse_args()
    if args.revise_benchmark and args.case in ("small", "custom"):
        parser.error("--revise-benchmark requires --case benchmark or --case all")
    if args.reschedule_small and args.case in ("benchmark", "custom"):
        parser.error("--reschedule-small requires --case small or --case all")
    if any(x < 1 for x in args.agvs) or args.arrival_time < 0:
        parser.error("AGVs must be >=1 and arrival time >=0")
    cases = ("small", "benchmark") if args.case == "all" else (args.case,)
    if "custom" in cases:
        try:
            load_custom(ROOT / CUSTOM_CONFIG)
        except ValueError as exc:
            parser.error(str(exc))
    rows = []
    for case in cases:
        # Keep readable workbooks and figures in results/<case>/.
        # Store normalized CSV traces separately for audit and plotting.
        raw = ROOT / "results" / ".source_data" / case
        visible = ROOT / "results" / case
        visible.mkdir(parents=True, exist_ok=True)
        raw.mkdir(parents=True, exist_ok=True)
        if case == "custom":
            # A different fleet size must never expose old, incompatible traces.
            for stale in raw.glob("*agv_*.csv"):
                stale.unlink()
        # Migrate leftover files from earlier releases so existing projects tidy up
        # automatically after replacing main.py.
        for old in visible.glob("*.csv"):
            old.replace(raw / old.name)
        for old in visible.glob("*.json"):
            old.unlink()
        if (visible / "revision_evidence").exists():
            import shutil

            shutil.rmtree(visible / "revision_evidence")
        figure_dir = visible / "figures"
        figure_dir.mkdir(parents=True, exist_ok=True)
        # Clear only per-policy Gantt from older runs of this case.
        # Preserve worked-example and research figures with different names.
        for stale in figure_dir.glob("*_gantt.png"):
            stale.unlink()
        for old in visible.glob("*_gantt.png"):
            old.replace(figure_dir / old.name)
        rows += run_case(
            case,
            raw,
            args.agvs,
            args.arrival_time,
            make_excel=not args.no_excel,
            workbook_dir=visible,
            gantt_dir=figure_dir,
        )

    if args.reschedule_small:
        from tools.experiments.run_small_rescheduling import run as run_small_rescheduling
        run_small_rescheduling(ROOT / "results")
        # The rescheduling demo also regenerates the original five
        # small-instance graph, layout, scheduling and traffic figures.
        from tools.figures.plot_small_case_figures import main as make_small_figures
        make_small_figures()

    if args.revise_benchmark:
        from tools.experiments.run_benchmark_revision import run as run_benchmark_revision
        run_benchmark_revision(
            ROOT / "results", fleets=tuple(args.agvs), arrival_time=args.arrival_time,
            with_sensitivity=not args.no_benchmark_sensitivity,
            with_excel=not args.no_excel,
        )

    if args.solver:
        static_solver_demo(ROOT / "results" / ".source_data" / "small")
    print("Excel output: results/<case>/fixed.xlsx, reactive.xlsx, traffic_aware.xlsx")
    print("Underlying CSV records: results/.source_data/<case>/")
    print("Small-case figures: results/small/figures/")
    return 0 if all(r["status"] == "PASS" for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
