"""Regression tests for trace-based small-instance revision evidence."""
from __future__ import annotations
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'tools'))

from tools.experiments.build_small_worked_example import build, simulate, agv_state_at, controlled_policy_comparison
from tools.verification.verify_static_small_exact import solve_exact


class WorkedExampleEvidenceTests(unittest.TestCase):
    def test_static_small_exact_optimum(self):
        proof=solve_exact()
        self.assertEqual(proof['status'],'EXACT_OPTIMUM_BY_ENUMERATION')
        self.assertEqual(proof['makespan'],9)
        self.assertEqual(len(proof['schedule']),5)

    def test_precise_event_state_and_metrics(self):
        with tempfile.TemporaryDirectory() as dirname:
            result=build(Path(dirname))
            state=result['t4_snapshot']
            self.assertEqual(state['ongoing_processing'], ['J1-O1 on M0 [2,7]'])
            self.assertEqual(len(state['committed_unstarted_processing']), 2)
            self.assertEqual(state['jobs_in_loaded_transit_at_event'], [])
            self.assertEqual([x['physical_node_at_boundary'] for x in state['physical_agv_states']],
                             ['M0','M0'])
            self.assertEqual(len(state['prior_reserved_future_edges']),3)
            metrics=result['metrics']
            self.assertEqual(metrics['makespan'],19)
            self.assertEqual(metrics['total_tardiness'],12)
            self.assertEqual(metrics['request_queue_wait'],5)
            self.assertEqual(metrics['edge_wait'],6)
            self.assertEqual(metrics['delayed_edge_entries'],3)
            self.assertEqual(metrics['schedule_changes'],0)
            with (Path(dirname)/'11_independent_validation.csv').open(encoding='utf-8-sig',newline='') as f:
                checks=list(csv.DictReader(f))
            self.assertTrue(checks)
            self.assertTrue(all(row['status']=='PASS' for row in checks))
            self.assertEqual(len([row for row in checks if row['check']=='frozen_commitment']),3)
            with (Path(dirname)/'10_physical_state_at_t4.csv').open(encoding='utf-8-sig',newline='') as f:
                snapshot_rows=list(csv.DictReader(f))
            agv_rows=[r for r in snapshot_rows if r['category']=='agv_physical']
            self.assertEqual({r['item']:r['node'] for r in agv_rows},{'AGV1':'M0','AGV2':'M0'})
            self.assertTrue((Path(dirname)/'12_event_log.csv').exists())
            self.assertFalse(list(Path(dirname).glob('*.json')))
            with (Path(dirname)/'03_post_arrival_decisions.csv').open(encoding='utf-8-sig') as f:
                rows=list(csv.DictReader(f))
            self.assertEqual({(r['job'],r['operation']) for r in rows},
                             {('J4','O1'),('J1','O2'),('J3','O2')})
            self.assertTrue((Path(dirname)/'01_before_after_machine_schedule.png').exists())
            self.assertTrue((Path(dirname)/'02_agv_physical_segment_timeline.png').exists())
            self.assertTrue((Path(dirname)/'03_event_snapshot_t4.png').exists())

    def test_same_state_route_policy_divergence(self):
        rows=controlled_policy_comparison()
        self.assertEqual(rows[0]['route'], 'M0 -> M1 -> M2')
        self.assertEqual(rows[1]['route'], 'M0 -> LU -> M1 -> M2')
        self.assertEqual(rows[0]['reserved_edge'],rows[1]['reserved_edge'])


if __name__=='__main__':
    unittest.main()
