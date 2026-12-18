"""Independent consistency checks for a finished simulation run.

An empty list means every check passed. The checks use only the run's records
and trip log, not the simulator's internal state, so they can catch bugs in the
dispatch, AGV and edge-reservation logic.
"""

from __future__ import annotations

from typing import Dict, List

from src.core.fjsp_core import Job
from src.simulation.simulation import DynamicSimulator, SimulationResult

TOL = 1e-6


def validate_simulation(sim: DynamicSimulator, result: SimulationResult) -> List[str]:
    errors: List[str] = []
    jobs: Dict[int, Job] = sim.released_jobs
    records = result.records

    # --- coverage, eligibility, processing time ---------------------------------
    expected = {(j.job_id, op.index) for j in jobs.values() for op in j.operations}
    actual = [(r.job, r.operation) for r in records]
    if set(actual) != expected or len(actual) != len(expected):
        errors.append("operation coverage: missing, duplicated or unknown operations")
    for r in records:
        if r.job not in jobs or r.operation < 1 or r.operation > len(jobs[r.job].operations):
            errors.append(f"Unknown operation J{r.job}-O{r.operation}")
            continue
        op = jobs[r.job].operations[r.operation - 1]
        if r.machine not in {o.machine for o in op.options}:
            errors.append(f"J{r.job}-O{r.operation}: ineligible machine {r.machine}")
            continue
        if abs((r.end - r.start) - op.processing_on(r.machine)) > TOL:
            errors.append(f"J{r.job}-O{r.operation}: duration != processing time")

    # --- job precedence, release, transport before start ------------------------
    by_job: Dict[int, list] = {}
    for r in records:
        by_job.setdefault(r.job, []).append(r)
    trips = {(t.job, t.operation): t for t in result.trips}
    for job_id, recs in by_job.items():
        recs.sort(key=lambda x: x.operation)
        if recs[0].start < jobs[job_id].release_time - TOL:
            errors.append(f"J{job_id}: starts before release")
        for prev, cur in zip(recs, recs[1:]):
            if cur.start < prev.end - TOL:
                errors.append(f"J{job_id}: precedence violation O{prev.operation}->O{cur.operation}")
            trip = trips.get((job_id, cur.operation))
            if trip is not None:
                pickup = (trip.loaded_segments[0][2] if trip.loaded_segments else trip.loaded_end)
                if pickup < prev.end - TOL:
                    errors.append(f"J{job_id}-O{cur.operation}: picked up before previous operation ended")
        for r in recs:
            if r.start < r.transport_end - TOL:
                errors.append(f"J{r.job}-O{r.operation}: starts before delivery")

    # --- machine capacity -------------------------------------------------------
    by_machine: Dict[int, list] = {}
    for r in records:
        by_machine.setdefault(r.machine, []).append(r)
    for m, recs in by_machine.items():
        recs.sort(key=lambda x: x.start)
        for a, b in zip(recs, recs[1:]):
            if b.start < a.end - TOL:
                errors.append(f"M{m}: overlap J{a.job}-O{a.operation} / J{b.job}-O{b.operation}")

    # --- AGV continuity, travel time, edge exclusivity ----------------------------
    graph = sim.network.graph
    edge_use: Dict[tuple, list] = {}
    for agv in sim.agvs:
        pos, free = "LU", 0.0
        for t in sorted((x for x in result.trips if x.agv_id == agv.agv_id), key=lambda x: x.empty_start):
            if t.empty_start < free - TOL:
                errors.append(f"AGV{agv.agv_id}: overlapping tasks at t={t.empty_start:.2f}")
            # empty leg
            if t.empty_segments:
                if t.empty_segments[0][0] != pos or t.empty_segments[-1][1] != t.source:
                    errors.append(f"AGV{agv.agv_id}: empty leg does not connect {pos}->{t.source}")
            elif pos != t.source:
                errors.append(f"AGV{agv.agv_id}: not at pickup {t.source} (at {pos})")
            # loaded leg
            if t.loaded_segments:
                if t.loaded_segments[0][0] != t.source or t.loaded_segments[-1][1] != t.target:
                    errors.append(f"AGV{agv.agv_id}: loaded leg does not connect {t.source}->{t.target}")
            elif t.source != t.target:
                errors.append(f"AGV{agv.agv_id}: no loaded leg for {t.source}->{t.target}")
            # Every segment must begin where the preceding segment ended.
            full_route = t.empty_segments + t.loaded_segments
            for first, second in zip(full_route, full_route[1:]):
                if first[1] != second[0]:
                    errors.append(f"AGV{agv.agv_id}: disconnected consecutive edges")
            if t.queue_wait < -TOL:
                errors.append(f"AGV{agv.agv_id}: negative transport queue waiting")
            clock = t.empty_start
            if t.loaded_segments and t.loaded_segments[0][2] < (t.empty_segments[-1][3] if t.empty_segments else t.empty_start) - TOL:
                errors.append(f"AGV{agv.agv_id}: loaded leg starts before empty leg ends")
            for (u, v, a, b) in t.empty_segments + t.loaded_segments:
                if a < clock - TOL:
                    errors.append(f"AGV{agv.agv_id}: edge {u}-{v} entered before previous edge ended")
                if not graph.has_edge(u, v):
                    errors.append(f"AGV{agv.agv_id}: nonexistent edge {u}-{v}")
                    continue
                if abs((b - a) - graph[u][v]["distance"] / sim.speed) > TOL:
                    errors.append(f"AGV{agv.agv_id}: wrong travel time on {u}-{v}")
                edge_use.setdefault(tuple(sorted((u, v))), []).append((a, b, agv.agv_id))
                clock = b
            if abs(clock - t.loaded_end) > TOL:
                errors.append(f"AGV{agv.agv_id}: trip completion time mismatch")
            if t.ready > t.empty_start + TOL:
                errors.append(f"AGV{agv.agv_id}: transport begins before material is ready")
            pos, free = t.target, t.loaded_end

    for edge, uses in edge_use.items():
        uses.sort()
        for x, y in zip(uses, uses[1:]):
            if y[0] < x[1] - TOL:
                errors.append(f"edge {edge}: AGV{x[2]} and AGV{y[2]} overlap")

    # Independent metric accounting from the exported operation and trip records.
    # These identities verify reporting, not optimality or node-level collision safety.
    m = result.metrics
    queue_sum = sum(t.queue_wait for t in result.trips)
    edge_sum, delayed_entries = 0.0, 0
    for t in result.trips:
        time_cursor = t.empty_start
        for u, v, start, end in t.empty_segments + t.loaded_segments:
            delay = max(0.0, start - time_cursor)
            edge_sum += delay
            delayed_entries += int(delay > TOL)
            time_cursor = end
    if abs(queue_sum - m.transport_queue_wait) > TOL:
        errors.append("queue wait metric does not match trip records")
    if abs(edge_sum - m.edge_wait) > TOL:
        errors.append("edge wait metric does not match trip records")
    if delayed_entries != m.conflicts:
        errors.append("delayed edge-entry counter does not match trip records")
    independent_makespan = max((r.end for r in records), default=0.0)
    if abs(independent_makespan - m.makespan) > TOL:
        errors.append("makespan does not match operation records")
    last_completion = {job: max(r.end for r in recs) for job, recs in by_job.items()}
    tardiness = sum(max(0.0, c - jobs[j].due_date)
                    for j, c in last_completion.items() if jobs[j].due_date is not None)
    if abs(tardiness - m.total_tardiness) > TOL:
        errors.append("tardiness metric does not match completion records")

    # Audit that every operation requiring a move has exactly one matching trip.
    records_by_key = {(r.job, r.operation): r for r in records}
    if len(trips) != len(result.trips):
        errors.append("duplicate AGV transport trip key")
    for rec in records:
        if rec.operation == 1:
            source = "LU"
        else:
            prev = records_by_key.get((rec.job, rec.operation - 1))
            if prev is None:
                errors.append(f"J{rec.job}-O{rec.operation}: missing predecessor")
                continue
            source = f"M{prev.machine}"
        target = f"M{rec.machine}"
        must_transport = not sim.no_transport and not (
            sim.skip_same_machine and rec.operation > 1 and source == target
        )
        trip = trips.get((rec.job, rec.operation))
        if must_transport and trip is None:
            errors.append(f"J{rec.job}-O{rec.operation}: missing required AGV trip")
        if not must_transport and trip is not None:
            errors.append(f"J{rec.job}-O{rec.operation}: unexpected AGV trip")
        if trip is not None:
            if (trip.source, trip.target) != (source, target):
                errors.append(f"J{rec.job}-O{rec.operation}: wrong pickup/delivery nodes")
            if rec.agv_id != trip.agv_id:
                errors.append(f"J{rec.job}-O{rec.operation}: wrong AGV assignment in operation log")
            if abs(rec.transport_end - trip.loaded_end) > TOL:
                errors.append(f"J{rec.job}-O{rec.operation}: inconsistent delivery time")
    if m.transport_requests != len(result.trips):
        errors.append("transport request count does not match trip records")
    if m.arrival_events != sum(e.get("event") == "dynamic_arrival" for e in result.event_log):
        errors.append("arrival count does not match event log")

    return errors
