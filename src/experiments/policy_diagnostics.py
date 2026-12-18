"""Detailed but non-causal comparison of the three AGV dispatch/routing policies.

Uses complete simulation traces. A later delivery is an observed fact;
without a critical-path/counterfactual analysis it is NOT proof of why Cmax grew.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.core.fjsp_core import FJSPInstance, Job
from src.routing.transport import TransportNetwork
from src.simulation.simulation import DynamicSimulator, SimulationResult
from src.simulation.validation import validate_simulation
from src.algorithms.tabu_search import fresh_network

POLICIES = ("fixed", "reactive", "traffic_aware")


def completion_by_job(result: SimulationResult) -> dict[int, float]:
    completed = {}
    for record in result.records:
        completed[record.job] = max(record.end, completed.get(record.job, 0.0))
    return completed


def policy_diagnostics(
    instance: FJSPInstance, network: TransportNetwork, *, fleet: int,
    dynamic_job: Job | None, arrival_time: float, speed: float,
) -> tuple[list[dict], list[dict], list[dict], str]:
    simulations = {}
    job_rows = []
    operation_rows = []
    overall = []
    for policy in POLICIES:
        sim = DynamicSimulator(
            instance, policy, network=fresh_network(network), agv_count=fleet,
            speed=speed, dynamic_job=dynamic_job, dynamic_time=arrival_time,
        )
        result = sim.run()
        errors = validate_simulation(sim, result)
        if errors:
            raise ValueError(f"{policy} produced invalid schedule: {errors}")
        simulations[policy] = result
        completions = completion_by_job(result)
        last = max(result.records, key=lambda r: (r.end, r.job, r.operation))
        # Path lengths are actual traveled distances (not inferred from waiting).
        empty_distance = sum(agv.empty_distance for agv in sim.agvs)
        loaded_distance = sum(agv.loaded_distance for agv in sim.agvs)
        overall.append({
            "policy": policy, "makespan": result.metrics.makespan,
            "total_tardiness": result.metrics.total_tardiness,
            "edge_wait": result.metrics.edge_wait,
            "queue_wait": result.metrics.transport_queue_wait,
            "empty_distance": empty_distance, "loaded_distance": loaded_distance,
            "last_operation": f"J{last.job}-O{last.operation}",
            "last_machine": f"M{last.machine}",
            "last_start": last.start, "last_finish": last.end,
            "validated": True,
        })
        for job, completion in sorted(completions.items()):
            job_rows.append({"policy": policy, "job": job, "completion_time": completion})
        trips = {(t.job, t.operation): t for t in result.trips}
        for rec in result.records:
            trip = trips.get((rec.job, rec.operation))
            operation_rows.append({
                "policy": policy, "job": rec.job, "operation": rec.operation,
                "machine": rec.machine, "machine_start": rec.start,
                "machine_finish": rec.end, "agv": rec.agv_id,
                "pickup_node": trip.source if trip else None,
                "delivery_node": trip.target if trip else None,
                "delivery_time": rec.transport_end,
                "empty_edges": " ".join(f"{u}>{v}" for u,v,_,_ in trip.empty_segments) if trip else "",
                "loaded_edges": " ".join(f"{u}>{v}" for u,v,_,_ in trip.loaded_segments) if trip else "",
                "edge_wait_on_trip": _trip_wait(trip) if trip else 0.0,
            })

    base = completion_by_job(simulations["fixed"])
    parts = [
        "# Fixed / Reactive / Traffic-aware trace comparison",
        "", "All runs use the same instance, fleet, releases and initial AGV states.",
        "This is descriptive evidence, not a causal attribution of makespan differences.", "",
        "## Summary", "",
        "| Policy | Cmax | Edge wait | Loaded distance | Empty distance | Last operation |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for row in overall:
        parts.append(f"| {row['policy']} | {row['makespan']:.2f} | {row['edge_wait']:.2f} | {row['loaded_distance']:.2f} | {row['empty_distance']:.2f} | {row['last_operation']} on {row['last_machine']} |")
    parts.extend(["", "## Jobs with the largest completion shifts relative to Fixed", ""])
    for policy in POLICIES[1:]:
        completions = completion_by_job(simulations[policy])
        differences = sorted(
            ((j, completions[j] - base[j], completions[j], base[j]) for j in base),
            key=lambda item: (-abs(item[1]), item[0]),
        )[:8]
        parts.append(f"### {policy}")
        parts.extend(["", "| Job | Delta vs Fixed | Fixed completion | This policy completion |",
                      "|---|---:|---:|---:|"])
        for job, delta, alternative, fixed in differences:
            parts.append(f"| J{job} | {delta:+.2f} | {fixed:.2f} | {alternative:.2f} |")
        parts.append("")
    parts.extend([
        "## How to establish the reason for a makespan difference", "",
        "1. Inspect the final operation/job of each policy in `policy_summary.csv`.",
        "2. Compare the selected AGV, transport edges and delivery times in `operation_trace.csv`.",
        "3. Trace backward the predecessors constraining that last operation (job, machine, AGV and reserved-edge waits).",
        "4. Validate a controlled counterfactual if claiming a particular route or machine decision caused the delay.",
        "",
        "The total edge waiting metric is not the delay along the critical chain; minimizing one does not necessarily minimize the other.",
    ])
    return overall, job_rows, operation_rows, "\n".join(parts) + "\n"


def _trip_wait(trip) -> float:
    cursor = trip.empty_start
    wait = 0.0
    for _, _, start, finish in trip.empty_segments + trip.loaded_segments:
        wait += max(0, start - cursor)
        cursor = finish
    return wait
