"""Faithful educational REPLAY of EJOR (2024) Tables 2-3, Figures 4-6.

This module is deliberately separate from the dynamic simulator. The paper's
Gantt is a *published example schedule* without road-capacity constraints.
`figure6` reproduces its displayed intervals. `table3` enforces the printed
Table 3 J1-O1 processing time (1 instead of the figure's 2), while retaining
published assignments, vehicle order and earliest feasible sequencing.
Neither mode is an optimization result of this project.
"""
from __future__ import annotations

import csv
import heapq
import json
from dataclasses import dataclass
from pathlib import Path

DATA_FILENAME = 'ejor_2024_example.json'
EPS = 1e-8


def read_example(root: Path) -> dict:
    return json.loads((Path(root) / 'data' / DATA_FILENAME).read_text(encoding='utf-8'))


def shortest_directed_path(cfg: dict, source: str, target: str) -> tuple[list[str], float]:
    if source == target:
        return [source], 0.0
    graph: dict[str, list[tuple[str, float]]] = {}
    for a, b, d in cfg['directed_roads_figure4']:
        graph.setdefault(a, []).append((b, float(d)))
    heap = [(0., source, [source])]
    reached: dict[str, float] = {}
    while heap:
        dist, at, path = heapq.heappop(heap)
        if at in reached:
            continue
        reached[at] = dist
        if at == target:
            return path, dist
        for nxt, cost in graph.get(at, []):
            if nxt not in reached:
                heapq.heappush(heap, (dist + cost, nxt, path + [nxt]))
    raise ValueError(f'No directed route from {source} to {target}')


def validate_table3(cfg: dict) -> None:
    for source, destinations in cfg['travel_time_matrix_table3'].items():
        for destination, expected in destinations.items():
            _, shortest = shortest_directed_path(cfg, source, destination)
            if abs(shortest - float(expected)) > EPS:
                raise ValueError(f'Table 3 route mismatch {source}->{destination}: {shortest} != {expected}')


@dataclass(frozen=True)
class PaperSchedule:
    mode: str
    operations: list[dict]
    trips: list[dict]
    segments: list[dict]
    conflicts: list[dict]
    makespan: float


def make_schedule(cfg: dict, mode: str = 'figure6') -> PaperSchedule:
    if mode not in ('figure6', 'table3'):
        raise ValueError('Mode must be figure6 or table3')
    validate_table3(cfg)
    # Figure 6 actually illustrates 2 (rather than Table 3's 1) for J1-O1/M2.
    op1_end = 6. if mode == 'figure6' else 5.
    j1_pickup = op1_end
    j1_to_m3_end = j1_pickup + 2.
    j1_second_end = j1_to_m3_end + 3.
    j2_second_start = max(8., j1_second_end)
    ops = [
        dict(job=1, operation=1, machine='M2', agv='AGV1', processing_start=4., processing_end=op1_end, delivery_time=4., commit_time=0.),
        dict(job=1, operation=2, machine='M3', agv='AGV2', processing_start=j1_to_m3_end, processing_end=j1_second_end, delivery_time=j1_to_m3_end, commit_time=0.),
        dict(job=2, operation=1, machine='M1', agv='AGV2', processing_start=2., processing_end=6., delivery_time=2., commit_time=0.),
        dict(job=2, operation=2, machine='M3', agv='AGV1', processing_start=j2_second_start, processing_end=j2_second_start + 3., delivery_time=8., commit_time=0.),
    ]
    # t1/t3 are loaded first trips; t2/t4 use empty repositioning before loaded travel.
    trips_spec = [
        (1, 1, 1, 'LU', 'M2', None, 0., 0., 4.),
        (2, 1, 2, 'LU', 'M1', None, 0., 0., 2.),
        (1, 2, 2, 'M2', 'M3', ('M1', 'M2', 2., 4.), 2., j1_pickup, j1_to_m3_end),
        (2, 2, 1, 'M1', 'M3', ('M2', 'M1', 4., 7.), 4., 7., 8.),
    ]
    # Preserve the paper's off-line vehicle sequencing. `dispatch_start` means
    # the start of an assigned vehicle task (including empty repositioning),
    # not an online request-arrival time; queue_wait is not a paper metric.
    trips: list[dict] = []
    segments: list[dict] = []

    def append_leg(agv: int, job: int, operation: int, a: str, b: str, begin: float,
                   finish: float, movement: str) -> None:
        route, duration = shortest_directed_path(cfg, a, b)
        if abs(finish - begin - duration) > EPS:
            raise ValueError(f'Invalid {movement} leg {a}->{b}: {begin}-{finish}, expected {duration}')
        t = begin
        arc_times = {(u, v): float(d) for u, v, d in cfg['directed_roads_figure4']}
        for u, v in zip(route, route[1:]):
            next_time = t + arc_times[u, v]
            segments.append(dict(agv=f'AGV{agv}', job=job, operation=operation,
                                 **{'from': u, 'to': v}, enter=t, leave=next_time,
                                 movement=movement, edge_wait_before=0.))
            t = next_time

    for job, operation, agv, pickup, delivery, empty, dispatch, loaded_at, delivered in trips_spec:
        if empty is not None:
            start, end, empty_start, empty_end = empty
            append_leg(agv, job, operation, start, end, empty_start, empty_end, 'empty')
        append_leg(agv, job, operation, pickup, delivery, loaded_at, delivered, 'loaded')
        trips.append(dict(job=job, operation=operation, agv=f'AGV{agv}',
                          pickup=pickup, delivery=delivery, request_ready=dispatch,
                          dispatch_start=dispatch, delivery_time=delivered,
                          queue_wait=0., edge_wait=0., transportation_task=f't{1 if job==1 and operation==1 else 2 if job==1 else 3 if operation==1 else 4}'))
    # Detect conflicts but do not 'repair' the published figure: this paper's
    # FJSPT graph does not enforce physical road-edge capacity.
    conflicts: list[dict] = []
    for i, a in enumerate(segments):
        for b in segments[i+1:]:
            if a['agv'] == b['agv']:
                continue
            if (a['from'], a['to']) != (b['from'], b['to']):
                continue
            start = max(a['enter'], b['enter'])
            end = min(a['leave'], b['leave'])
            if start < end - EPS:
                conflicts.append(dict(road=f"{a['from']}->{a['to']}", start=start, end=end,
                                      first_vehicle=a['agv'], second_vehicle=b['agv'],
                                      note='Co-occupancy: physical edge capacity not enforced in published FJSPT example'))
    return PaperSchedule(mode, ops, trips, segments, conflicts,
                         max(o['processing_end'] for o in ops))


def _csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def export_example(root: Path) -> list[Path]:
    root = Path(root)
    cfg = read_example(root)
    output = root / 'results' / '.source_data' / 'paper'
    written: list[Path] = []
    all_conflicts = []
    for mode in ('figure6', 'table3'):
        data = make_schedule(cfg, mode)
        prefix = mode + '_2agv_'
        paths_and_rows = [
            (prefix+'operations.csv', data.operations, ['job','operation','machine','agv','processing_start','processing_end','delivery_time','commit_time']),
            (prefix+'trips.csv', data.trips, ['job','operation','agv','pickup','delivery','request_ready','dispatch_start','delivery_time','queue_wait','edge_wait','transportation_task']),
            (prefix+'edge_segments.csv', data.segments, ['agv','job','operation','from','to','enter','leave','movement','edge_wait_before']),
            (prefix+'edge_wait_events.csv', [], ['agv','job','operation','wait_at_node','start','end','duration']),
            (prefix+'events.csv', [], ['time','event']),
        ]
        for name, rows, columns in paths_and_rows:
            dest = output / name
            _csv(dest, rows, columns)
            written.append(dest)
        all_conflicts.extend([{'mode': mode, **row} for row in data.conflicts])
    conflicts_file = output / 'reference_road_overlap_diagnostic.csv'
    _csv(conflicts_file, all_conflicts, ['mode','road','start','end','first_vehicle','second_vehicle','note'])
    written.append(conflicts_file)
    return written
