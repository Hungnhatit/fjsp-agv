"""GUI data-model and paper-style Gantt regression tests (headless)."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))

from src.data.custom_instance import build, example, validate
from instance_gui import adjust_machines, format_operations, parse_number, save_config
from src.visualization.plotting import draw_gantt, gantt_row_labels
from src.simulation.simulation import DynamicSimulator


class GUICustomInstanceTests(unittest.TestCase):
    def test_add_machine_autoconnects_and_remains_simulatable(self):
        cfg = example()
        warnings = adjust_machines(cfg, 5, default_distance=3)
        self.assertEqual(warnings, [])
        self.assertEqual(cfg['machines'], 5)
        self.assertIn(['LU', 'M3', 3.], cfg['edges'])
        self.assertIn(['LU', 'M4', 3.], cfg['edges'])
        self.assertEqual(validate(cfg), [])

    def test_removing_machine_prunes_options_and_warns(self):
        cfg = example()
        warnings = adjust_machines(cfg, 2)
        self.assertEqual(cfg['machines'], 2)
        self.assertTrue(any('Job 1, operation 2' in item for item in warnings))
        self.assertTrue(any('requires at least one eligible machine' in error for error in validate(cfg)))
        self.assertTrue(all('M2' not in edge[:2] for edge in cfg['edges']))

    def test_numbers_and_operation_description(self):
        self.assertEqual(parse_number('4', 'Machines', positive=True, integer=True), 4)
        self.assertEqual(parse_number('3.5', 'Distance', positive=True), 3.5)
        for value in ('2.2', 'nan', '-2', 'inf', ''):
            with self.subTest(value=value):
                if value in ('2.2', '-2', ''):
                    with self.assertRaises(ValueError):
                        parse_number(value, 'Machines', positive=True, integer=True)
                else:
                    with self.assertRaises(ValueError):
                        parse_number(value, 'Distance', positive=True)
        self.assertEqual(format_operations(example()['jobs'][0]), 'M0:5,M1:7 → M2:4')

    def test_save_rejects_invalid_config_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'custom_instance.json'
            config = example()
            save_config(config, path)
            before = path.read_bytes()
            invalid = copy.deepcopy(config)
            invalid['agvs'] = 0
            with self.assertRaises(ValueError):
                save_config(invalid, path)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(json.loads(path.read_text()), config)

    def test_optional_dynamic_arrival_supported(self):
        cfg = example()
        cfg['dynamic_job'] = None
        self.assertEqual(validate(cfg), [])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'custom.json'
            save_config(cfg, path)
            self.assertIsNone(json.loads(path.read_text())['dynamic_job'])


class GanttLayoutTests(unittest.TestCase):
    def test_exported_gantt_uses_vehicle_rows_first(self):
        instance, dyn, network, cfg = build(example())
        sim = DynamicSimulator(instance, 'reactive', cfg['agvs'], network=network,
                               dynamic_job=dyn, dynamic_time=dyn.release_time)
        result = sim.run()
        self.assertEqual(gantt_row_labels(sim), ['AGV1', 'AGV2', 'M0', 'M1', 'M2'])
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / 'gantt.png'
            draw_gantt(sim, result, image)
            self.assertGreater(image.stat().st_size, 5000)

    def test_pygame_gantt_has_vehicle_lanes_above_machines(self):
        try:
            from src.visualization.pygame_visualizer import gantt_lanes
        except ImportError:
            self.skipTest('Pygame optional dependency unavailable')
        scenario = SimpleNamespace(fleet=3, machine_labels=['M0', 'M1'])
        self.assertEqual(gantt_lanes(scenario), ['V1', 'V2', 'V3', 'M0', 'M1'])


if __name__ == '__main__':
    unittest.main()
