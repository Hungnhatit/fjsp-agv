"""Regression tests for the top-down layout and scheduled pickup/drop markers.

Pure Python: these tests do not require pygame or a display window.
"""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.visualization.factory_floor import (build_floor_layout, oriented_route,
                           point_on_polyline, recent_moments, transport_moments)
from src.visualization.pygame_replay_data import Segment, Trip


class TestFactoryFloor(unittest.TestCase):
    def test_layout_preserves_exact_roads_and_reverses_undirected_travel(self):
        cases = (
            ('small', 'small_case.json', ['M0','M1','M2']),
            ('benchmark','benchmark_scenario.json',[f'M{i}' for i in range(10)]),
            ('custom','custom_instance.json',['M0','M1','M2']),
        )
        for case, filename, names in cases:
            with self.subTest(case=case):
                cfg = json.loads((ROOT/'data'/filename).read_text())
                layout = build_floor_layout(case,names,cfg['edges'],49,197,887,254)
                self.assertEqual(len(layout['edge_paths']),len(cfg['edges']))
                self.assertEqual(set(layout['nodes']),set(names)|{'LU'})
                for src,dst,_ in cfg['edges']:
                    pts = oriented_route(layout,src,dst)
                    self.assertEqual(pts[0], layout['nodes'][src])
                    self.assertEqual(pts[-1],layout['nodes'][dst])
                    self.assertEqual(oriented_route(layout,dst,src),pts[::-1])
                    self.assertEqual(point_on_polyline(pts,0),layout['nodes'][src])
                    self.assertEqual(point_on_polyline(pts,1),layout['nodes'][dst])

    def test_benchmark_has_all_ten_separate_machine_stations(self):
        cfg = json.loads((ROOT/'data/benchmark_scenario.json').read_text())
        layout = build_floor_layout('benchmark',[f'M{i}' for i in range(10)],
                                    cfg['edges'],49,197,887,254)
        self.assertEqual(len(layout['nodes']),11)
        self.assertEqual(len(layout['edge_paths']),20)
        self.assertEqual(len(set(layout['stations'].values())),11)
        self.assertTrue(layout['dense'])
        self.assertTrue(all(49 <= p[0] <= 936 and 197 <= p[1] <= 451
                            for p in layout['stations'].values()))

    def test_paper_roads_are_directed_no_fabricated_reverse(self):
        cfg = json.loads((ROOT/'data/ejor_2024_example.json').read_text())
        layout = build_floor_layout('paper',['M1','M2','M3'],
                                    cfg['directed_roads_figure4'],49,197,887,254)
        self.assertEqual(len(layout['edge_paths']),len(cfg['directed_roads_figure4']))
        self.assertEqual(oriented_route(layout,'LU','M1')[0],layout['nodes']['LU'])
        with self.assertRaises(KeyError):
            oriented_route(layout,'M1','LU')

    def test_events_derive_from_loaded_segment_not_dispatch_time(self):
        # A job is assigned to AGV1 at t=0, but AGV1 only reaches
        # the pickup location at t=3 after empty movement.
        class Mock:
            segments = [
                Segment(1,2,1,'LU','M0',0,3,'empty'),
                Segment(1,2,1,'M0','M1',3,5,'loaded'),
                Segment(1,2,1,'M1','M2',6,8,'loaded'),
            ]
            trips = [Trip(2,1,1,'M0','M2',0,0,8,0,1)]
        events = transport_moments(Mock())
        self.assertEqual([(x.kind,x.time,x.node) for x in events],
                         [('pickup',3,'M0'),('delivery',8,'M2')])
        self.assertEqual(recent_moments(events,3.5,1),[events[0]])
        self.assertEqual(recent_moments(events,9,1),[events[1]])
        self.assertEqual(recent_moments(events,20,1),[])


if __name__ == '__main__':
    unittest.main()
