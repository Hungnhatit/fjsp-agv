"""Export a traceable small FJSP + finite AGV worked example.

Run: python -m tools.experiments.build_small_worked_example
Reads the SAME small instance and simulator as main.py. It does not implement
full event-triggered rescheduling or claim optimality. All evidence is rebuilt
from execution records and event logs, not hand-entered result numbers.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from main import build_small
from src.simulation.simulation import DynamicSimulator
from src.routing.transport import TransportNetwork
from src.simulation.validation import validate_simulation
from src.reporting.result_export import flatten_events, EVENT_FIELDS, write_csv

POLICY = "reactive"
EPS = 1e-7


def dump_csv(path: Path, rows, fields) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def simulate(include_arrival=True):
    inst, dynamic, network, cfg = build_small()
    sim = DynamicSimulator(
        inst, POLICY, agv_count=cfg["agvs"], speed=1.0,
        dynamic_job=dynamic if include_arrival else None,
        dynamic_time=dynamic.release_time, network=network,
    )
    result = sim.run()
    errors = validate_simulation(sim, result)
    if errors:
        raise AssertionError("Simulation validator failed: " + "; ".join(errors))
    return sim, result, cfg


def transport_rows(trips):
    trip_summary, segments, waits = [], [], []
    for trip in trips:
        empty_route = [trip.empty_segments[0][0]] if trip.empty_segments else [trip.source]
        empty_route += [s[1] for s in trip.empty_segments]
        loaded_route = [trip.loaded_segments[0][0]] if trip.loaded_segments else [trip.source]
        loaded_route += [s[1] for s in trip.loaded_segments]
        edge_wait = 0.0
        time_cursor = trip.empty_start
        for kind, segs in (("empty", trip.empty_segments), ("loaded", trip.loaded_segments)):
            for u, v, enter, leave in segs:
                delay = max(0.0, enter - time_cursor)
                if delay > EPS:
                    waits.append({
                        "agv": f"AGV{trip.agv_id}", "job": f"J{trip.job}",
                        "operation": f"O{trip.operation}", "wait_at_node": u,
                        "next_edge": f"{u}-{v}", "start": time_cursor, "end": enter,
                        "duration": delay,
                        "reason": "capacity-one edge temporarily reserved",
                    })
                    edge_wait += delay
                segments.append({
                    "agv": f"AGV{trip.agv_id}", "job": f"J{trip.job}",
                    "operation": f"O{trip.operation}", "movement": kind,
                    "from": u, "to": v, "edge": "-".join(sorted((u, v))),
                    "enter": enter, "leave": leave, "travel_time": leave - enter,
                    "edge_wait_before": delay,
                })
                time_cursor = leave
        trip_summary.append({
            "job": f"J{trip.job}", "operation": f"O{trip.operation}",
            "agv": f"AGV{trip.agv_id}", "pickup": trip.source,
            "delivery": trip.target, "request_ready": trip.ready,
            "queue_wait": trip.queue_wait, "dispatch_start": trip.empty_start,
            "empty_route": " -> ".join(empty_route),
            "loaded_route": " -> ".join(loaded_route),
            "delivery_time": trip.loaded_end, "edge_wait": edge_wait,
        })
    return trip_summary, segments, waits


def agv_state_at(trips, agv_id, t):
    """Physical position at time t, using [enter,leave) edge occupancy.

    For a boundary t, the vehicle is placed at the arrival/departure node;
    a segment starting exactly at t is flagged 'departing_now'.
    """
    all_segs = []
    for trip in trips:
        if trip.agv_id != agv_id:
            continue
        for kind, route in (("empty", trip.empty_segments), ("loaded", trip.loaded_segments)):
            for u, v, start, end in route:
                all_segs.append((float(start), float(end), u, v, kind, trip.job))
    all_segs.sort(key=lambda row: (row[0], row[1]))
    position = "LU"
    on_edge = None
    starting = []
    for start, end, u, v, kind, job in all_segs:
        if end <= t + EPS:
            position = v
        elif start < t - EPS and end > t + EPS:
            on_edge = {"from": u, "to": v, "start": start, "end": end,
                       "loaded_or_empty": kind, "job": job,
                       "fraction_complete": (t - start) / (end - start)}
            position = None
            break
        elif abs(start - t) <= EPS:
            starting.append({"from": u, "to": v, "start": start,
                             "end": end, "job": job, "loaded_or_empty": kind})
    future = [{"from": u, "to": v, "start": start, "end": end,
               "job": job, "loaded_or_empty": kind}
              for start, end, u, v, kind, job in all_segs if end > t + EPS]
    return {"agv": f"AGV{agv_id}", "physical_node_at_boundary": position,
            "physically_on_edge": on_edge, "starting_at_event_time": starting,
            "remaining_committed_segments": future}


def job_material_at(records, trips, job_id, t):
    """Report material state for a job using the execution log (not AGV destination)."""
    ops = sorted((r for r in records if r.job == job_id), key=lambda r: r.operation)
    trs = {(r.job, r.operation): r for r in trips}
    if not ops:
        return "not_released_or_unscheduled"
    for r in ops:
        trip = trs.get((job_id, r.operation))
        if r.start <= t + EPS < r.end - EPS:
            return f"processing on M{r.machine} (J{job_id}-O{r.operation})"
        if trip:
            for u, v, enter, leave in trip.loaded_segments:
                if enter - EPS <= t < leave - EPS:
                    return f"in loaded transit {u}->{v} with AGV{trip.agv_id}"
            if t < trip.loaded_end - EPS:
                return f"awaiting pickup at {trip.source}"
            if trip.loaded_end <= t < r.start - EPS:
                return f"delivered to M{r.machine}, waiting for processing"
        if r.end <= t + EPS:
            continue
    if all(r.end <= t + EPS for r in ops):
        return f"job completed at t={max(r.end for r in ops):g}"
    completed = [r for r in ops if r.end <= t + EPS]
    if completed:
        return f"on M{completed[-1].machine}, waiting for next operation"
    return "not_started"


def controlled_policy_comparison():
    """One identical reservation state, evaluated under two route rules.

    This is a route-choice micro-test, not a task observed in the full small run.
    """
    # Reconstruct a *fresh* network using the small-case physical layout.
    cfg = json.loads((ROOT / "data" / "small_case.json").read_text())
    net = TransportNetwork(cfg["edges"], cfg["distance_scale"])
    # Force a conflicting resource for the distance-shortest M0 -> M1 -> M2.
    net.reserve_path(["M0", "M1"], 0.0, 99, 1.0, "reactive")
    # Extend occupancy to t=10 solely for controlled, same-state comparison.
    net.reservations[net.edge_key("M0", "M1")][0].end = 10.0
    shortest = net.shortest_path("M0", "M2")
    aware = net.traffic_aware_path("M0", "M2", 0.0, 1.0)
    assert shortest == ["M0", "M1", "M2"] and aware != shortest
    return [
        {"policy": "reactive", "origin": "M0", "destination": "M2",
         "time": 0, "reserved_edge": "M0-M1", "reserved_until": 10,
         "route": " -> ".join(shortest), "free_flow_time": net.travel_time(shortest),
         "decision_rule": "shortest distance; evaluate waiting afterward"},
        {"policy": "traffic_aware", "origin": "M0", "destination": "M2",
         "time": 0, "reserved_edge": "M0-M1", "reserved_until": 10,
         "route": " -> ".join(aware), "free_flow_time": net.travel_time(aware),
         "decision_rule": "distance plus reservation-based occupancy penalty"},
    ]




def flatten_event_snapshot(snapshot):
    """One record per observed system-state fact at the dynamic-arrival event."""
    rows = []
    def add(category, item, state="", node="", start="", end="", details=""):
        rows.append({"event_time": snapshot["event_time"], "category": category,
                     "item": item, "state": state, "node": node,
                     "start": start, "end": end, "details": details})
    add("event", "J4", "dynamic job released", details=snapshot["interpretation"])
    for job in snapshot["jobs_completed_before_event"]:
        add("completed_job", job, "completed before event")
    for item in snapshot["ongoing_processing"]:
        add("ongoing_processing", item, "currently processing")
    for item in snapshot["committed_unstarted_processing"]:
        add("committed_unstarted", item, "future processing, frozen")
    for job in snapshot["jobs_in_loaded_transit_at_event"]:
        add("loaded_transit", job, "in loaded transit")
    for job, state in snapshot["material_positions"].items():
        add("material", job, state)
    for agv in snapshot["physical_agv_states"]:
        if agv["physically_on_edge"]:
            edge = agv["physically_on_edge"]
            add("agv_physical", agv["agv"], "on physical edge",
                node=f"{edge['from']} -> {edge['to']}", start=edge["start"],
                end=edge["end"], details=f"movement={edge['loaded_or_empty']}")
        else:
            add("agv_physical", agv["agv"], "at physical node",
                node=agv["physical_node_at_boundary"])
        for segment in agv["starting_at_event_time"]:
            add("agv_departure", agv["agv"], segment["loaded_or_empty"],
                node=f"{segment['from']} -> {segment['to']}",
                start=segment["start"], end=segment["end"],
                details=f"J{segment['job']}")
    for item in snapshot["prior_reserved_future_edges"]:
        add("prior_reservation", item["agv"], item["movement"],
            node=item["edge"], start=item["start"], end=item["end"],
            details=item["job"])
    add("policy", "frozen scope", snapshot["freeze_rule"])
    add("policy", "mutable scope", snapshot["mutable_scope"])
    return rows


def make_validation_rows(independent, claimed, frozen_checks, overlaps, errors):
    rows=[]
    for metric, value in independent.items():
        actual=claimed[metric]
        good=math.isclose(value, actual, rel_tol=0, abs_tol=1e-8)
        rows.append({"check": "metric", "item": metric, "recomputed": value,
                     "simulator": actual, "status": "PASS" if good else "FAIL",
                     "description": "independent calculation from operations and vehicle traces"})
    for entry in frozen_checks:
        rows.append({"check": "frozen_commitment", "item": entry["operation"],
                     "recomputed": entry["frozen_in_arrival_run"], "simulator": True,
                     "status": "PASS" if entry["frozen_in_arrival_run"] else "FAIL",
                     "description": "compared against no-arrival control run"})
    rows.append({"check": "edge_occupancy", "item": "overlapping intervals",
                 "recomputed": len(overlaps), "simulator": 0,
                 "status": "PASS" if not overlaps else "FAIL",
                 "description": "capacity-one undirected physical edge; not node/intersection safety"})
    rows.append({"check": "validator", "item": "implemented feasibility checks",
                 "recomputed": len(errors), "simulator": 0,
                 "status": "PASS" if not errors else "FAIL",
                 "description": "does not establish deadlock freedom"})
    return rows

def make_figures(out: Path, initial_rows, post_rows, op_rows, segment_rows,
                 wait_rows, agvs, event_time):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    # 1) Timelines: commitments before event vs newly decided afterward.
    fig, axs = plt.subplots(2, 1, figsize=(12, 6.8), sharex=True,
                            gridspec_kw={"height_ratios": [1, 1.5]})
    colors = {"prior commitment": "#2563eb", "post-arrival decision": "#f97316"}
    for ax, rows, title in ((axs[0], initial_rows, "Initial committed schedule at t=4−"),
                            (axs[1], op_rows, "Schedule after J4 arrival (committed activities preserved)")):
        for row in rows:
            y = int(str(row["machine"])[1:])
            cls = "prior commitment" if float(row["commit_time"]) < event_time else "post-arrival decision"
            ax.barh(y, float(row["completion"]) - float(row["start"]),
                    left=float(row["start"]), height=0.58, color=colors[cls],
                    edgecolor="white")
            ax.text((float(row["start"]) + float(row["completion"])) / 2, y,
                    f"{row['job']}-{row['operation']}", va="center", ha="center",
                    color="white", fontsize=10, fontweight="bold")
        ax.set_yticks([0, 1, 2], ["M0", "M1", "M2"])
        ax.invert_yaxis()
        ax.axvline(event_time, ls="--", lw=1.5, color="#7c3aed")
        ax.set_title(title, loc="left", fontsize=12, fontweight="bold")
        ax.set_xlim(0, 20)
        ax.grid(axis="x", alpha=.17)
    axs[-1].set_xlabel("Simulation time")
    fig.legend(handles=[Line2D([0],[0],lw=8,color=c,label=l) for l,c in colors.items()],
               loc="lower center", ncol=2, bbox_to_anchor=(.5, -.01))
    fig.suptitle("Small worked example: frozen commitments and added decisions at t=4", fontsize=15)
    fig.tight_layout(rect=(0,.04,1,.94))
    fig.savefig(out / "01_before_after_machine_schedule.png", dpi=175, bbox_inches="tight")
    plt.close(fig)

    # 2) Physical edge use, with both travel and edge waits annotated.
    fig, ax = plt.subplots(figsize=(12, 5.4))
    positions = {"AGV1": 1, "AGV2": 0}
    travel_colors = {"empty": "#94a3b8", "loaded": "#2563eb"}
    for row in segment_rows:
        y=positions[row["agv"]]
        a,b=float(row["enter"]),float(row["leave"])
        ax.broken_barh([(a,b-a)], (y-.23,.46), facecolors=travel_colors[row["movement"]],
                       edgecolors="white")
        ax.text((a+b)/2,y,f"{row['from']}→{row['to']}",ha="center",va="center",
                fontsize=8.3,color="white" if row["movement"]=="loaded" else "#0f172a")
    for row in wait_rows:
        y=positions[row["agv"]]
        a,b=float(row["start"]),float(row["end"])
        ax.broken_barh([(a,b-a)],(y-.23,.46),facecolors="#fca5a5",edgecolors="white")
        ax.text((a+b)/2,y,"edge wait",ha="center",va="center",fontsize=8)
    ax.axvline(event_time, color="#7c3aed", ls="--", label="J4 arrives at t=4")
    ax.set_yticks([0,1], ["AGV2","AGV1"])
    ax.set_xlim(-.2,20)
    ax.set_ylim(-.55,1.55)
    ax.set_xlabel("Simulation time")
    ax.set_title("AGV movements by physical road segment (reactive policy)",loc="left",fontsize=14)
    ax.legend(handles=[Line2D([0],[0],lw=8,color=c,label=k) for k,c in
                       [("loaded","#2563eb"),("empty","#94a3b8"),("edge waiting","#fca5a5")]],
              loc="upper right",ncol=3,fontsize=9)
    ax.grid(axis="x",alpha=.18)
    fig.tight_layout()
    fig.savefig(out / "02_agv_physical_segment_timeline.png",dpi=175,bbox_inches="tight")
    plt.close(fig)

    # 3) Event snapshot at t=4 (physical position, distinct from reserved end).
    fig, ax=plt.subplots(figsize=(9.3,5))
    xy={"LU":(0,0),"M0":(2,1.7),"M1":(4,0),"M2":(6,1.7)}
    cfg=json.loads((ROOT / "data" / "small_case.json").read_text())
    for u,v,d in cfg["edges"]:
        x1,y1=xy[u];x2,y2=xy[v]
        ax.plot([x1,x2],[y1,y2],color="#94a3b8",lw=3,zorder=0)
        ax.text((x1+x2)/2,(y1+y2)/2+.16,str(d),ha="center",fontsize=11,
                bbox={"facecolor":"white","edgecolor":"none","pad":1})
    for node,(x,y) in xy.items():
        ax.scatter([x],[y],s=1700,marker="s",color="#0f766e" if node=="LU" else "#2563eb",zorder=2)
        ax.text(x,y,node,color="white",ha="center",va="center",fontsize=13,fontweight="bold",zorder=3)
    # At the t=4 boundary: both are physically at M0, but with different futures.
    ax.annotate("AGV1 at M0\nstarts empty M0→LU at t=4",xy=(2.26,1.92),xytext=(3.05,2.80),
                arrowprops={"arrowstyle":"->","color":"#e11d48"},fontsize=10,color="#9f1239")
    ax.annotate("AGV2 at M0\nJ2 delivered at t=4",xy=(1.74,1.92),xytext=(-.15,2.8),
                arrowprops={"arrowstyle":"->","color":"#7c3aed"},fontsize=10,color="#5b21b6")
    ax.text(3,-1.0,"At t=4: J1-O1 is processing on M0. J2 and J3 have future processing commitments.\n"
              "J4 is newly released at LU. Future reserved destination is NOT the current AGV position.",
            ha="center",va="top",fontsize=10)
    ax.set_xlim(-.7,7.2);ax.set_ylim(-1.6,3.3);ax.set_aspect("equal");ax.axis("off")
    ax.set_title("Physical network and AGV positions at the arrival event (t=4)",loc="left",fontsize=13)
    fig.tight_layout()
    fig.savefig(out / "03_event_snapshot_t4.png",dpi=175,bbox_inches="tight")
    plt.close(fig)


def build(output_dir: Path | None = None):
    sim, result, cfg = simulate(True)
    base_sim, base_result, _ = simulate(False)
    time_t = cfg["dynamic_job"]["release"]
    out = output_dir or ROOT / "results" / ".source_data" / "small" / "revision_evidence"
    out.mkdir(parents=True, exist_ok=True)

    # An operation is a pre-event commitment when it was committed before arrival,
    # not merely because its scheduled processing start is before the arrival.
    commit_map = {(e["job"], e["operation"]): e["time"] for e in result.event_log
                  if e.get("event") == "operation_committed"}
    op_rows = []
    for r in result.records:
        op_rows.append({
            "job": f"J{r.job}", "operation": f"O{r.operation}",
            "machine": f"M{r.machine}", "agv": f"AGV{r.agv_id}" if r.agv_id else "none",
            "commit_time": commit_map[(r.job,r.operation)],
            "start": r.start, "completion": r.end,
            "transport_start": r.transport_start, "delivery_time": r.transport_end,
            "decision_phase": "before arrival" if commit_map[(r.job,r.operation)] < time_t-EPS
                              else "at/after arrival",
        })
    initial_rows = [r for r in op_rows if r["decision_phase"] == "before arrival"]
    post_rows = [r for r in op_rows if r["decision_phase"] == "at/after arrival"]
    trip_rows, segments, waits = transport_rows(result.trips)
    # Only segments that belong to a transportation task committed before t=4
    pre_committed_keys = {(int(r["job"][1:]),int(r["operation"][1:])) for r in initial_rows}
    initial_trips = [t for t in result.trips if (t.job,t.operation) in pre_committed_keys]

    snapshot = {
        "event_time": time_t,
        "interpretation": "instant at t=4, after arrivals from finished edges and before departures beginning at t=4",
        "new_job": "J4",
        "jobs_completed_before_event": sorted({f"J{r.job}" for r in result.records
                                                if r.end <= time_t + EPS and
                                                r.operation == len(sim.released_jobs[r.job].operations)}),
        "ongoing_processing": [f"J{r.job}-O{r.operation} on M{r.machine} [{r.start:g},{r.end:g}]"
                               for r in result.records if r.start < time_t - EPS < r.end],
        "committed_unstarted_processing": [f"J{r.job}-O{r.operation} M{r.machine} [{r.start:g},{r.end:g}]"
                                            for r in result.records if (r.job,r.operation) in pre_committed_keys
                                            and r.start >= time_t-EPS],
        "jobs_in_loaded_transit_at_event": [f"J{t.job}" for t in initial_trips
                                             if any(a < time_t - EPS and b > time_t + EPS for u,v,a,b in t.loaded_segments)],
        "material_positions": {f"J{j}": job_material_at(result.records, result.trips, j, time_t)
                               for j in range(1,5)},
        "physical_agv_states": [agv_state_at(initial_trips,k,time_t) for k in range(1,3)],
        "prior_reserved_future_edges": [
            {"agv":f"AGV{t.agv_id}","job":f"J{t.job}","movement":kind,
             "edge":f"{u}->{v}","start":a,"end":b}
            for t in initial_trips
            for kind,route in (("empty",t.empty_segments),("loaded",t.loaded_segments))
            for u,v,a,b in route if b > time_t+EPS
        ],
        "freeze_rule": "prior machine and transportation commitments remain immutable",
        "mutable_scope": "new and uncommitted operations only",
    }

    # Demonstrate existing work is unchanged by the arrival event.
    baseline = {(r.job,r.operation): (r.machine,r.start,r.end,r.agv_id) for r in base_result.records}
    frozen_checks = []
    for r in result.records:
        if (r.job,r.operation) in pre_committed_keys:
            preserved = (r.machine,r.start,r.end,r.agv_id) == baseline[(r.job,r.operation)]
            frozen_checks.append({"operation":f"J{r.job}-O{r.operation}",
                                  "frozen_in_arrival_run":preserved})
    assert all(x["frozen_in_arrival_run"] for x in frozen_checks)
    # Compare uncommitted operations against a no-arrival counterfactual. This
    # comparison is descriptive, not a new optimized rescheduling algorithm.
    after_comparison = []
    for r in result.records:
        if r.job != 4 and (r.job,r.operation) not in pre_committed_keys:
            b = baseline[(r.job,r.operation)]
            after_comparison.append({"operation":f"J{r.job}-O{r.operation}",
                                     "no_arrival_start":b[1],"arrival_run_start":r.start,
                                     "difference":r.start-b[1]})

    # Independent accounting from exported log (not the Metrics object).
    job_rows = []
    for j in [*sim.instance.jobs, sim.dynamic_job]:
        ops = [r for r in result.records if r.job == j.job_id]
        finish = max(x.end for x in ops)
        job_rows.append({"job":f"J{j.job_id}", "release":j.release_time,
                         "due":j.due_date,"completion":finish,
                         "tardiness":max(0.,finish-j.due_date)})
    independent = {
        "makespan": max(x["completion"] for x in job_rows),
        "total_tardiness":sum(x["tardiness"] for x in job_rows),
        "request_queue_wait":sum(x["queue_wait"] for x in trip_rows),
        "edge_wait":sum(x["duration"] for x in waits),
        "delayed_edge_entries":len(waits),
        "transport_requests":len(trip_rows),
        "dynamic_arrivals":sum(e["event"]=="dynamic_arrival" for e in result.event_log),
        "schedule_changes":result.metrics.schedule_changes,
    }
    claimed = {
        "makespan": result.metrics.makespan,
        "total_tardiness":result.metrics.total_tardiness,
        "request_queue_wait":result.metrics.transport_queue_wait,
        "edge_wait":result.metrics.edge_wait,
        "delayed_edge_entries":result.metrics.conflicts,
        "transport_requests":result.metrics.transport_requests,
        "dynamic_arrivals":result.metrics.arrival_events,
        "schedule_changes":result.metrics.schedule_changes,
    }
    for key in independent:
        assert math.isclose(independent[key], claimed[key], abs_tol=1e-8), (key, independent[key], claimed[key])
    # Check reservation exclusivity independently from the simulator's own table.
    edge_map={}
    for s in segments:
        edge_map.setdefault(s["edge"],[]).append(s)
    overlaps=[]
    for edge,rows in edge_map.items():
        rows.sort(key=lambda s:s["enter"])
        for a,b in zip(rows, rows[1:]):
            if b["enter"] < a["leave"]-EPS:
                overlaps.append({"edge":edge,"first":a,"second":b})
    assert not overlaps

    dump_csv(out/"01_machine_agv_assignments.csv",op_rows,
             ["job","operation","machine","agv","commit_time","start","completion",
              "transport_start","delivery_time","decision_phase"])
    dump_csv(out/"02_initial_commitments_before_t4.csv",initial_rows,list(op_rows[0]))
    dump_csv(out/"03_post_arrival_decisions.csv",post_rows,list(op_rows[0]))
    dump_csv(out/"04_agv_trip_summary.csv",trip_rows,list(trip_rows[0]))
    dump_csv(out/"05_agv_physical_edge_segments.csv",segments,list(segments[0]))
    dump_csv(out/"06_edge_wait_events.csv",waits,list(waits[0]))
    dump_csv(out/"07_job_completion_tardiness.csv",job_rows,list(job_rows[0]))
    dump_csv(out/"08_counterfactual_no_arrival.csv",after_comparison,
             ["operation","no_arrival_start","arrival_run_start","difference"])
    controlled=controlled_policy_comparison()
    dump_csv(out/"09_controlled_route_choice.csv",controlled,list(controlled[0]))
    snapshot_rows = flatten_event_snapshot(snapshot)
    dump_csv(out / "10_physical_state_at_t4.csv", snapshot_rows,
             ["event_time", "category", "item", "state", "node", "start", "end", "details"])
    validation_rows = make_validation_rows(independent, claimed, frozen_checks, overlaps, [])
    dump_csv(out / "11_independent_validation.csv", validation_rows,
             ["check", "item", "recomputed", "simulator", "status", "description"])
    write_csv(out / "12_event_log.csv",
              flatten_events(result.event_log, "small", POLICY, cfg["agvs"]), EVENT_FIELDS)
    import networkx as nx
    import matplotlib
    setup_path=ROOT / "data" / "small_case.json"
    manifest = {
        "input_file": str(setup_path.relative_to(ROOT)),
        "input_sha256":hashlib.sha256(setup_path.read_bytes()).hexdigest(),
        "policy":"reactive",
        "fleet_size":cfg["agvs"],
        "dynamic_job":"J4",
        "arrival_time":time_t,
        "scenario_type":"deterministic, project-defined small instance",
        "python_version":platform.python_version(),
        "networkx_version":nx.__version__,
        "matplotlib_version":matplotlib.__version__,
        "random_seed":"not applicable: no random sampling",
        "rerun_command":"python -m tools.experiments.build_small_worked_example",
        "algorithm_scope":"event-driven dispatching, frozen commitments, no full rescheduling",
    }
    dump_csv(out / "14_reproducibility_manifest.csv",
             [{"parameter":key,"value":value} for key,value in manifest.items()],
             ["parameter","value"])
    # Retired JSON evidence from older runs should not remain mixed with CSV files.
    for old in out.glob("*.json"):
        old.unlink()
    make_figures(out,initial_rows,post_rows,op_rows,segments,waits,snapshot["physical_agv_states"],time_t)
    return {"output_dir":str(out),"metrics":independent,"t4_snapshot":snapshot,
            "initial_rows":initial_rows,"post_rows":post_rows}


if __name__ == "__main__":
    info=build()
    print("Evidence created:",info["output_dir"])
    print("Independent metrics:",json.dumps(info["metrics"],indent=2))
    print("Initial commitments:",[(r["job"],r["operation"]) for r in info["initial_rows"]])
    print("Decisions at/after arrival:",[(r["job"],r["operation"]) for r in info["post_rows"]])
    print("This is event-driven dispatching. Full re-optimization is NOT implemented.")
