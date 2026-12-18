"""Source-grounded tests for EJOR (2024) Table 3 / Figure 6 example."""
import csv
import sys
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data.ejor_paper_example import read_example, shortest_directed_path, validate_table3, make_schedule, export_example
from src.visualization.pygame_replay_data import available, load_scenario


class TestPaperExample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg=read_example(ROOT)
        export_example(ROOT)

    def test_table3_directed_shortest_paths(self):
        validate_table3(self.cfg)
        self.assertEqual(shortest_directed_path(self.cfg,'LU','M2'),(['LU','M1','M2'],4.))
        self.assertEqual(shortest_directed_path(self.cfg,'M2','M1'),(['M2','M3','M1'],3.))
        self.assertEqual(shortest_directed_path(self.cfg,'M1','LU')[1],3.)
        self.assertEqual(shortest_directed_path(self.cfg,'LU','M1')[1],2.)

    def test_figure6_exact_machine_intervals(self):
        s=make_schedule(self.cfg,'figure6')
        self.assertEqual(s.makespan,14.)
        rows={(o['job'],o['operation']): (o['machine'],o['processing_start'],o['processing_end']) for o in s.operations}
        self.assertEqual(rows, {(1,1):('M2',4.,6.), (1,2):('M3',8.,11.),
                                (2,1):('M1',2.,6.), (2,2):('M3',11.,14.)})
        self.assertEqual({(r['job'],r['operation'],r['agv']) for r in s.trips},
                         {(1,1,'AGV1'),(1,2,'AGV2'),(2,1,'AGV2'),(2,2,'AGV1')})

    def test_table3_vs_figure5_discrepancy_explicit(self):
        j1o1=self.cfg['jobs'][0]['operations'][0]
        self.assertEqual(j1o1['eligible_machines']['M2'],1)
        self.assertEqual(self.cfg['published_figures']['figure6_uses_j1_o1_processing_time_on_m2'],2)
        literal=make_schedule(self.cfg,'table3')
        self.assertEqual(literal.makespan,13.)
        self.assertEqual(next(o for o in literal.operations if o['job']==1 and o['operation']==1)['processing_end'],5.)

    def test_overlap_not_mistaken_for_edge_wait(self):
        s=make_schedule(self.cfg,'figure6')
        self.assertEqual([(c['road'],c['start'],c['end']) for c in s.conflicts],
                         [('LU->M1',0.,2.),('M1->M2',2.,4.)])
        self.assertTrue(all(tr['edge_wait']==0 for tr in s.trips))

    def test_reference_scenario_visible_original_ui(self):
        self.assertIn(('paper','figure6',2,'baseline'),available(ROOT))
        for mode,expected in [('figure6',14.),('table3',13.)]:
            scenario=load_scenario(ROOT,'paper',mode,2,'baseline')
            self.assertEqual(scenario.machine_labels,('M1','M2','M3'))
            self.assertEqual(scenario.makespan,expected)
            self.assertEqual(scenario.validate(),[])
            self.assertEqual(len(scenario.trips),4)
            self.assertEqual(scenario.jobs_released(0),2)
            self.assertEqual(scenario.done_jobs(expected),2)
            self.assertEqual(scenario.event_time,float('inf'))
            self.assertEqual(scenario.road_model,'paper_directed_no_capacity')
            self.assertEqual(scenario.position_at(1,1)[0],'moving')
            self.assertEqual(scenario.position_at(2,6.5)[0], 'moving' if mode=='figure6' else 'moving')

    def test_production_precedence_and_machine_capacity(self):
        for mode in ('figure6','table3'):
            s=make_schedule(self.cfg,mode)
            for job in (1,2):
                ops=sorted((o for o in s.operations if o['job']==job),key=lambda o:o['operation'])
                self.assertGreaterEqual(ops[1]['processing_start'],ops[0]['processing_end'])
                for op in ops:
                    self.assertGreaterEqual(op['processing_start'],op['delivery_time'])
            on_m3=sorted((o for o in s.operations if o['machine']=='M3'),key=lambda o:o['processing_start'])
            self.assertGreaterEqual(on_m3[1]['processing_start'],on_m3[0]['processing_end'])

if __name__=='__main__': unittest.main()
