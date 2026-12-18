"""Event-driven FJSP + finite-AGV simulation prototype.

Policies (all obey the same physical edge-reservation rules):

* ``fixed``         - free-flow planning: AGV and route are chosen with the
                      shortest path and travel times that ignore other AGVs'
                      reservations; execution is still subject to reservations.
* ``reactive``      - shortest path; estimates include waiting for reserved edges.
* ``traffic_aware`` - route chosen with an occupancy penalty; estimates include
                      waiting for reserved edges.

All policies use the same operation order (FIFO by job id), the same machine
rule (earliest completion, transport ignored) and the same AGV rule (smallest
estimated delivery time). They differ only in how routes and estimates are made.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import heapq
import time
from typing import Dict, List, Optional, Tuple

from src.core.fjsp_core import FJSPInstance, Job, Operation
from src.core.metrics import Metrics
from src.routing.transport import AGV, TransportNetwork

Segment = Tuple[str, str, float, float]


@dataclass
class OpRecord:
    job: int
    operation: int
    machine: int
    start: float
    end: float
    transport_start: float
    transport_end: float
    agv_id: Optional[int] = None


@dataclass
class TripRecord:
    job: int
    operation: int
    agv_id: int
    source: str
    target: str
    ready: float
    queue_wait: float
    empty_start: float
    empty_segments: List[Segment]
    loaded_segments: List[Segment]
    loaded_end: float


@dataclass
class SimulationResult:
    policy: str
    metrics: Metrics
    records: List[OpRecord]
    trips: List[TripRecord] = field(default_factory=list)
    event_log: List[dict] = field(default_factory=list)


class DynamicSimulator:
    def __init__(
        self,
        instance: FJSPInstance,
        policy: str,
        agv_count: int = 2,
        speed: float = 1.0,
        dynamic_job: Job | None = None,
        dynamic_time: float = 25.0,
        dispatch_rule: str = "fifo",
        distance_scale: float = 1.0 / 3.0,
        network: TransportNetwork | None = None,
        no_transport: bool = False,
        skip_same_machine: bool = True,
        machine_choices: dict[tuple[int, int], int] | None = None,
    ) -> None:
        if speed <= 0:
            raise ValueError("AGV speed must be positive")
        if agv_count < 1 and not no_transport:
            raise ValueError("At least one AGV is required when transport is enabled")
        if dynamic_time < 0:
            raise ValueError("Dynamic arrival time must be nonnegative")
        if policy not in {"fixed", "reactive", "traffic_aware"}:
            raise ValueError("policy must be fixed, reactive, or traffic_aware")

        self.instance = instance
        self.policy = policy
        self.speed = speed
        self.dynamic_job = dynamic_job
        self.dynamic_time = dynamic_time
        self.dispatch_rule = dispatch_rule
        self.no_transport = no_transport
        # Consecutive operations of a job on the same machine need no transport
        # (assumption of Berterottiere et al., 2024).
        self.skip_same_machine = skip_same_machine
        # Optional machine-assignment plan for external optimization methods.
        # Operations not present in this mapping retain the original greedy rule.
        # Do not change dispatch, AGV selection or traffic semantics here.
        self.machine_choices = dict(machine_choices or {})
        all_ops = list(instance.operations)
        if dynamic_job is not None:
            all_ops.extend(dynamic_job.operations)
        eligible = {(op.job, op.index): {x.machine for x in op.options} for op in all_ops}
        for key, machine in self.machine_choices.items():
            if key not in eligible or machine not in eligible[key]:
                raise ValueError(f"Invalid forced machine assignment {key} -> M{machine}")

        self.network = network or TransportNetwork.for_machine_count(
            instance.machines, distance_scale
        )
        self.agvs = [AGV(i + 1) for i in range(agv_count)]
        self.machine_available = {m: 0.0 for m in range(instance.machines)}

        self.released_jobs: Dict[int, Job] = {}
        self.next_operation: Dict[int, int] = {}
        self.in_progress: set[int] = set()
        self.job_ready: Dict[int, float] = {}
        self.completed_jobs: set[int] = set()

        # Each rescheduling trigger records the immutable commitments and
        # candidate operations that can still be decided. This simulator
        # commits each operation once; it does not cancel committed trips.
        self.rescheduling_events = 0
        self.events: List[Tuple[float, int, str, int]] = []
        self.event_counter = 0

        self.metrics = Metrics()
        self.records: List[OpRecord] = []
        self.trips: List[TripRecord] = []
        self.event_log: List[dict] = []

        for job in instance.jobs:
            if job.release_time <= 0:
                self._release_job(job)
            else:
                # Jobs with a later release must enter through an arrival event.
                self._push_event(job.release_time, "initial_job_release", job.job_id)

        # No-op event so that the clock starts at t = 0.
        self._push_event(0.0, "tick", -1)
        if dynamic_job is not None:
            if dynamic_job.job_id in {job.job_id for job in instance.jobs}:
                raise ValueError("Dynamic job ID must differ from existing job IDs")
            if abs(dynamic_job.release_time - dynamic_time) > 1e-9:
                raise ValueError("Dynamic job release_time must match dynamic_time")
            self._push_event(dynamic_time, "arrival", dynamic_job.job_id)

    # ------------------------------------------------------------------ events
    def _push_event(self, time_value: float, event_type: str, job_id: int) -> None:
        self.event_counter += 1
        heapq.heappush(
            self.events, (time_value, self.event_counter, event_type, job_id)
        )

    def _release_job(self, job: Job) -> None:
        if job.job_id in self.released_jobs:
            return
        self.released_jobs[job.job_id] = job
        self.next_operation[job.job_id] = 0
        self.job_ready[job.job_id] = job.release_time

    def _ready_operations(self, now: float) -> List[Operation]:
        ready = []
        for job in self.released_jobs.values():
            if job.job_id in self.completed_jobs or job.job_id in self.in_progress:
                continue
            idx = self.next_operation[job.job_id]
            if idx < len(job.operations) and self.job_ready[job.job_id] <= now + 1e-9:
                ready.append(job.operations[idx])
        return ready

    # selecte the next operation from the ready queue
    # FIFO priorities jobs by their IDs, while SPT selects
    # the operation with the shortest processing time
    # the current experiments use FIFO as the default rule
    def _select_operation(self, ready: List[Operation]) -> Operation:
        if self.dispatch_rule == "fifo":
            return min(ready, key=lambda op: (op.job, op.index))
        if self.dispatch_rule == "spt":
            return min(ready, key=lambda op: (op.min_processing, op.job, op.index))
        raise ValueError("dispatch_rule must be fifo or spt")

    # assign the operation to an eligible machine
    # the selected machine has the earliest estimated completion time
    # considering machine availability and processing duration
    def _select_machine(self, op: Operation) -> Tuple[int, float]:
        key = (op.job, op.index)
        if key in self.machine_choices:
            machine = self.machine_choices[key]
            return machine, op.processing_on(machine)
        option = min(
            op.options,
            key=lambda x: (
                max(self.machine_available[x.machine], self.job_ready[op.job])
                + x.processing,
                x.machine,
            ),
        )
        return option.machine, option.processing

    # --------------------------------------------------------------- transport
    def _reserve_trip(self, agv: AGV, path: List[str], ready_time: float):
        """Reserve a path. Every policy obeys the same reservation rules."""
        earliest = max(ready_time, agv.available_time)
        return self.network.reserve_path(
            path, earliest, agv.agv_id, self.speed, "reactive"
        )

    def _estimate_path_end(
        self, path: List[str], earliest: float
    ) -> Tuple[float, float, int]:
        """Estimate the end of a path. 'fixed' ignores existing reservations."""
        current = earliest
        conflicts = 0
        for u, v in zip(path, path[1:]):
            duration = self.network.graph[u][v]["distance"] / self.speed
            if self.policy == "fixed":
                edge_start = current
            else:
                edge_start = self.network._next_free_time(u, v, current, duration)
                if edge_start > current + 1e-9:
                    conflicts += 1
            current = edge_start + duration
        return current, current - earliest, conflicts

    # assign an AGV to transport the material to its target machine
    # each AGV is evaluated using its estimated delivery time
    # including any required empty and loaded movements
    # the AGV with the earliest estimated delivery is selected
    def _perform_transport(
        self, source: str, target: str, ready_time: float, job: int, operation: int
    ) -> Tuple[AGV, float, float, TripRecord]:
        """Select one AGV, then reserve its empty and loaded legs."""
        candidates = []
        use_traffic = self.policy == "traffic_aware"

        for agv in self.agvs:
            empty_start = max(ready_time, agv.available_time)

            if agv.node == source:
                empty_end = empty_start
                empty_path = [source]
            else:
                empty_path = (
                    self.network.traffic_aware_path(
                        agv.node, source, empty_start, self.speed
                    )
                    if use_traffic
                    else self.network.shortest_path(agv.node, source)
                )
                empty_end, _, _ = self._estimate_path_end(empty_path, empty_start)

            loaded_path = (
                self.network.traffic_aware_path(source, target, empty_end, self.speed)
                if use_traffic
                else self.network.shortest_path(source, target)
            )
            loaded_end, _, _ = self._estimate_path_end(loaded_path, empty_end)

            candidates.append(
                (loaded_end, agv.agv_id, agv, empty_start, empty_path, loaded_path)
            )

        _, _, agv, empty_start, empty_path, loaded_path = min(
            candidates, key=lambda item: (item[0], item[1])
        )

        if agv.node != source:
            _, empty_end, empty_distance, empty_conf, empty_delay, empty_segs = (
                self._reserve_trip(agv, empty_path, empty_start)
            )
        else:
            empty_end, empty_distance, empty_conf, empty_delay, empty_segs = (
                empty_start,
                0.0,
                0,
                0.0,
                [],
            )

        (
            loaded_start,
            loaded_end,
            loaded_distance,
            loaded_conf,
            loaded_delay,
            loaded_segs,
        ) = self._reserve_trip(agv, loaded_path, empty_end)

        # calculate the time a transport request waits for an AGV, waiting occurs when the selected AGV is still busy
        queue_wait = max(0.0, empty_start - ready_time)
        self.metrics.transport_queue_wait += queue_wait
        self.metrics.edge_wait += empty_delay + loaded_delay

        # Accumulate waiting time caused by occupied road edges.
        # Edge waiting may occur during either empty or loaded travel.
        # Unlike queue waiting, the AGV has already started its task.
        self.metrics.conflicts += empty_conf + loaded_conf
        self.metrics.transport_requests += 1

        agv.waiting_time += queue_wait
        agv.empty_distance += empty_distance
        agv.loaded_distance += loaded_distance
        agv.available_time = loaded_end
        agv.node = target

        trip = TripRecord(
            job=job,
            operation=operation,
            agv_id=agv.agv_id,
            source=source,
            target=target,
            ready=ready_time,
            queue_wait=queue_wait,
            empty_start=empty_start,
            empty_segments=empty_segs,
            loaded_segments=loaded_segs,
            loaded_end=loaded_end,
        )
        self.trips.append(trip)
        return agv, loaded_start, loaded_end, trip

    # --------------------------------------------------------------------- run
    def run(self) -> SimulationResult:
        while self.events:
            now = self.events[0][0]

            while self.events and self.events[0][0] <= now + 1e-9:
                event_time, _, event_type, job_id = heapq.heappop(self.events)

                if event_type == "initial_job_release":
                    job = next(j for j in self.instance.jobs if j.job_id == job_id)
                    self._release_job(job)
                    self.event_log.append(
                        {"time": event_time, "event": "job_release", "job": job_id}
                    )

                # handle a new job arriving during the simulation
                # the job becomes available for scheduling at its release time
                elif event_type == "arrival":
                    if self.dynamic_job is not None:
                        self._release_job(self.dynamic_job)
                        self.metrics.arrival_events += 1
                        self.rescheduling_events += 1
                        # This is an arrival trace, not evidence of full rescheduling.
                        self.event_log.append(
                            {
                                "time": event_time,
                                "event": "dynamic_arrival",
                                "job": job_id,
                                "committed_jobs": sorted(self.in_progress),
                                "physically_processing_jobs": sorted(
                                    {
                                        r.job
                                        for r in self.records
                                        if r.start <= event_time + 1e-9
                                        and r.end > event_time + 1e-9
                                    }
                                ),
                                "committed_not_yet_processing_jobs": sorted(
                                    {
                                        r.job
                                        for r in self.records
                                        if r.start > event_time + 1e-9
                                    }
                                ),
                                "committed_operations": len(self.records),
                                "committed_trips": len(self.trips),
                                "freeze_rule": "All committed operations and reservations stay unchanged",
                                "uncommitted_jobs": sorted(
                                    set(self.released_jobs)
                                    - self.completed_jobs
                                    - self.in_progress
                                ),
                                "agv_state": [
                                    {
                                        "id": agv.agv_id,
                                        "reserved_until": agv.available_time,
                                        "reserved_destination": agv.node,
                                    }
                                    for agv in self.agvs
                                ],
                            }
                        )

                elif event_type == "operation_complete":
                    self.event_log.append(
                        {
                            "time": event_time,
                            "event": "operation_complete",
                            "job": job_id,
                            "operation": self.next_operation[job_id] + 1,
                        }
                    )
                    self.in_progress.discard(job_id)
                    self.next_operation[job_id] += 1
                    self.job_ready[job_id] = event_time

                    job = self.released_jobs[job_id]
                    if self.next_operation[job_id] >= len(job.operations):
                        self.completed_jobs.add(job_id)
                        if job.due_date is not None:
                            late = max(0.0, event_time - job.due_date)
                            self.metrics.jobs_with_due_date += 1
                            self.metrics.total_tardiness += late
                            if late > 1e-9:
                                self.metrics.tardy_jobs += 1

            ready = self._ready_operations(now)
            # Reevaluate uncommitted operations using the current system state.
            # This is event-triggered dispatching, not full schedule replacement.
            if any(
                e["event"] == "dynamic_arrival" and abs(e["time"] - now) < 1e-9
                for e in self.event_log[-3:]
            ):
                self.event_log.append(
                    {
                        "time": now,
                        "event": "dispatch_replan",
                        "candidate_operations": [(o.job, o.index) for o in ready],
                        "mutable_scope": "uncommitted operations only",
                    }
                )
            while ready:
                decision_start = time.perf_counter()
                op = self._select_operation(ready)
                machine, processing = self._select_machine(op)

                source = (
                    "LU" if op.index == 1 else self._previous_machine(op.job, op.index)
                )
                target = f"M{machine}"
                same_machine = op.index > 1 and source == target

                if self.no_transport:
                    transport_start = transport_end = self.job_ready[op.job]
                    agv_id = None
                elif self.skip_same_machine and same_machine:
                    transport_start = transport_end = self.job_ready[op.job]
                    agv_id = None
                    self.metrics.skipped_transports += 1
                else:
                    agv, transport_start, transport_end, _ = self._perform_transport(
                        source, target, self.job_ready[op.job], op.job, op.index
                    )
                    agv_id = agv.agv_id

                # start processing only when the material has arrived,
                # and the selected machine is available
                # the operation ends after its required processing time
                operation_start = max(transport_end, self.machine_available[machine])
                operation_end = operation_start + processing

                self.machine_available[machine] = operation_end
                self.in_progress.add(op.job)

                self.records.append(
                    OpRecord(
                        job=op.job,
                        operation=op.index,
                        machine=machine,
                        start=operation_start,
                        end=operation_end,
                        transport_start=transport_start,
                        transport_end=transport_end,
                        agv_id=agv_id,
                    )
                )

                self.event_log.append(
                    {
                        "time": now,
                        "event": "operation_committed",
                        "job": op.job,
                        "operation": op.index,
                        "machine": machine,
                        "processing_start": operation_start,
                        "processing_end": operation_end,
                        "delivery_time": transport_end,
                        "agv": agv_id,
                    }
                )
                self._push_event(operation_end, "operation_complete", op.job)
                self.metrics.decision_time += time.perf_counter() - decision_start
                ready = self._ready_operations(now)

        self.metrics.schedule_changes = 0  # Committed work is never revised.
        self.metrics.dispatch_replans = self.rescheduling_events
        self.metrics.makespan = max((r.end for r in self.records), default=0.0)
        if self.metrics.jobs_with_due_date:
            self.metrics.mean_tardiness = (
                self.metrics.total_tardiness / self.metrics.jobs_with_due_date
            )
        return SimulationResult(
            self.policy, self.metrics, self.records, self.trips, self.event_log
        )

    def _previous_machine(self, job_id: int, operation_index: int) -> str:
        for record in reversed(self.records):
            if record.job == job_id and record.operation == operation_index - 1:
                return f"M{record.machine}"
        raise RuntimeError(
            f"Previous machine for J{job_id}-O{operation_index} was not found."
        )
