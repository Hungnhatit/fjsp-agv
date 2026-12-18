"""Human-readable, normalized CSV exports for Small, Mk08, and custom simulations.

No serialized Python lists/dicts are placed in CSV cells: multi-edge journeys are
expanded into one row per edge. JSON is retained only for input configurations.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

OPERATION_FIELDS = [
    "case", "policy", "agvs", "job", "operation", "machine", "agv",
    "commit_time", "processing_start", "processing_end", "processing_time",
    "transport_start", "delivery_time",
]
TRIP_FIELDS = [
    "case", "policy", "agvs", "job", "operation", "agv", "pickup", "delivery",
    "request_ready", "queue_wait", "dispatch_start", "empty_route",
    "empty_travel_time", "loaded_route", "loaded_travel_time", "delivery_time",
    "edge_wait", "delayed_edge_entries",
]
SEGMENT_FIELDS = [
    "case", "policy", "agvs", "job", "operation", "agv", "movement",
    "from", "to", "undirected_edge", "enter", "leave", "travel_time", "edge_wait_before",
]
WAIT_FIELDS = [
    "case", "policy", "agvs", "job", "operation", "agv", "wait_at_node",
    "next_edge", "start", "end", "duration", "movement", "reason",
]
EVENT_FIELDS = [
    "case", "policy", "agvs", "time", "event", "job", "operation", "machine", "agv",
    "processing_start", "processing_end", "delivery_time", "committed_operations",
    "committed_trips", "committed_jobs", "physically_processing_jobs",
    "committed_not_yet_processing_jobs", "uncommitted_jobs", "candidate_operations",
    "agv_reserved_future_state", "freeze_rule", "mutable_scope",
]
SETTING_FIELDS = ["parameter", "value", "source"]


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            # Hide floating-point artifacts (e.g., 1.9999999999999982) in Excel.
            writer.writerow({name: (f"{value:.6f}".rstrip("0").rstrip(".")
                                    if isinstance(value, float) else value)
                             for name, value in row.items()})


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def _route(segments, fallback: str) -> str:
    return " -> ".join(
        ([segments[0][0]] + [segment[1] for segment in segments]) if segments else [fallback]
    )


def flatten_transport(trips, case: str, policy: str, agvs: int):
    """Export trip summary + every edge occupancy + every edge-entry delay.

    Waiting is calculated from the segment timeline, not from an assumed flat
    trip duration. The first wait starts at trip.empty_start, *not* at the
    request-ready time (that earlier gap is queue wait).
    """
    trip_rows, segment_rows, wait_rows = [], [], []
    for trip in trips:
        common = {"case": case, "policy": policy, "agvs": agvs,
                  "job": f"J{trip.job}", "operation": f"O{trip.operation}",
                  "agv": f"AGV{trip.agv_id}"}
        cursor = float(trip.empty_start)
        trip_wait = 0.0
        trip_delays = 0
        for movement, segments in (("empty", trip.empty_segments),
                                   ("loaded", trip.loaded_segments)):
            for start_node, end_node, enter, leave in segments:
                enter, leave = float(enter), float(leave)
                wait = max(0.0, enter - cursor)
                if wait > 1e-8:
                    wait_rows.append({**common, "wait_at_node": start_node,
                                      "next_edge": f"{start_node} -> {end_node}",
                                      "start": cursor, "end": enter, "duration": wait,
                                      "movement": movement,
                                      "reason": "edge reserved by another AGV"})
                    trip_wait += wait
                    trip_delays += 1
                segment_rows.append({**common, "movement": movement,
                                     "from": start_node, "to": end_node,
                                     "undirected_edge": "-".join(sorted((start_node, end_node))),
                                     "enter": enter, "leave": leave,
                                     "travel_time": leave - enter,
                                     "edge_wait_before": wait})
                cursor = leave
        trip_rows.append({**common, "pickup": trip.source, "delivery": trip.target,
                          "request_ready": trip.ready, "queue_wait": trip.queue_wait,
                          "dispatch_start": trip.empty_start,
                          "empty_route": _route(trip.empty_segments, trip.source),
                          "loaded_route": _route(trip.loaded_segments, trip.source),
                          "empty_travel_time": sum(end-start for _, _, start, end in trip.empty_segments),
                          "loaded_travel_time": sum(end-start for _, _, start, end in trip.loaded_segments),
                          "delivery_time": trip.loaded_end,
                          "edge_wait": trip_wait, "delayed_edge_entries": trip_delays})
    return trip_rows, segment_rows, wait_rows


def flatten_events(events, case: str, policy: str, agvs: int) -> list[dict]:
    rows = []
    for event in events:
        row = {"case": case, "policy": policy, "agvs": agvs}
        for key in ("time", "event", "job", "operation", "machine", "agv",
                    "processing_start", "processing_end", "delivery_time",
                    "committed_operations", "committed_trips", "freeze_rule", "mutable_scope"):
            row[key] = event.get(key, "")
        for label, key in (("job", "J"), ("operation", "O"),
                           ("machine", "M"), ("agv", "AGV")):
            if row[label] != "" and row[label] is not None:
                row[label] = f"{key}{row[label]}"
        for key in ("committed_jobs", "physically_processing_jobs",
                    "committed_not_yet_processing_jobs", "uncommitted_jobs"):
            row[key] = "; ".join(f"J{x}" for x in event.get(key, []))
        row["candidate_operations"] = "; ".join(
            f"J{job}-O{op}" for job, op in event.get("candidate_operations", [])
        )
        # 'reserved_destination' is NOT a physical vehicle position at the event time.
        row["agv_reserved_future_state"] = "; ".join(
            f"AGV{x['id']}: destination={x['reserved_destination']}, reserved_until={x['reserved_until']}"
            for x in event.get("agv_state", [])
        )
        rows.append(row)
    return rows


def export_run(output: Path, run_id: str, case: str, agvs: int, result) -> None:
    policy = result.policy
    prefix = f"{run_id}_"
    commit_at = {(e["job"], e["operation"]): e["time"] for e in result.event_log
                 if e["event"] == "operation_committed"}
    operation_rows = [
        {"case": case, "policy": policy, "agvs": agvs,
         "job": f"J{r.job}", "operation": f"O{r.operation}", "machine": f"M{r.machine}",
         "agv": f"AGV{r.agv_id}" if r.agv_id is not None else "none",
         "commit_time": commit_at[(r.job, r.operation)], "processing_start": r.start,
         "processing_end": r.end, "processing_time": r.end - r.start,
         "transport_start": r.transport_start, "delivery_time": r.transport_end}
        for r in result.records
    ]
    trips, segments, waits = flatten_transport(result.trips, case, policy, agvs)
    events = flatten_events(result.event_log, case, policy, agvs)
    write_csv(output / f"{prefix}operations.csv", operation_rows, OPERATION_FIELDS)
    write_csv(output / f"{prefix}trips.csv", trips, TRIP_FIELDS)
    write_csv(output / f"{prefix}edge_segments.csv", segments, SEGMENT_FIELDS)
    write_csv(output / f"{prefix}edge_wait_events.csv", waits, WAIT_FIELDS)
    write_csv(output / f"{prefix}events.csv", events, EVENT_FIELDS)


def _setting_items(data: dict, parent=""):
    for key, value in data.items():
        path = f"{parent}.{key}" if parent else key
        if isinstance(value, dict):
            yield from _setting_items(value, path)
        elif isinstance(value, (list, tuple)):
            # Readable CSV rather than a nested JSON cell. Large edge networks are
            # not duplicated here: original inputs remain in data/*.json.
            if value and isinstance(value[0], (list, dict, tuple)):
                yield path, f"{len(value)} entries (see input JSON)"
            else:
                yield path, "; ".join(map(str, value))
        else:
            yield path, value


def export_settings(path: Path, metadata: dict, input_file: str):
    rows = [{"parameter": key, "value": value, "source": input_file}
            for key, value in _setting_items(metadata)]
    write_csv(path, rows, SETTING_FIELDS)


def load_plot_data(output: Path):
    """Read the figure source entirely from CSV, with numeric types restored."""
    ops = []
    for row in read_csv(output / "reactive_2agv_operations.csv"):
        ops.append({"job": int(row["job"][1:]),
                    "operation": int(row["operation"][1:]),
                    "machine": int(row["machine"][1:]),
                    "start": float(row["processing_start"]),
                    "end": float(row["processing_end"]),
                    "agv_id": None if row["agv"] == "none" else int(row["agv"][3:])})
    by_task = {}
    for row in read_csv(output / "reactive_2agv_trips.csv"):
        key = (row["job"], row["operation"])
        by_task[key] = {"job": int(row["job"][1:]), "operation": int(row["operation"][1:]),
                        "agv_id": int(row["agv"][3:]), "source": row["pickup"],
                        "target": row["delivery"], "empty_start": float(row["dispatch_start"]),
                        "empty_segments": [], "loaded_segments": []}
    for row in read_csv(output / "reactive_2agv_edge_segments.csv"):
        task = by_task[(row["job"], row["operation"])]
        task[row["movement"] + "_segments"].append(
            (row["from"], row["to"], float(row["enter"]), float(row["leave"])))
    events = read_csv(output / "reactive_2agv_events.csv")
    return ops, list(by_task.values()), events
