"""Core FJSP data structures, benchmark loading, dispatching rules, and validation."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import json
from typing import Dict, List, Tuple

# describe a machine capable of performing a specific operation, along
@dataclass(frozen=True)
class MachineOption:
    machine: int
    processing: float

# define operation of a job
@dataclass
class Operation:
    job: int
    index: int
    options: List[MachineOption]

    @property
    def min_processing(self) -> float:
        return min(option.processing for option in self.options)

    def processing_on(self, machine: int) -> float:
        for option in self.options:
            if option.machine == machine:
                return option.processing
        raise ValueError(f"Machine {machine} is not eligible for J{self.job}-O{self.index}.")


@dataclass
class Job:
    job_id: int
    operations: List[Operation]
    release_time: float = 0.0
    due_date: float | None = None


#represents an instance, a specific case of the problem
@dataclass
class FJSPInstance:
    name: str
    machines: int
    jobs: List[Job]

    @property
    def operations(self) -> List[Operation]:
        return [op for job in self.jobs for op in job.operations]


# identify the stage after is has been scheduled
@dataclass
class ScheduledOperation:
    job: int
    operation: int
    machine: int
    start: float
    end: float
    processing: float


#Load the standardized JSON format used by SchedulingLab/fjsp-instances.
def load_json(path: str | Path, name: str | None = None) -> FJSPInstance:
    path = Path(path)
    raw = json.loads(path.read_text())

    jobs: List[Job] = []
    for job_id, raw_job in enumerate(raw["jobs"], start=1):
        operations = []
        for op_index, raw_operation in enumerate(raw_job, start=1):
            options = [
                MachineOption(machine=int(item["machine"]), processing=float(item["processing"]))
                for item in raw_operation
            ]
            operations.append(Operation(job_id, op_index, options))
        jobs.append(Job(job_id, operations))

    return FJSPInstance(name=name or path.stem, machines=int(raw["machines"]), jobs=jobs)


# this function sets completion deadlines for jobs according to rules defined in the code
def assign_due_dates(jobs: List[Job], factor: float) -> None:
    """Give every job a due date: release + factor * (sum of minimum processing times).

    ``factor`` is an explicit experimental parameter (total-work-content rule);
    transport time is deliberately not included. Jobs keep their existing due
    date when ``factor`` is <= 0.
    """
    if factor <= 0:
        return
    for job in jobs:
        work = sum(op.min_processing for op in job.operations)
        job.due_date = job.release_time + factor * work


# FIFO scheduling
def fifo_dispatch(instance: FJSPInstance) -> List[ScheduledOperation]:
    """Static job-order baseline (despite the name it is NOT event-time FIFO).

    The lowest-numbered unfinished job is always scheduled next, so the jobs are
    effectively scheduled one after another; each operation goes to the machine
    giving the earliest completion. Do not compare this value with the
    event-driven simulator without transport (use the 'no transport' reference).
    """
    return _dispatch(instance, rule="fifo")


# SPT scheduling
def spt_dispatch(instance: FJSPInstance) -> List[ScheduledOperation]:
    """Schedule ready operations by shortest minimum processing time."""
    return _dispatch(instance, rule="spt")


# shared logic for scheduling rules
def _dispatch(instance: FJSPInstance, rule: str) -> List[ScheduledOperation]:
    machine_available = {m: 0.0 for m in range(instance.machines)}
    job_ready = {job.job_id: job.release_time for job in instance.jobs}
    next_operation = {job.job_id: 0 for job in instance.jobs}
    remaining = {job.job_id: list(job.operations) for job in instance.jobs}
    result: List[ScheduledOperation] = []

    while any(remaining.values()):
        ready_jobs = [
            job for job in instance.jobs
            if remaining[job.job_id] and next_operation[job.job_id] < len(job.operations)
        ]
        if rule == "fifo":
            selected_job = min(ready_jobs, key=lambda j: (j.release_time, j.job_id))
        elif rule == "spt":
            selected_job = min(
                ready_jobs,
                key=lambda j: (remaining[j.job_id][0].min_processing, j.job_id),
            )
        else:
            raise ValueError(f"Unknown dispatch rule: {rule}")

        op = remaining[selected_job.job_id][0]

        # Choose the eligible machine that gives the earliest operation completion.
        machine = min(
            op.options,
            key=lambda option: (
                max(job_ready[selected_job.job_id], machine_available[option.machine])
                + option.processing,
                option.machine,
            ),
        )

        start = max(job_ready[selected_job.job_id], machine_available[machine.machine])
        end = start + machine.processing

        result.append(
            ScheduledOperation(
                job=op.job,
                operation=op.index,
                machine=machine.machine,
                start=start,
                end=end,
                processing=machine.processing,
            )
        )

        job_ready[op.job] = end
        machine_available[machine.machine] = end
        remaining[op.job].pop(0)
        next_operation[op.job] += 1

    return result


# check if the schedule is valid
def validate_schedule(instance: FJSPInstance, schedule: List[ScheduledOperation]) -> List[str]:
    """Return all feasibility violations. An empty list means feasible."""
    errors: List[str] = []

    expected = {(op.job, op.index) for op in instance.operations}
    actual = {(item.job, item.operation) for item in schedule}
    if len(actual) != len(schedule):
        errors.append("Duplicate scheduled operations")

    missing = expected - actual
    extra = actual - expected
    if missing:
        errors.append(f"Missing operations: {sorted(missing)}")
    if extra:
        errors.append(f"Unknown operations: {sorted(extra)}")

    by_job: Dict[int, List[ScheduledOperation]] = {}
    by_machine: Dict[int, List[ScheduledOperation]] = {}

    for item in schedule:
        by_job.setdefault(item.job, []).append(item)
        by_machine.setdefault(item.machine, []).append(item)

        op = next((op for op in instance.operations
                   if op.job == item.job and op.index == item.operation), None)
        if op is None:
            continue
        if item.machine not in {option.machine for option in op.options}:
            errors.append(f"J{item.job}-O{item.operation}: ineligible machine {item.machine}.")
        else:
            expected_processing = op.processing_on(item.machine)
            if item.processing != expected_processing:
                errors.append(
                    f"J{item.job}-O{item.operation}: processing time mismatch "
                    f"({item.processing} != {expected_processing})."
                )
        if abs((item.end - item.start) - item.processing) > 1e-9:
            errors.append(f"J{item.job}-O{item.operation}: interval duration mismatch")
        if item.end < item.start:
            errors.append(f"J{item.job}-O{item.operation}: negative duration.")

    job_by_id = {job.job_id: job for job in instance.jobs}
    for job_id, operations in by_job.items():
        operations.sort(key=lambda x: x.operation)
        if job_id in job_by_id and operations and operations[0].start < job_by_id[job_id].release_time - 1e-9:
            errors.append(f"J{job_id}: starts before release time")
        for previous, current in zip(operations, operations[1:]):
            if current.start < previous.end - 1e-9:
                errors.append(
                    f"J{job_id}: precedence violation between O{previous.operation} "
                    f"and O{current.operation}."
                )

    for machine, operations in by_machine.items():
        operations.sort(key=lambda x: x.start)
        for previous, current in zip(operations, operations[1:]):
            if current.start < previous.end - 1e-9:
                errors.append(
                    f"M{machine}: overlap between J{previous.job}-O{previous.operation} "
                    f"and J{current.job}-O{current.operation}."
                )

    return errors


# measure the time taken to complete the entire schedule
def makespan(schedule: List[ScheduledOperation]) -> float:
    return max((item.end for item in schedule), default=0.0)
