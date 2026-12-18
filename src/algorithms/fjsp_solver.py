"""CP-SAT formulation for a small static FJSP using OR-TOOLS"""

from __future__ import annotations
from dataclasses import dataclass
from typing import List

try:
    from ortools.sat.python import cp_model
except ImportError:
    cp_model = None

from src.core.fjsp_core import FJSPInstance, ScheduledOperation


@dataclass
class SolverResult:
    status: str
    objective: float | None
    schedule: List[ScheduledOperation]
    best_bound: float | None = None
    wall_time: float = 0.0
    time_limit: float = 0.0
    solver_version: str = ""


def _version() -> str:
    try:
        import ortools
        return ortools.__version__
    except Exception:
        return "unknown"


def solve_static_fjsp(instance: FJSPInstance, time_limit: float = 30.0) -> SolverResult:
    """Minimize makespan for the static FJSP.

    Decision variables:
      x[j,o,m] = 1 if operation (j,o) is assigned to machine m
      S[j,o]   = operation start time
      C[j,o]   = operation completion time
      Cmax     = makespan

    Constraints:
      - exactly one eligible machine per operation;
      - operation precedence;
      - no overlap on each machine;
      - makespan definition.
    """
    if cp_model is None:
        raise RuntimeError(
            "OR-Tools is not installed. Run: pip install -r requirements.txt"
        )

    # CP-SAT uses integer time. Reject fractional inputs instead of silently
    # truncating durations and producing a different mathematical model.
    for op in instance.operations:
        for option in op.options:
            if option.processing <= 0 or not float(option.processing).is_integer():
                raise ValueError("CP-SAT baseline requires positive integer processing times")
    if any(job.release_time < 0 or not float(job.release_time).is_integer() for job in instance.jobs):
        raise ValueError("CP-SAT baseline requires nonnegative integer release times")

    model = cp_model.CpModel()

    horizon = int(max((job.release_time for job in instance.jobs), default=0) +
                  sum(max(option.processing for option in op.options)
                      for op in instance.operations))

    starts = {}
    ends = {}
    assignment = {}
    intervals_by_machine = {m: [] for m in range(instance.machines)}

    for op in instance.operations:
        s = model.NewIntVar(0, horizon, f"s_{op.job}_{op.index}")
        e = model.NewIntVar(0, horizon, f"e_{op.job}_{op.index}")
        starts[op.job, op.index] = s
        ends[op.job, op.index] = e

        machine_choices = []
        for option in op.options:
            x = model.NewBoolVar(
                f"x_{op.job}_{op.index}_m{option.machine}"
            )
            interval = model.NewOptionalIntervalVar(
                s,
                int(option.processing),
                e,
                x,
                f"i_{op.job}_{op.index}_m{option.machine}",
            )
            assignment[op.job, op.index, option.machine] = x
            intervals_by_machine[option.machine].append(interval)
            machine_choices.append(x)

        model.AddExactlyOne(machine_choices)

    for job in instance.jobs:
        if job.operations:
            model.Add(starts[job.job_id, job.operations[0].index] >= int(job.release_time))
        for previous, current in zip(job.operations, job.operations[1:]):
            model.Add(
                starts[current.job, current.index]
                >= ends[previous.job, previous.index]
            )

    for machine, intervals in intervals_by_machine.items():
        model.AddNoOverlap(intervals)

    cmax = model.NewIntVar(0, horizon, "cmax")
    for op in instance.operations:
        model.Add(cmax >= ends[op.job, op.index])
    model.Minimize(cmax)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    status = solver.Solve(model)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return SolverResult(
            solver.StatusName(status), None, [], solver.BestObjectiveBound(),
            solver.WallTime(), time_limit, _version(),
        )

    schedule: List[ScheduledOperation] = []
    for op in instance.operations:
        machine = next(
            option.machine
            for option in op.options
            if solver.Value(assignment[op.job, op.index, option.machine])
        )
        schedule.append(
            ScheduledOperation(
                job=op.job,
                operation=op.index,
                machine=machine,
                start=solver.Value(starts[op.job, op.index]),
                end=solver.Value(ends[op.job, op.index]),
                processing=op.processing_on(machine),
            )
        )

    return SolverResult(
        status=solver.StatusName(status),
        objective=solver.ObjectiveValue(),
        schedule=sorted(schedule, key=lambda x: (x.start, x.job, x.operation)),
        best_bound=solver.BestObjectiveBound(),
        wall_time=solver.WallTime(),
        time_limit=time_limit,
        solver_version=_version(),
    )
