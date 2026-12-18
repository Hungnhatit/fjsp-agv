"""Small-instance event-triggered re-optimization with physical freeze rules.

This is an auditable, bounded look-ahead demonstration, not a general-purpose
integrated FJSPT optimizer. Frozen trips remain reserved through their endings.
A delivered-but-not-started operation may be resequenced on its delivery
machine; undelivered operations can receive a fresh machine/AGV decision.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

from src.core.metrics import Metrics
from src.simulation.simulation import DynamicSimulator, SimulationResult, OpRecord, TripRecord
from src.routing.transport import EdgeReservation, TransportNetwork
from src.simulation.validation import validate_simulation

EPS = 1e-8


def task_key(record):
    return (record.job, record.operation)


@dataclass
class ReschedulingTrial:
    order: str
    j4_machine: int
    simulator: DynamicSimulator
    result: SimulationResult
    changes: list[dict]
    frozen_operations: list[tuple]
    frozen_trips: list[tuple]

    @property
    def score(self):
        m = self.result.metrics
        return (round(m.makespan, 9), round(m.total_tardiness, 9),
                round(m.edge_wait, 9), round(m.transport_queue_wait, 9))


class RescheduledSimulator(DynamicSimulator):
    """Replay after the event, preserving physical commitments from before it."""

    def __init__(self, *args, ordered_first: int, machine_for_j4: int, delivered: dict,
                 **kwargs):
        super().__init__(*args, **kwargs)
        self.ordered_first = ordered_first
        self.machine_for_j4 = machine_for_j4
        self.delivered = delivered

    def _select_operation(self, ready):
        if len(ready) > 1 and any(o.job == self.ordered_first for o in ready):
            return next(o for o in ready if o.job == self.ordered_first)
        return super()._select_operation(ready)

    def _select_machine(self, op):
        key = (op.job, op.index)
        if key in self.delivered:
            machine = self.delivered[key][0]
            return machine, op.processing_on(machine)
        if key == (4, 1):
            return self.machine_for_j4, op.processing_on(self.machine_for_j4)
        return super()._select_machine(op)

    def _perform_transport(self, source, target, ready_time, job, operation):
        key = (job, operation)
        if key in self.delivered:
            machine, trip = self.delivered[key]
            if target != f"M{machine}" or (source, target) != (trip.source, trip.target):
                raise AssertionError('A delivered workpiece cannot teleport to another machine')
            agv = next(a for a in self.agvs if a.agv_id == trip.agv_id)
            loaded_start = trip.loaded_segments[0][2] if trip.loaded_segments else trip.loaded_end
            return agv, loaded_start, trip.loaded_end, trip
        return super()._perform_transport(source, target, ready_time, job, operation)


def _commitment_time(result: SimulationResult) -> dict:
    return {(e['job'], e['operation']): float(e['time'])
            for e in result.event_log if e.get('event') == 'operation_committed'}


def _seed_trial(instance, dynamic_job, baseline_sim, baseline, event_time, order, j4_machine):
    """Reconstruct one immutable physical history and a mutable future from logs."""
    committed_at = _commitment_time(baseline)
    before = {task_key(r): r for r in baseline.records
              if committed_at.get(task_key(r), float('inf')) < event_time - EPS}
    prior_trips = {task_key(t): t for t in baseline.trips if task_key(t) in before}

    locked_ops: Dict[tuple, OpRecord] = {}
    delivered = {}
    locked_trips: Dict[tuple, TripRecord] = {}
    for key, rec in before.items():
        trip = prior_trips.get(key)
        processing_started = rec.start < event_time - EPS
        trip_started = trip is not None and trip.empty_start < event_time - EPS
        if trip_started:
            locked_trips[key] = trip
        if processing_started or (trip_started and trip.loaded_end > event_time + EPS):
            locked_ops[key] = rec
        elif trip is not None and trip.loaded_end <= event_time + EPS:
            # Material is already at the selected machine: may alter its start,
            # but moving it to another machine would require a new physical trip.
            delivered[key] = (rec.machine, trip)
        elif trip is None and rec.start >= event_time - EPS:
            # A future no-transport operation is uncommitted for this replay.
            pass
        elif trip is not None and trip.empty_start >= event_time - EPS:
            # A not-yet-started trip is safely cancellable; its reservations
            # are not carried into the reconstructed network.
            pass
        else:
            raise ValueError(f'Cannot classify physical task at event: {key}')

    # Keep every completed/delivered/active AGV trip, not merely the edges
    # traversed before the event. An already-started trip is nonpreemptive.
    edges = [(u, v, data['distance']) for u, v, data in baseline_sim.network.graph.edges(data=True)]
    network = TransportNetwork(edges, distance_scale=1.0)
    for trip in locked_trips.values():
        for u, v, start, end in trip.empty_segments + trip.loaded_segments:
            network.reservations[network.edge_key(u, v)].append(
                EdgeReservation(start, end, trip.agv_id))

    sim = RescheduledSimulator(
        instance, 'reactive', agv_count=len(baseline_sim.agvs), speed=baseline_sim.speed,
        dynamic_job=dynamic_job, dynamic_time=event_time, network=network,
        ordered_first=order, machine_for_j4=j4_machine, delivered=delivered)
    sim.records = list(locked_ops.values())
    sim.trips = list(locked_trips.values())
    sim.machine_available = {m: 0.0 for m in range(instance.machines)}
    for rec in locked_ops.values():
        sim.machine_available[rec.machine] = max(sim.machine_available[rec.machine], rec.end)

    # Reconstruct status for each initial job. No later decisions from the
    # original complete run are permitted to leak into this replay.
    sim.in_progress.clear()
    sim.completed_jobs.clear()
    for job in instance.jobs:
        past = sorted((r for r in locked_ops.values() if r.job == job.job_id), key=lambda r: r.operation)
        completed = [r for r in past if r.end <= event_time + EPS]
        pending = [r for r in past if r.end > event_time + EPS]
        if pending:
            if len(pending) > 1:
                raise ValueError('More than one frozen unfinished operation per job')
            sim.next_operation[job.job_id] = pending[0].operation - 1
            sim.in_progress.add(job.job_id)
        else:
            sim.next_operation[job.job_id] = len(completed)
            if len(completed) == len(job.operations):
                sim.completed_jobs.add(job.job_id)
        finished_time = max((r.end for r in completed), default=job.release_time)
        sim.job_ready[job.job_id] = max(event_time, finished_time)
        if (job.job_id, sim.next_operation[job.job_id] + 1) in delivered:
            sim.job_ready[job.job_id] = event_time

    sim.metrics = Metrics()
    for trip in locked_trips.values():
        sim.metrics.transport_requests += 1
        sim.metrics.transport_queue_wait += trip.queue_wait
        cursor = trip.empty_start
        for u, v, enter, leave in trip.empty_segments + trip.loaded_segments:
            delta = max(0.0, enter - cursor)
            sim.metrics.edge_wait += delta
            sim.metrics.conflicts += int(delta > EPS)
            cursor = leave
    for job in instance.jobs:
        if job.job_id in sim.completed_jobs and job.due_date is not None:
            end = max(r.end for r in locked_ops.values() if r.job == job.job_id)
            late = max(0.0, end - job.due_date)
            sim.metrics.jobs_with_due_date += 1
            sim.metrics.total_tardiness += late
            sim.metrics.tardy_jobs += int(late > EPS)

    for agv in sim.agvs:
        tasks = sorted((t for t in locked_trips.values() if t.agv_id == agv.agv_id),
                       key=lambda t: (t.empty_start, t.loaded_end))
        if tasks:
            last = tasks[-1]
            agv.node, agv.available_time = last.target, last.loaded_end
            agv.waiting_time = sum(t.queue_wait for t in tasks)
            agv.empty_distance = sum(sum(network.graph[u][v]['distance'] for u, v, _, _ in t.empty_segments)
                                     for t in tasks)
            agv.loaded_distance = sum(sum(network.graph[u][v]['distance'] for u, v, _, _ in t.loaded_segments)
                                      for t in tasks)

    sim.events = []
    sim.event_counter = 0
    # At the boundary, the event is processed before new dispatch decisions.
    sim._push_event(event_time, 'arrival', dynamic_job.job_id)
    for rec in locked_ops.values():
        if rec.end > event_time + EPS:
            sim._push_event(rec.end, 'operation_complete', rec.job)
    for job in instance.jobs:
        if job.release_time > event_time + EPS:
            sim._push_event(job.release_time, 'initial_job_release', job.job_id)

    sim.event_log = [
        {'time': event_time, 'event': 'freeze_snapshot',
         'freeze_rule': 'Physically started trips and operations stay fixed; delivered material stays on its machine',
         'frozen_operations': sorted(locked_ops), 'frozen_trips': sorted(locked_trips),
         'mutable_delivered': sorted(delivered)},
    ]
    for key in sorted(locked_ops):
        sim.event_log.append({'time': committed_at[key], 'event': 'operation_committed',
                              'job': key[0], 'operation': key[1], 'machine': locked_ops[key].machine,
                              'processing_start': locked_ops[key].start,
                              'processing_end': locked_ops[key].end,
                              'agv': locked_ops[key].agv_id})
    return sim, locked_ops, locked_trips, delivered, before


def run_rescheduling(instance, dynamic_job, network, *, event_time=None):
    """Enumerate deterministic, feasible post-arrival alternatives for tiny case.

    Objective: minimize (makespan, total tardiness, edge wait, request wait).
    This is an exhaustive *candidate comparison* for four specified strategies,
    not a proof of optimality over every integrated FJSPT schedule.
    """
    if event_time is None:
        event_time = dynamic_job.release_time
    if dynamic_job.job_id != 4 or len(instance.jobs) != 3 or len(instance.operations) != 5:
        raise ValueError('This bounded rescheduling experiment supports the four-job small instance only')
    baseline_sim = DynamicSimulator(instance, 'reactive', agv_count=2, speed=1.0,
                                    dynamic_job=dynamic_job, dynamic_time=event_time, network=network)
    baseline = baseline_sim.run()
    if validate_simulation(baseline_sim, baseline):
        raise AssertionError('Original baseline is infeasible')
    before = {task_key(r): r for r in baseline.records}
    alternatives = []
    for priority in (2, 4):
        for machine in sorted(o.machine for o in dynamic_job.operations[0].options):
            sim, frozen_ops, frozen_trips, delivered, originally_committed = _seed_trial(
                instance, dynamic_job, baseline_sim, baseline, event_time, priority, machine)
            result = sim.run()
            # The parent simulator is a dispatch baseline, so it sets changes=0;
            # report actual differences to already committed operation decisions.
            changes = []
            for key, old in originally_committed.items():
                new = next((r for r in result.records if task_key(r) == key), None)
                if new is None:
                    raise AssertionError(f'Committed operation disappeared: {key}')
                if (old.machine != new.machine or abs(old.start - new.start) > EPS
                    or abs(old.end - new.end) > EPS or old.agv_id != new.agv_id):
                    changes.append({'job': key[0], 'operation': key[1],
                                    'before_machine': old.machine, 'after_machine': new.machine,
                                    'before_start': old.start, 'after_start': new.start,
                                    'before_end': old.end, 'after_end': new.end})
            result.metrics.schedule_changes = len(changes)
            for key, old in frozen_ops.items():
                new = next(r for r in result.records if task_key(r) == key)
                if (new.machine, new.start, new.end, new.agv_id) != (old.machine, old.start, old.end, old.agv_id):
                    raise AssertionError(f'Frozen operation was changed: {key}')
            if {task_key(t): t for t in result.trips if task_key(t) in frozen_trips} != frozen_trips:
                raise AssertionError('A physically committed transportation trip was changed')
            errors = validate_simulation(sim, result)
            if errors:
                raise AssertionError(f'Infeasible rescheduling trial {priority}/{machine}: {errors}')
            alternatives.append(ReschedulingTrial(
                'J2 first' if priority == 2 else 'J4 first', machine,
                sim, result, changes, sorted(frozen_ops), sorted(frozen_trips)))

    best = min(alternatives, key=lambda t: t.score)
    best.result.event_log.append({'time': event_time, 'event': 'rescheduling_evaluation',
        'candidate_operations': [(2, 1), (4, 1)],
        'mutable_scope': 'J2 processing order on delivered machine M0; J4 machine/AGV decision and subsequent unscheduled work',
        'freeze_rule': 'J1 processing and J3 active transport/processing frozen; all started AGV trips retained',
        'schedule_changes': len(best.changes), 'evaluated_candidates': len(alternatives),
        'selected_order': best.order, 'selected_j4_machine': best.j4_machine})
    return baseline_sim, baseline, best, alternatives
