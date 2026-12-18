"""Regression tests for the first-stage (machine-only) Tabu research extension."""
import random
import unittest

from main import build_small, build_benchmark
from src.algorithms.tabu_search import MachineAssignmentTabuSearch, fresh_network
from src.experiments.stochastic_travel import perturbed_network, paired_travel_sensitivity
from src.experiments.policy_diagnostics import policy_diagnostics
from src.simulation.simulation import DynamicSimulator
from src.simulation.validation import validate_simulation


class TabuResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.instance, cls.dynamic, cls.network, cls.cfg = build_small()

    def search(self, seed=7):
        return MachineAssignmentTabuSearch(
            self.instance, self.network, dynamic_job=self.dynamic,
            dynamic_time=4, policy="reactive", agv_count=2,
            iterations=12, candidates_per_iteration=12, seed=seed,
        ).run()

    def test_baseline_equivalence_and_best_feasible(self):
        outcome = self.search()
        self.assertAlmostEqual(outcome.baseline.score[0], 19.0)
        self.assertLessEqual(outcome.best.score[0], outcome.baseline.score[0])
        self.assertEqual(validate_simulation(outcome.best.simulator, outcome.best.result), [])

    def test_deterministic_search(self):
        a = self.search()
        b = self.search()
        self.assertEqual(a.best.score, b.best.score)
        self.assertEqual(a.best.choices, b.best.choices)
        self.assertEqual(a.history, b.history)

    def test_forced_machine_ineligible_is_rejected(self):
        with self.assertRaises(ValueError):
            DynamicSimulator(
                self.instance, "reactive", network=fresh_network(self.network),
                dynamic_job=self.dynamic, dynamic_time=4,
                machine_choices={(1, 2): 0},  # O2 only permits M1
            )

    def test_edge_order_preserved_on_clone(self):
        clone = fresh_network(self.network)
        self.assertEqual(clone.edge_definitions, self.network.edge_definitions)
        self.assertEqual(clone.shortest_path("LU", "M2"), self.network.shortest_path("LU", "M2"))

    def test_zero_uncertainty_is_same_instance(self):
        perturbed = perturbed_network(self.network, random.Random(3), 0)
        self.assertEqual(perturbed.edge_definitions, self.network.edge_definitions)

    def test_scenario_based_sensitivity_is_paired_and_repeatable(self):
        out = self.search()
        kwargs = dict(policy="reactive", agvs=2, speed=1.0,
                      dynamic_job=self.dynamic, arrival_time=4,
                      trials=3, uncertainty=0.1, seed=18)
        a = paired_travel_sensitivity(self.instance, self.network, out.best.choices, **kwargs)
        b = paired_travel_sensitivity(self.instance, self.network, out.best.choices, **kwargs)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 3)
        self.assertTrue(all(r["baseline_makespan"] > 0 for r in a))

    def test_benchmark_two_agv_policy_matches_official_baseline(self):
        instance, dynamic, network, _ = build_benchmark(50.0)
        summary, _, _, _ = policy_diagnostics(
            instance, network, fleet=2, dynamic_job=dynamic,
            arrival_time=50.0, speed=1.0,
        )
        for result, expected in zip(summary, [967.6666667, 997.6666667, 1040.0]):
            self.assertAlmostEqual(result["makespan"], expected, places=4)

    def test_policy_diagnostics_baselines(self):
        overall, jobs, operations, report = policy_diagnostics(
            self.instance, self.network, fleet=2, dynamic_job=self.dynamic,
            arrival_time=4, speed=1.0,
        )
        self.assertEqual([row["makespan"] for row in overall], [19, 19, 19])
        self.assertTrue(all(r["validated"] for r in overall))
        self.assertIn("not a causal attribution", report)
        self.assertTrue(jobs and operations)


if __name__ == "__main__":
    unittest.main()
