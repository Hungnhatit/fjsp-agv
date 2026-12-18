"""Read, validate and query FJSP/AGV physical timelines for the Pygame viewer.

No Pygame dependency: CLI verification and unit tests work without a display.
Nothing here schedules jobs. The visualization replays recorded simulator decisions.
"""
from __future__ import annotations

import csv
import json
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

EPS = 1e-6


def read_rows(path: Path) -> list[dict]:
    if not path.is_file():
        raise FileNotFoundError(f"Missing source CSV: {path}\nRegenerate the project results, then retry.")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def f(row: dict, key: str, default: float = 0.0) -> float:
    text = row.get(key, "")
    return float(text) if text not in (None, "", "NA") else default


def number_id(text: str) -> int:
    """Accept J12, AGV2, O3 and bare numerical CSV IDs."""
    digits = "".join(c for c in str(text) if c.isdigit())
    if not digits:
        raise ValueError(f"Cannot parse resource/job identifier: {text!r}")
    return int(digits)


@dataclass(frozen=True)
class Operation:
    job: int
    index: int
    machine: str
    agv: str
    start: float
    end: float
    delivered: float
    committed: float = 0.0

    @property
    def name(self) -> str:
        return f"J{self.job}-O{self.index}"


@dataclass(frozen=True)
class Segment:
    agv: int
    job: int
    operation: int
    src: str
    dst: str
    start: float
    end: float
    movement: str

    @property
    def edge(self) -> tuple[str, str]:
        return tuple(sorted((self.src, self.dst)))


@dataclass(frozen=True)
class Wait:
    agv: int
    job: int
    operation: int
    node: str
    start: float
    end: float
    reason: str  # 'queue' or 'edge'


@dataclass(frozen=True)
class Trip:
    job: int
    operation: int
    agv: int
    pickup: str
    delivery: str
    ready: float
    dispatch: float
    delivered: float
    queue_wait: float
    edge_wait: float


@dataclass
class Scenario:
    case: str
    policy: str
    fleet: int
    mode: str
    machines: int
    edges: list[tuple[str, str, float]]
    operations: list[Operation]
    segments: list[Segment]
    waits: list[Wait]
    trips: list[Trip]
    releases: dict[int, float]
    due_dates: dict[int, float]
    event_time: float
    events: list[tuple[float, str]]
    declared_makespan: Optional[float] = None
    declared_tardiness: Optional[float] = None
    summary_status: str = ""
    machine_names: tuple[str, ...] = ()
    road_model: str = "capacity_one"
    _by_agv: dict[int, list[Segment]] = field(default_factory=dict, repr=False)
    _by_agv_wait: dict[int, list[Wait]] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        self.operations.sort(key=lambda o: (o.start, o.job, o.index))
        self.segments.sort(key=lambda s: (s.start, s.agv, s.end))
        self.waits.sort(key=lambda w: (w.start, w.agv, w.end))
        for agv in range(1, self.fleet + 1):
            self._by_agv[agv] = sorted((s for s in self.segments if s.agv == agv),
                                        key=lambda s: (s.start, s.end))
            self._by_agv_wait[agv] = sorted((w for w in self.waits if w.agv == agv),
                                             key=lambda w: (w.start, w.end))

    @property
    def machine_labels(self) -> tuple[str, ...]:
        return self.machine_names if self.machine_names else tuple(f"M{i}" for i in range(self.machines))

    @property
    def makespan(self) -> float:
        return max((o.end for o in self.operations), default=0.0)

    @property
    def tardiness(self) -> float:
        done = {job: max((o.end for o in self.operations if o.job == job), default=0.)
                for job in self.releases}
        return sum(max(0., done[j] - self.due_dates.get(j, float('inf')))
                   for j in done)

    @property
    def queue_wait(self) -> float:
        return sum(t.queue_wait for t in self.trips)

    @property
    def edge_wait(self) -> float:
        return sum(w.end - w.start for w in self.waits if w.reason == 'edge')

    @property
    def delayed_entries(self) -> int:
        return sum(w.reason == 'edge' for w in self.waits)

    @property
    def job_count(self) -> int:
        return len(self.releases)

    def jobs_released(self, t: float) -> int:
        return sum(x <= t + EPS for x in self.releases.values())

    def running(self, t: float) -> list[Operation]:
        return [o for o in self.operations if o.start <= t + EPS < o.end - EPS]
      
    
    def waiting_at_machine(self, t, machine=None):
        """Operations delivered but not yet processing."""

        return sorted(
            (
                op for op in self.operations
                if (machine is None or op.machine == machine)
                and self.releases.get(op.job, 0.0) <= t + EPS
                and op.delivered <= t + EPS < op.start - EPS
            ),
            key=lambda op: (
                op.start, op.delivered, op.job, op.index
            )
        )

    @property
    def machine_wait_total(self):
        return sum(
            max(0.0, op.start - op.delivered)
            for op in self.operations
        )

    def machine_wait_elapsed(self, t):
        return sum(
            max(0.0, min(t, op.start) - op.delivered)
            for op in self.operations
        )

    def done_operations(self, t: float) -> int:
        return sum(o.end <= t + EPS for o in self.operations)

    def done_jobs(self, t: float) -> int:
        finished = {o.job: max(x.end for x in self.operations if x.job == o.job)
                    for o in self.operations}
        return sum(e <= t + EPS for e in finished.values())

    def active_segments(self, t: float) -> list[Segment]:
        return [s for s in self.segments if s.start <= t + EPS < s.end - EPS]

    def active_edge_wait(self, t: float) -> list[Wait]:
        return [w for w in self.waits if w.reason == 'edge' and w.start <= t + EPS < w.end - EPS]

    def active_queue_wait(self, t: float) -> list[Wait]:
        return [w for w in self.waits if w.reason == 'queue' and w.start <= t + EPS < w.end - EPS]

    def wait_elapsed(self, t: float, reason: str) -> float:
        return sum(max(0., min(t, w.end) - w.start)
                   for w in self.waits if w.reason == reason)

    def position_at(self, agv: int, t: float) -> tuple[str, str, Optional[Segment], float]:
        """Return (kind,node,edge-segment,alpha). For moving AGV alpha in [0,1].

        When waiting, show the physical waiting node. When idle, retain the
        last completed edge endpoint; NEVER use future reserved destination.
        """
        segments = self._by_agv[agv]
        node = 'LU'
        for seg in segments:
            if seg.start > t + EPS:
                break
            if seg.start <= t + EPS < seg.end - EPS:
                alpha = min(1., max(0., (t - seg.start) / max(EPS, seg.end - seg.start)))
                return ('moving', seg.src, seg, alpha)
            if t >= seg.end - EPS:
                node = seg.dst
        for wait in self._by_agv_wait[agv]:
            if wait.start <= t + EPS < wait.end - EPS and wait.reason == 'edge':
                return ('edge wait', wait.node, None, 0.)
        return ('idle', node, None, 0.)

    def current_trip(self, agv: int, t: float) -> Optional[Trip]:
        # Ongoing trip, including edge waits and segments between the dispatch
        # and delivery. If no dispatch has started, it is not an AGV task yet.
        found = [x for x in self.trips if x.agv == agv and
                 x.dispatch <= t + EPS < x.delivered - EPS]
        if found:
            return min(found, key=lambda x: x.dispatch)
        return None

    def validate(self) -> list[str]:
        """Strong CSV-consistency checks, NOT a general proof of AGV safety."""
        errors = []
        if not self.operations:
            errors.append('No production operations loaded')
        if len({(o.job, o.index) for o in self.operations}) != len(self.operations):
            errors.append('Duplicated production operation records')
        if any(o.start > o.end + EPS or o.delivered > o.start + EPS for o in self.operations):
            errors.append('Invalid processing or delivery times')
        if abs(self.makespan - (self.declared_makespan or self.makespan)) > 0.001:
            errors.append(f'Makespan mismatch: CSV {self.makespan}, summary {self.declared_makespan}')
        if self.declared_tardiness is not None and self.due_dates and abs(self.tardiness - self.declared_tardiness) > 0.01:
            errors.append(f'Tardiness mismatch: CSV {self.tardiness}, summary {self.declared_tardiness}')
        is_paper = self.road_model == 'paper_directed_no_capacity'
        edge_sets = {(u, v) for u, v, _ in self.edges} if is_paper else {
            tuple(sorted((u, v))) for u, v, _ in self.edges}
        for seg in self.segments:
            if seg.end <= seg.start - EPS:
                errors.append(f'Negative segment interval: AGV{seg.agv}')
            if ((seg.src, seg.dst) if is_paper else seg.edge) not in edge_sets:
                errors.append(f'Unexpected physical road {seg.src}-{seg.dst}')
        for agv, segments in self._by_agv.items():
            for a, b in zip(segments, segments[1:]):
                if b.start < a.end - EPS:
                    errors.append(f'AGV{agv} uses two edges simultaneously at {b.start}')
                if b.src != a.dst:
                    errors.append(f'AGV{agv} jumps from {a.dst} to {b.src}')
        # The EJOR example has a directed layout without road-edge capacity
        # restrictions. Its overlapping movements are *expected* and exposed
        # in reference_road_overlap_diagnostic.csv, not "validated away".
        all_edges: dict[tuple[str, str], list[Segment]] = {}
        for seg in self.segments:
            all_edges.setdefault(seg.edge, []).append(seg)
        for edge, segments in all_edges.items():
            if is_paper:
                continue
            segments.sort(key=lambda s: (s.start, s.end))
            for a, b in zip(segments, segments[1:]):
                if b.start < a.end - EPS:
                    errors.append(f'Edge {edge} has overlapping use by AGV{a.agv}, AGV{b.agv}')
        for machine in self.machine_labels:
            ops = sorted((o for o in self.operations if o.machine == machine),
                         key=lambda o: o.start)
            for a, b in zip(ops, ops[1:]):
                if b.start < a.end - EPS:
                    errors.append(f'Overlapping machine {machine}: {a.name}, {b.name}')
        byjob: dict[int, list[Operation]] = {}
        for op in self.operations:
            byjob.setdefault(op.job, []).append(op)
        for job, ops in byjob.items():
            ops.sort(key=lambda x: x.index)
            if ops[0].start < self.releases.get(job, 0.) - EPS:
                errors.append(f'J{job} processed before release')
            for a, b in zip(ops, ops[1:]):
                if b.start < a.end - EPS:
                    errors.append(f'Job precedence violated for J{job}')
        for wait in self.waits:
            if wait.end + EPS < wait.start:
                errors.append('Negative waiting interval')
        return errors


def _config(root: Path, case: str) -> tuple[dict, dict[int, float], dict[int, float], int, float]:
    if case == 'paper':
        cfg = json.loads((root / 'data' / 'ejor_2024_example.json').read_text(encoding='utf-8'))
        return cfg, {j['id']: float(j['release']) for j in cfg['jobs']}, {}, 3, float('inf')
    if case in ('small', 'custom'):
        if case == 'custom':
            from src.data.custom_instance import load, CUSTOM_CONFIG
            cfg = load(root / CUSTOM_CONFIG)
        else:
            cfg = json.loads((root / 'data' / 'small_case.json').read_text(encoding='utf-8'))
        dynamic = cfg.get('dynamic_job')
        jobs = list(cfg['jobs']) + ([dynamic] if dynamic else [])
        release = {int(j['id']): float(j['release']) for j in jobs}
        due = {int(j['id']): float(j['due']) for j in jobs}
        arrival_times = [value for value in release.values() if value > 0]
        return cfg, release, due, cfg['machines'], (min(arrival_times) if arrival_times else float('inf'))
    cfg = json.loads((root / 'data' / 'benchmark_scenario.json').read_text(encoding='utf-8'))
    prod = json.loads((root / 'data' / 'brandimarte_mk08.json').read_text(encoding='utf-8'))
    # Same due-date rule as src/fjsp_core.py: release + factor * min work.
    n = cfg['production_jobs'] + 1
    release = {j: 0. for j in range(1, n)}
    release[n] = float(cfg['arrival_time'])
    jobs = list(prod['jobs']) + [prod['jobs'][0]]  # synthetic J21 = Mk08 J1
    due = {j: release[j] + float(cfg['due_factor']) *
           sum(min(float(option['processing']) for option in operation)
               for operation in jobs[j-1]) for j in range(1, n+1)}
    return cfg, release, due, cfg['machines'], float(cfg['arrival_time'])


def _operations(rows: list[dict]) -> list[Operation]:
    result = []
    for r in rows:
        if not r.get('job') and '-' in r.get('operation',''):
            job_label, operation_label = r['operation'].split('-', 1)
        else:
            job_label, operation_label = r['job'], r['operation']
        result.append(Operation(
            job=number_id(job_label), index=number_id(operation_label),
            machine=r['machine'], agv=r.get('agv', ''),
            start=f(r, 'processing_start'), end=f(r, 'processing_end'),
            delivered=f(r, 'delivery_time'),
            committed=f(r, 'commit_time', f(r, 'replay_commit_time')),
        ))
    return result


def _segments(rows: list[dict]) -> list[Segment]:
    return [Segment(agv=number_id(r['agv']), job=number_id(r['job']),
                    operation=number_id(r['operation']), src=r['from'], dst=r['to'],
                    start=f(r, 'enter'), end=f(r, 'leave'), movement=r['movement'])
            for r in rows]


def _trips(rows: list[dict], segs: list[Segment]) -> list[Trip]:
    result = []
    for r in rows:
        agv, job, op = number_id(r['agv']), number_id(r['job']), number_id(r['operation'])
        # No request-ready for rescheduling CSVs. Derive a consistent request
        # start for visualization from dispatch minus logged queue wait.
        dispatch = f(r, 'dispatch_start')
        queued = f(r, 'queue_wait')
        result.append(Trip(job=job, operation=op, agv=agv, pickup=r['pickup'],
                           delivery=r['delivery'], ready=f(r, 'request_ready', dispatch-queued),
                           dispatch=dispatch, delivered=f(r, 'delivery_time'),
                           queue_wait=queued, edge_wait=f(r, 'edge_wait')))
    return result


def _waits_from_segments(rows: list[dict], segs: list[Segment]) -> list[Wait]:
    waits = []
    for r in rows:
        delay = f(r, 'edge_wait_before')
        if delay > EPS:
            waits.append(Wait(number_id(r['agv']), number_id(r['job']),
                              number_id(r['operation']), r['from'],
                              f(r, 'enter') - delay, f(r, 'enter'), 'edge'))
    return waits


def _queue_waits(trips: list[Trip]) -> list[Wait]:
    return [Wait(trip.agv, trip.job, trip.operation, trip.pickup,
                 trip.ready, trip.dispatch, 'queue')
            for trip in trips if trip.queue_wait > EPS]


def available(root: Path) -> list[tuple[str, str, int, str]]:
    """Discover complete input combinations, no invented scenarios."""
    result = []
    for case in ('small', 'benchmark', 'custom'):
        raw = root / 'results' / '.source_data' / case
        for policy in ('fixed', 'reactive', 'traffic_aware'):
            if case == 'small':
                fleets = (2,)
            elif case == 'benchmark':
                fleets = (2, 4)
            else:
                from src.data.custom_instance import CUSTOM_CONFIG
                try:
                    config = json.loads((root / CUSTOM_CONFIG).read_text(encoding='utf-8'))
                    fleets = (int(config['agvs']),)
                except (OSError, ValueError, KeyError, TypeError):
                    fleets = ()
            for agvs in fleets:
                prefix = f'{policy}_{agvs}agv_'
                if all((raw / (prefix + ext + '.csv')).is_file()
                       for ext in ('operations', 'trips', 'edge_segments', 'edge_wait_events')):
                    result.append((case, policy, agvs, 'baseline'))
                if case == 'small':
                    rev = raw / 'rescheduling'
                    if policy == 'reactive' and all((rev / f).is_file() for f in
                        ('before_after_operations.csv', 'rescheduled_agv_trips.csv',
                         'rescheduled_edge_traffic.csv')):
                        result.append((case, policy, agvs, 'rescheduled'))
                else:
                    rev = raw / 'revision'
                    if all((rev / f).is_file() for f in
                           ('replan_operations.csv','replan_agv_trips.csv','replan_edge_traffic.csv')):
                        result.append((case, policy, agvs, 'rescheduled'))
    paper_raw = root / 'results' / '.source_data' / 'paper'
    for mode in ('figure6', 'table3'):
        prefix = f'{mode}_2agv_'
        if all((paper_raw / f'{prefix}{name}.csv').is_file()
               for name in ('operations','trips','edge_segments','edge_wait_events')):
            result.append(('paper', mode, 2, 'baseline'))
    return result


def load_scenario(root: Path, case: str = 'small', policy: str = 'reactive',
                  fleet: int = 2, mode: str = 'baseline') -> Scenario:
    root = Path(root)
    valid = ('small', 'benchmark', 'paper', 'custom')
    policies = ('figure6', 'table3') if case == 'paper' else ('fixed', 'reactive', 'traffic_aware')
    if case not in valid or policy not in policies or mode not in ('baseline', 'rescheduled'):
        raise ValueError('Unknown case / policy / mode')
    if case in ('small','paper') and fleet != 2:
        raise ValueError(f'Invalid fleet size for {case}: {fleet}')
    if case == 'benchmark' and fleet not in (2, 4):
        raise ValueError(f'Invalid fleet size for {case}: {fleet}')
    if case == 'custom' and fleet < 1:
        raise ValueError('AGV fleet must be positive')
    if case == 'custom' and mode != 'baseline':
        raise ValueError('Custom mode currently supports baseline dispatch, not selective rescheduling')
    if case == 'paper' and mode != 'baseline':
        raise ValueError('Published EJOR example has no dynamic rescheduling')
    if (case, policy, fleet, mode) not in available(root):
        raise FileNotFoundError(f'Data not generated for {case}, {policy}, {fleet} AGVs, {mode}')

    cfg, releases, due, machines, event_time = _config(root, case)
    if case == 'custom':
        from src.data.custom_instance import CUSTOM_CONFIG
        settings_path = root / 'results' / '.source_data' / 'custom' / 'settings.csv'
        settings = {r['parameter']: r['value'] for r in read_rows(settings_path)}
        current_hash = hashlib.sha256((root / CUSTOM_CONFIG).read_bytes()).hexdigest()
        if settings.get('config_sha256') != current_hash:
            raise ValueError('Custom instance has changed since CSV generation. '
                             'Run python main.py --case custom again.')
    raw = root / 'results' / '.source_data' / case
    prefix = f'{policy}_{fleet}agv_'
    if case == 'paper':
        raw = root / 'results' / '.source_data' / 'paper'
        prefix = f'{policy}_2agv_'
        ops = _operations(read_rows(raw / (prefix + 'operations.csv')))
        segs = _segments(read_rows(raw / (prefix + 'edge_segments.csv')))
        trips = _trips(read_rows(raw / (prefix + 'trips.csv')), segs)
        waits = []  # No road-edge reservation or online queue-wait model in reference.
        events = []
    elif mode == 'baseline':
        ops = _operations(read_rows(raw / (prefix + 'operations.csv')))
        seg_rows = read_rows(raw / (prefix + 'edge_segments.csv'))
        segs = _segments(seg_rows)
        trips = _trips(read_rows(raw / (prefix + 'trips.csv')), segs)
        waits = [Wait(number_id(r['agv']), number_id(r['job']), number_id(r['operation']),
                      r['wait_at_node'], f(r, 'start'), f(r, 'end'), 'edge')
                 for r in read_rows(raw / (prefix + 'edge_wait_events.csv'))]
        ev_rows = read_rows(raw / (prefix + 'events.csv')) if (raw / (prefix + 'events.csv')).exists() else []
        events = [(f(r, 'time'), r.get('event','')) for r in ev_rows]
    elif case == 'small':
        rev = raw / 'rescheduling'
        ops = _operations([r for r in read_rows(rev / 'before_after_operations.csv')
                           if r.get('schedule','').lower().startswith('after')])
        # The small before/after CSV uses a combined operation label J1-O1.
        seg_rows = read_rows(rev / 'rescheduled_edge_traffic.csv')
        segs = _segments(seg_rows)
        trips = _trips(read_rows(rev / 'rescheduled_agv_trips.csv'), segs)
        waits = _waits_from_segments(seg_rows, segs)
        events = [(event_time, 'dynamic_arrival'), (event_time, 'selective_rescheduling')]
    else:
        rev = raw / 'revision'
        ops = _operations([r for r in read_rows(rev / 'replan_operations.csv')
                           if r['policy'] == policy and int(r['agvs']) == fleet])
        seg_rows = [r for r in read_rows(rev / 'replan_edge_traffic.csv')
                    if r['policy'] == policy and int(r['agvs']) == fleet]
        segs = _segments(seg_rows)
        trips = _trips([r for r in read_rows(rev / 'replan_agv_trips.csv')
                        if r['policy'] == policy and int(r['agvs']) == fleet], segs)
        waits = _waits_from_segments(seg_rows, segs)
        events = [(event_time, 'dynamic_arrival'), (event_time, 'selective_rescheduling')]

    waits.extend(_queue_waits(trips))
    declared_makespan = None
    declared_tardiness = None
    summary_status = ''
    if case == 'paper':
        declared_makespan = 14. if policy == 'figure6' else 13.
        summary_status = 'PUBLISHED SCHEDULE REPLAY, ROAD CAPACITY NOT MODELED'
    elif mode == 'baseline':
        results = raw / 'per_run.csv'
        for r in read_rows(results):
            if r['policy'] == policy and int(r['agvs']) == fleet:
                declared_makespan = f(r, 'makespan')
                declared_tardiness = f(r, 'total_tardiness')
                summary_status = r.get('status','')
                break
    elif case == 'benchmark':
        for r in read_rows(raw / 'revision' / 'replan_comparison.csv'):
            if r['policy'] == policy and int(r['agvs']) == fleet:
                declared_makespan = f(r, 'selected_makespan')
                declared_tardiness = f(r, 'selected_tardiness')
                summary_status = r.get('status','')
                break
    else:
        summary_status = 'PASS (bounded search)'
    if case == 'paper':
        edges = [(str(u), str(v), float(d)) for u,v,d in cfg['directed_roads_figure4']]
    else:
        edges = [(str(u), str(v), float(d) * float(cfg['distance_scale']))
                 for u, v, d in cfg['edges']]
    return Scenario(case, policy, fleet, mode, machines, edges, ops, segs, waits,
                    trips, releases, due, event_time, events,
                    declared_makespan, declared_tardiness, summary_status,
                    machine_names=tuple(cfg['machines']) if case == 'paper' else (),
                    road_model='paper_directed_no_capacity' if case == 'paper' else 'capacity_one')
