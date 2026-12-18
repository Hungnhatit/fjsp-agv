"""Keep the source-package entry points valid after organizing src/."""
from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class SourcePackageStructureTests(unittest.TestCase):
    def test_internal_components_are_importable_from_their_packages(self):
        modules = (
            "src.core.fjsp_core", "src.core.metrics",
            "src.algorithms.fjsp_solver",
            "src.simulation.simulation", "src.simulation.validation",
            "src.simulation.event_rescheduling", "src.simulation.benchmark_rescheduling",
            "src.routing.transport", "src.data.custom_instance",
            "src.data.benchmark_io", "src.data.ejor_paper_example",
            "src.reporting.result_export", "src.reporting.policy_workbooks",
            "src.visualization.plotting", "src.visualization.factory_floor",
            "src.visualization.pygame_replay_data",
        )
        for name in modules:
            with self.subTest(name=name):
                module = importlib.import_module(name)
                self.assertTrue(Path(module.__file__).is_file())

    def test_no_stale_python_modules_at_src_root(self):
        self.assertEqual(list((ROOT / "src").glob("*.py")), [ROOT / "src" / "__init__.py"])

    def test_stable_cli_module_remains_importable_without_display(self):
        # The viewer's pygame dependency is optional, while CLI check mode isn't.
        from tools import pygame_simulator
        self.assertTrue(callable(pygame_simulator.main))


if __name__ == "__main__":
    unittest.main()
