"""Bounded event-time re-optimization for the Mk08 + finite-AGV scenario.

This is not a globally optimal integrated FJSPT solver. At the job-arrival
boundary, completed and active production and already started AGV trips are
frozen; material already delivered cannot change machines. Future unstarted
trips can be canceled, and eligible pending production is dispatched anew.
All candidates are replayed with the same edge-capacity validator.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from src.core.metrics import Metrics
from src.simulation.simulation import DynamicSimulator, SimulationResult
from src.routing.transport import EdgeReservation, TransportNetwork
from src.simulation.validation import validate_simulation

EPS = 1e-7


def key(record):
    return (record.job, record.operation)


def commit_times(result):
    return {(e['job'], e['operation']): float(e['time'])
            for e in result.event_log if e.get('event') == 'operation_committed'}


@dataclass
class BenchmarkCandidate:
    policy: str
    agvs: int
    priority: str
    dynamic_machine: Optional[int]
    sim: DynamicSimulator
    result: SimulationResult
    frozen_operations: tuple
    frozen_trips: tuple
    changes: list
    state: dict
    valid: bool = True

    @property
    def score(self):
        m = self.result.metrics
        # Deterministic lexicographic comparison: production first, then traffic.
        return (round(m.makespan, 7), round(m.total_tardiness, 7),
                round(m.edge_wait, 7), round(m.transport_queue_wait, 7))


class BenchmarkReplaySimulator(DynamicSimulator):
    """Dispatch after a freeze boundary without changing performed physical work."""

    def __init__(self, *args, priority: str, forced_machine: Optional[int],
                 delivered: dict, dynamic_job_id: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.replay_priority = priority
        self.forced_machine = forced_machine
        self.delivered = delivered
        self.dynamic_job_id = dynamic_job_id

    def _select_operation(self, ready):
        if self.replay_priority == 'dynamic_first':
            dynamic = [op for op in ready if op.job == self.dynamic_job_id]
            if dynamic:
                return min(dynamic, key=lambda op: op.index)
        elif self.replay_priority == 'earliest_due':
            return min(ready, key=lambda op: (
                self.released_jobs[op.job].due_date, op.job, op.index))
        elif self.replay_priority != 'fifo':
            raise ValueError('Unknown priority')
        return super()._select_operation(ready)

    def _select_machine(self, op):
        k = (op.job, op.index)
        if k in self.delivered:
            machine, _ = self.delivered[k]
            return machine, op.processing_on(machine)
        if k == (self.dynamic_job_id, 1) and self.forced_machine is not None:
            return self.forced_machine, op.processing_on(self.forced_machine)
        return super()._select_machine(op)

    def _perform_transport(self, source, target, ready_time, job, operation):
        k = (job, operation)
        if k in self.delivered:
            machine, old_trip = self.delivered[k]
            if (source, target) != (old_trip.source, old_trip.target) or target != f'M{machine}':
                raise AssertionError('Delivered material cannot change its physical location')
            agv = next(a for a in self.agvs if a.agv_id == old_trip.agv_id)
            loaded_start = (old_trip.loaded_segments[0][2]
                            if old_trip.loaded_segments else old_trip.loaded_end)
            return agv, loaded_start, old_trip.loaded_end, old_trip
        return super()._perform_transport(source, target, ready_time, job, operation)


def _classify(instance, baseline, event_time):
    commits = commit_times(baseline)
    previously = {key(r): r for r in baseline.records
                  if commits.get(key(r), float('inf')) < event_time - EPS}
    trips = {key(t): t for t in baseline.trips if key(t) in previously}
    locked_ops, locked_trips, delivered = {}, {}, {}
    cancellable = []
    for k, rec in previously.items():
        trip = trips.get(k)
        if trip is not None and trip.empty_start < event_time - EPS:
            locked_trips[k] = trip
        if rec.start < event_time - EPS:
            locked_ops[k] = rec
        elif trip is not None and trip.empty_start < event_time - EPS and trip.loaded_end > event_time + EPS:
            # Non-preemptive active AGV transport must reach its destination.
            locked_ops[k] = rec
        elif trip is not None and trip.loaded_end <= event_time + EPS:
            # Already delivered: may reorder processing but not machine/delivery.
            delivered[k] = (rec.machine, trip)
        else:
            # Machine and an unstarted transport decision can be selected again.
            cancellable.append(k)

    for k in delivered:
        if k not in locked_trips:
            raise AssertionError(f'Delivered trip missing from locked trips: {k}')
    return commits, previously, locked_ops, locked_trips, delivered, cancellable


def _agv_physical_position(trips, agv_id, event_time):
    """Return physical node/edge at event, not future reserved destination."""
    tasks = sorted((t for t in trips if t.agv_id == agv_id),
                   key=lambda t: (t.empty_start, t.loaded_end))
    node = 'LU'
    for trip in tasks:
        if trip.empty_start > event_time + EPS:
            break
        for u, v, start, end in trip.empty_segments + trip.loaded_segments:
            if event_time < start - EPS:
                return node
            if start + EPS < event_time < end - EPS:
                return f'{u}->{v} (in transit)'
            if event_time <= start + EPS:
                return u
            node = v
        if event_time < trip.loaded_end - EPS:
            return node
        node = trip.target
    return node


def _replay(instance, dynamic_job, base_sim, base_result, event_time,
            priority, forced_machine):
    commits, previously, locked_ops, locked_trips, delivered, cancellable = _classify(
        instance, base_result, event_time)
    physical_edges = [(u, v, data['distance'])
                      for u, v, data in base_sim.network.graph.edges(data=True)]
    network = TransportNetwork(physical_edges, distance_scale=1.0)
    for trip in locked_trips.values():
        for u, v, start, end in trip.empty_segments + trip.loaded_segments:
            network.reservations[network.edge_key(u, v)].append(
                EdgeReservation(start, end, trip.agv_id))

    sim = BenchmarkReplaySimulator(
        instance, base_result.policy, agv_count=len(base_sim.agvs),
        speed=base_sim.speed, dynamic_job=dynamic_job, dynamic_time=event_time,
        network=network, priority=priority, forced_machine=forced_machine,
        delivered=delivered, dynamic_job_id=dynamic_job.job_id)
    sim.records = list(locked_ops.values())
    sim.trips = list(locked_trips.values())
    # All newly scheduled processing must begin at or after the event boundary.
    sim.machine_available = {m: event_time for m in range(instance.machines)}
    for rec in locked_ops.values():
        sim.machine_available[rec.machine] = max(sim.machine_available[rec.machine], rec.end)

    # Rebuild job readiness from the frozen history; dynamic job will arrive at t.
    sim.completed_jobs.clear()
    sim.in_progress.clear()
    for job in instance.jobs:
        records = sorted((r for r in locked_ops.values() if r.job == job.job_id),
                         key=lambda r: r.operation)
        completed = [r for r in records if r.end <= event_time + EPS]
        active = [r for r in records if r.end > event_time + EPS]
        if active:
            if len(active) != 1 or active[0].operation != len(completed) + 1:
                raise ValueError(f'Invalid frozen operation sequence for J{job.job_id}')
            sim.next_operation[job.job_id] = active[0].operation - 1
            sim.in_progress.add(job.job_id)
        else:
            if [r.operation for r in completed] != list(range(1, len(completed) + 1)):
                raise ValueError(f'Nonconsecutive completed operations for J{job.job_id}')
            sim.next_operation[job.job_id] = len(completed)
            if len(completed) == len(job.operations):
                sim.completed_jobs.add(job.job_id)
        end = max((r.end for r in completed), default=job.release_time)
        sim.job_ready[job.job_id] = max(event_time, end)

    # Already started trips cannot be physically recalled.
    for agv in sim.agvs:
        locked = sorted((t for t in locked_trips.values() if t.agv_id == agv.agv_id),
                        key=lambda t: (t.empty_start, t.loaded_end))
        if locked:
            last = locked[-1]
            agv.node, agv.available_time = last.target, last.loaded_end
            agv.waiting_time = sum(t.queue_wait for t in locked)
            agv.empty_distance = sum(sum(network.graph[u][v]['distance']
                                         for u, v, _, _ in t.empty_segments) for t in locked)
            agv.loaded_distance = sum(sum(network.graph[u][v]['distance']
                                          for u, v, _, _ in t.loaded_segments) for t in locked)

    sim.metrics = Metrics()
    for trip in locked_trips.values():
        sim.metrics.transport_requests += 1
        sim.metrics.transport_queue_wait += trip.queue_wait
        clock = trip.empty_start
        for u, v, start, end in trip.empty_segments + trip.loaded_segments:
            delta = max(0.0, start - clock)
            sim.metrics.edge_wait += delta
            sim.metrics.conflicts += int(delta > EPS)
            clock = end
    for rec in locked_ops.values():
        if rec.agv_id is None and rec.operation > 1:
            sim.metrics.skipped_transports += 1
    for job in instance.jobs:
        if job.job_id in sim.completed_jobs and job.due_date is not None:
            last_end = max(r.end for r in locked_ops.values() if r.job == job.job_id)
            late = max(0.0, last_end - job.due_date)
            sim.metrics.jobs_with_due_date += 1
            sim.metrics.total_tardiness += late
            sim.metrics.tardy_jobs += int(late > EPS)

    sim.events.clear()
    sim.event_counter = 0
    sim._push_event(event_time, 'arrival', dynamic_job.job_id)
    for rec in locked_ops.values():
        if rec.end > event_time + EPS:
            sim._push_event(rec.end, 'operation_complete', rec.job)
    for job in instance.jobs:
        if job.release_time > event_time + EPS:
            sim._push_event(job.release_time, 'initial_job_release', job.job_id)

    # Retain original pre-boundary history for a traceable before/after comparison.
    sim.event_log = [dict(e) for e in base_result.event_log
                     if float(e.get('time', 1e9)) < event_time - EPS]
    sim.event_log.append({'time': event_time, 'event': 'physical_freeze_snapshot',
                          'frozen_operations': sorted(locked_ops),
                          'frozen_trips': sorted(locked_trips),
                          'delivered_mutable': sorted(delivered),
                          'cancellable_committed': sorted(cancellable),
                          'freeze_rule': 'Started trips/operations frozen; delivered work remains at the same machine'})
    result = sim.run()

    old_by_key = {key(r): r for r in base_result.records}
    new_by_key = {key(r): r for r in result.records}
    changes = []
    for k, rec in previously.items():
        new = new_by_key[k]
        if (rec.machine != new.machine or rec.agv_id != new.agv_id or
            abs(rec.start - new.start) > EPS or abs(rec.end - new.end) > EPS):
            changes.append(dict(job=k[0], operation=k[1],
                                before_machine=f'M{rec.machine}', after_machine=f'M{new.machine}',
                                before_start=rec.start, after_start=new.start,
                                before_end=rec.end, after_end=new.end,
                                before_agv=rec.agv_id, after_agv=new.agv_id))
    result.metrics.schedule_changes = len(changes)
    for k, rec in locked_ops.items():
        if new_by_key[k] != rec:
            raise AssertionError(f'Frozen production changed: {k}')
    new_trips = {key(t): t for t in result.trips}
    for k, trip in locked_trips.items():
        if new_trips[k] != trip:
            raise AssertionError(f'Physically started trip changed: {k}')
    errors = validate_simulation(sim, result)
    if errors:
        raise AssertionError(f'Invalid replay: {errors[:8]}')
    state = {
        'event_time': event_time,
        'operations_committed_before_event': len(previously),
        'frozen_operations': len(locked_ops),
        'frozen_trips': len(locked_trips),
        'delivered_mutable': len(delivered),
        'cancellable_committed': len(cancellable),
        'agv_positions': {f'AGV{a.agv_id}': _agv_physical_position(base_result.trips,
                                                  a.agv_id, event_time) for a in base_sim.agvs},
    }
    return BenchmarkCandidate(base_result.policy, len(base_sim.agvs), priority,
                              forced_machine, sim, result,
                              tuple(sorted(locked_ops)), tuple(sorted(locked_trips)),
                              changes, state)


def run_benchmark_replan(instance, dynamic_job, network, *, policy='reactive',
                         agv_count=2, event_time=None):
    """Check 3 dispatch priorities x 2 machine options after the arrival.

    The baseline is a fallback: the selected schedule cannot be worse than it
    under the declared lexicographic objective. Feasible candidates are not
    evidence of global optimality over all feasible integrated schedules.
    """
    if event_time is None:
        event_time = dynamic_job.release_time
    if abs(event_time - dynamic_job.release_time) > EPS:
        raise ValueError('Arrival time mismatch')
    baseline_sim = DynamicSimulator(instance, policy, agv_count=agv_count, speed=1.,
                                    network=network, dynamic_job=dynamic_job,
                                    dynamic_time=event_time)
    baseline = baseline_sim.run()
    initial_errors = validate_simulation(baseline_sim, baseline)
    if initial_errors:
        raise AssertionError(f'Baseline invalid: {initial_errors[:8]}')

    first_op = dynamic_job.operations[0]
    preferred = sorted(first_op.options, key=lambda o: (o.processing, o.machine))
    machines = [o.machine for o in preferred[:2]]
    options = []
    errors = []
    for priority in ('fifo', 'dynamic_first', 'earliest_due'):
        for machine in machines:
            try:
                options.append(_replay(instance, dynamic_job, baseline_sim, baseline,
                                       event_time, priority, machine))
            except (AssertionError, ValueError, RuntimeError) as exc:
                errors.append(dict(priority=priority, dynamic_machine=machine, error=str(exc)))
    if not options:
        raise RuntimeError(f'All benchmark replan trials failed: {errors}')
    # Fallback to actual original baseline if no candidate improves it.
    best = min(options, key=lambda c: c.score)
    chosen = best if best.score < (
        round(baseline.metrics.makespan, 7), round(baseline.metrics.total_tardiness, 7),
        round(baseline.metrics.edge_wait, 7), round(baseline.metrics.transport_queue_wait, 7)) else None
    return baseline_sim, baseline, chosen, options, errors
