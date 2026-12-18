"""First-stage Tabu Search for machine assignment in Dynamic FJSP–AGV.

NOT a reproduction of the paper's integrated Tabu Search: operation/vehicle
sequencing stays under the event-driven dispatch heuristic. Every candidate
machine assignment is re-evaluated *from t=0* using a fresh simulator/network,
with AGV routes and edge reservations rebuilt. This is offline full-horizon
optimization with release times, not online freeze-safe rescheduling.
"""
from __future__ import annotations

from dataclasses import dataclass
import random
import time
from typing import Optional

from src.core.fjsp_core import FJSPInstance, Job
from src.routing.transport import TransportNetwork
from src.simulation.simulation import DynamicSimulator, SimulationResult
from src.simulation.validation import validate_simulation

OpKey = tuple[int, int]
Assignment = dict[OpKey, int]
Score = tuple[float, float, float, float]


def fresh_network(template: TransportNetwork) -> TransportNetwork:
    """Create an unreserved network with the template's actual scaled distances."""
    return TransportNetwork(
        list(template.edge_definitions),
        distance_scale=1.0,
    )


@dataclass
class EvaluatedSchedule:
    choices: Assignment
    simulator: DynamicSimulator
    result: SimulationResult
    score: Score


@dataclass
class TabuOutcome:
    baseline: EvaluatedSchedule
    best: EvaluatedSchedule
    history: list[dict]
    evaluated: int
    elapsed_seconds: float
    feasible_candidates: int
    name: str = "Machine-assignment Tabu Search (first stage)"


class MachineAssignmentTabuSearch:
    """Search one-operation machine reassignments, evaluated via full AGV replay."""

    def __init__(
        self,
        instance: FJSPInstance,
        network: TransportNetwork,
        *,
        policy: str = "reactive",
        agv_count: int = 2,
        speed: float = 1.0,
        dynamic_job: Optional[Job] = None,
        dynamic_time: float = 0.0,
        dispatch_rule: str = "fifo",
        iterations: int = 12,
        candidates_per_iteration: int = 16,
        tabu_tenure: int = 5,
        seed: int = 7,
    ) -> None:
        if iterations < 1 or candidates_per_iteration < 1 or tabu_tenure < 1:
            raise ValueError("iterations, candidates_per_iteration and tabu_tenure must be positive")
        self.instance = instance
        self.network = network
        self.policy = policy
        self.agv_count = agv_count
        self.speed = speed
        self.dynamic_job = dynamic_job
        self.dynamic_time = dynamic_time
        self.dispatch_rule = dispatch_rule
        self.iterations = iterations
        self.candidates_per_iteration = candidates_per_iteration
        self.tabu_tenure = tabu_tenure
        self.seed = seed
        all_ops = instance.operations + (list(dynamic_job.operations) if dynamic_job else [])
        self.eligible = {
            (op.job, op.index): sorted({option.machine for option in op.options})
            for op in all_ops
        }
        if len(self.eligible) != len(all_ops):
            raise ValueError("Duplicate operation identifiers in the optimization input")
        self.cache: dict[tuple[int, ...], EvaluatedSchedule] = {}

    def _key(self, choices: Assignment) -> tuple[int, ...]:
        return tuple(choices[op] for op in sorted(self.eligible))

    @staticmethod
    def _score(result: SimulationResult) -> Score:
        m = result.metrics
        # Lexicographic: makespan dominates all secondary objectives.
        return (round(m.makespan, 8), round(m.total_tardiness, 8),
                round(m.edge_wait, 8), round(m.transport_queue_wait, 8))

    def _evaluate(self, choices: Assignment) -> EvaluatedSchedule:
        key = self._key(choices)
        if key in self.cache:
            return self.cache[key]
        simulator = DynamicSimulator(
            self.instance,
            self.policy,
            agv_count=self.agv_count,
            speed=self.speed,
            dynamic_job=self.dynamic_job,
            dynamic_time=self.dynamic_time,
            dispatch_rule=self.dispatch_rule,
            network=fresh_network(self.network),
            machine_choices=choices,
        )
        result = simulator.run()
        errors = validate_simulation(simulator, result)
        if errors:
            raise ValueError("Invalid candidate schedule: " + "; ".join(errors))
        evaluation = EvaluatedSchedule(dict(choices), simulator, result, self._score(result))
        self.cache[key] = evaluation
        return evaluation

    def run(self) -> TabuOutcome:
        started = time.perf_counter()
        self.cache.clear()
        # Baseline is evaluated without forcing machine assignments.
        sim = DynamicSimulator(
            self.instance, self.policy, agv_count=self.agv_count, speed=self.speed,
            network=fresh_network(self.network), dynamic_job=self.dynamic_job,
            dynamic_time=self.dynamic_time, dispatch_rule=self.dispatch_rule,
        )
        baseline_result = sim.run()
        errors = validate_simulation(sim, baseline_result)
        if errors:
            raise ValueError("Baseline is infeasible: " + "; ".join(errors))
        baseline_choices = {(r.job, r.operation): r.machine for r in baseline_result.records}
        baseline = EvaluatedSchedule(baseline_choices, sim, baseline_result, self._score(baseline_result))
        self.cache[self._key(baseline_choices)] = baseline
        current = baseline
        best = baseline
        tabu_until: dict[tuple[OpKey, int], int] = {}
        rng = random.Random(self.seed)
        history = [{"iteration": 0, "current_makespan": current.score[0],
                    "best_makespan": best.score[0], "move": "baseline",
                    "evaluations": len(self.cache)}]

        for iteration in range(1, self.iterations + 1):
            # Candidate move = change exactly one production operation to a
            # different eligible machine; the simulator rebuilds AGV decisions.
            moves = [(op, alternative)
                     for op in sorted(self.eligible)
                     for alternative in self.eligible[op]
                     if alternative != current.choices[op]]
            rng.shuffle(moves)
            moves = moves[:self.candidates_per_iteration]
            selected = None
            for op, alternative in moves:
                neighbor = dict(current.choices)
                previous_machine = neighbor[op]
                neighbor[op] = alternative
                evaluated = self._evaluate(neighbor)
                # Reverse change to previous_machine is tabu for a fixed tenure.
                # Aspiration: a globally improving move may override tabu.
                blocked = tabu_until.get((op, alternative), 0) > iteration
                if blocked and not (evaluated.score < best.score):
                    continue
                rank = (evaluated.score, op, alternative)
                if selected is None or rank < selected[0]:
                    selected = (rank, evaluated, op, previous_machine, alternative)
            if selected is None:
                history.append({"iteration": iteration, "current_makespan": current.score[0],
                                "best_makespan": best.score[0], "move": "no_admissible_move",
                                "evaluations": len(self.cache)})
                break
            _, current, op, previous_machine, alternative = selected
            tabu_until[(op, previous_machine)] = iteration + self.tabu_tenure + 1
            if current.score < best.score:
                best = current
            history.append({
                "iteration": iteration,
                "current_makespan": current.score[0],
                "best_makespan": best.score[0],
                "move": f"J{op[0]}-O{op[1]}: M{previous_machine} -> M{alternative}",
                "evaluations": len(self.cache),
            })
        return TabuOutcome(baseline, best, history, len(self.cache),
                           time.perf_counter() - started, len(self.cache))
