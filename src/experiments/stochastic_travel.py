"""Scenario-based travel-time sensitivity, NOT a dynamic stochastic AGV model.

A realization samples a fixed set of road traversal times for an entire run.
The same sampled network is used for baseline and tabu decisions (paired tests).
No per-edge/per-trip resampling, learning, or reactive stochastic rescheduling.
"""
from __future__ import annotations

import random
from typing import Mapping

from src.core.fjsp_core import FJSPInstance, Job
from src.routing.transport import TransportNetwork
from src.simulation.simulation import DynamicSimulator
from src.simulation.validation import validate_simulation
from src.algorithms.tabu_search import Assignment


def perturbed_network(template: TransportNetwork, rng: random.Random, uncertainty: float) -> TransportNetwork:
    if not 0 <= uncertainty < 1:
        raise ValueError("uncertainty must be between 0 (inclusive) and 1 (exclusive)")
    edges = [
        (u, v, float(distance) * (1.0 + rng.uniform(-uncertainty, uncertainty)))
        for u, v, distance in template.edge_definitions
    ]
    return TransportNetwork(edges, distance_scale=1)


def paired_travel_sensitivity(
    instance: FJSPInstance, network: TransportNetwork, best_assignment: Mapping[tuple[int, int], int],
    *, policy: str, agvs: int, speed: float, dynamic_job: Job | None, arrival_time: float,
    trials: int, uncertainty: float, seed: int,
) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for index in range(1, trials + 1):
        perturbed = perturbed_network(network, rng, uncertainty)
        metrics = {}
        for method, assignment in (("baseline", None), ("tabu_fixed_assignment", dict(best_assignment))):
            # Independent network for each run: no reservation leakage.
            fresh = TransportNetwork(
                list(perturbed.edge_definitions),
                distance_scale=1.0,
            )
            sim = DynamicSimulator(
                instance, policy, agv_count=agvs, speed=speed, network=fresh,
                dynamic_job=dynamic_job, dynamic_time=arrival_time,
                machine_choices=assignment,
            )
            result = sim.run()
            errors = validate_simulation(sim, result)
            if errors:
                raise ValueError(f"Scenario {index} {method} failed validation: {errors}")
            metrics[method] = result.metrics
        rows.append({
            "trial": index, "relative_road_uncertainty": uncertainty,
            "baseline_makespan": metrics["baseline"].makespan,
            "tabu_makespan": metrics["tabu_fixed_assignment"].makespan,
            "delta_tabu_minus_baseline": metrics["tabu_fixed_assignment"].makespan - metrics["baseline"].makespan,
            "baseline_edge_wait": metrics["baseline"].edge_wait,
            "tabu_edge_wait": metrics["tabu_fixed_assignment"].edge_wait,
        })
    return rows
