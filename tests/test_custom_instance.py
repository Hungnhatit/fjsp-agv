"""Regression tests for user-defined cases and replay compatibility."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0,str(ROOT/'tools'))
from src.data.custom_instance import example, validate, build, load
from src.simulation.simulation import DynamicSimulator
from src.simulation.validation import validate_simulation
from instance_editor import apply, options
from argparse import Namespace
from unittest.mock import patch
from src.visualization.pygame_replay_data import load_scenario, available


class CustomInstanceTests(unittest.TestCase):
    def test_example_valid(self):
        self.assertEqual(validate(example()),[])

    def test_all_policies(self):
        for policy in ('fixed','reactive','traffic_aware'):
            with self.subTest(policy=policy):
                instance,dyn,net,cfg=build(example())
                sim=DynamicSimulator(instance,policy,cfg['agvs'],
                      network=net,dynamic_job=dyn,dynamic_time=dyn.release_time)
                result=sim.run()
                self.assertFalse(validate_simulation(sim,result))
                self.assertEqual(len(result.records),5)

    def test_without_dynamic_job(self):
        cfg=example();cfg['dynamic_job']=None
        instance,dyn,net,_=build(cfg)
        self.assertIsNone(dyn)
        sim=DynamicSimulator(instance,'reactive',cfg['agvs'],network=net)
        result=sim.run()
        self.assertFalse(validate_simulation(sim,result))
        self.assertEqual(len(result.records),4)

    def test_main_custom_without_dynamic_job(self):
        """The full CLI export must support a valid custom case without an arrival."""
        sys.path.insert(0, str(ROOT))
        import main as main_module

        cfg = example()
        cfg['dynamic_job'] = None
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_dir = Path(temp_dir)
            config_file = temp_dir / 'no_dynamic_job.json'
            config_file.write_text(json.dumps(cfg), encoding='utf-8')
            with patch.object(main_module, 'CUSTOM_CONFIG', config_file):
                results = main_module.run_case(
                    'custom', temp_dir / 'csv', make_excel=False,
                    gantt_dir=temp_dir / 'charts',
                )
            self.assertEqual(len(results), 3)
            self.assertTrue(all(r['status'] == 'PASS' for r in results))
            self.assertTrue(all(r['operations'] == 4 for r in results))
            self.assertTrue(all(r['arrival_time'] == 'N/A' for r in results))
            self.assertTrue((temp_dir / 'csv' / 'simulation_results.csv').is_file())

    def test_extra_machine_agv_and_jobs(self):
        cfg=example()
        apply(cfg,Namespace(command='set-machines',count=5,distance=4))
        apply(cfg,Namespace(command='set-agvs',count=3))
        apply(cfg,Namespace(command='add-job',spec='4;0;25;3:2,4:3|1:4'))
        self.assertEqual(validate(cfg),[])
        instance,dyn,network,_=build(cfg)
        sim=DynamicSimulator(instance,'reactive',3,network=network,
              dynamic_job=dyn,dynamic_time=dyn.release_time)
        result=sim.run()
        self.assertFalse(validate_simulation(sim,result))
        self.assertEqual(len(result.records),7)

    def test_multiple_late_releases(self):
        cfg=example()
        apply(cfg,Namespace(command='add-job',spec='4;7;30;2:4'))
        self.assertEqual(validate(cfg),[])
        inst,dyn,net,_=build(cfg)
        sim=DynamicSimulator(inst,'reactive',2,network=net,dynamic_job=dyn,dynamic_time=4)
        result=sim.run()
        self.assertFalse(validate_simulation(sim,result))
        self.assertTrue(any(e['event']=='job_release' for e in result.event_log))

    def test_invalid_roads_and_machine(self):
        cfg=example();cfg['edges']=[['LU','M0',2]]
        self.assertTrue(any('cannot be reached' in x for x in validate(cfg)))
        cfg=example();cfg['jobs'][0]['operations'][0][0]['machine']=100
        self.assertTrue(any('outside' in x for x in validate(cfg)))

    def test_duplicate_job_and_nonpositive_duration(self):
        cfg=example();cfg['dynamic_job']['id']=1
        self.assertTrue(any('duplicated' in x for x in validate(cfg)))
        cfg=example();cfg['jobs'][0]['operations'][0][0]['processing']=0
        self.assertTrue(any('processing time' in x for x in validate(cfg)))

    def test_parse_options(self):
        self.assertEqual(options('M0:5,1:7'),[{'machine':0,'processing':5.},{'machine':1,'processing':7.}])
        with self.assertRaises(ValueError):options('not valid')

    def test_loader_rejects_invalid_file(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'bad.json'
            path.write_text(json.dumps({'machines':-1,'jobs':[],'edges':[]}))
            with self.assertRaises(ValueError):load(path)

    def test_existing_custom_replay(self):
        # The shipped fixture is a computed scenario, not a hand-authored timeline.
        if ('custom','reactive',2,'baseline') not in available(ROOT):
            self.skipTest('Generated CSVs not present')
        sc=load_scenario(ROOT,'custom','reactive',2,'baseline')
        self.assertFalse(sc.validate())
        self.assertEqual(len(sc.operations),5)


if __name__=='__main__':unittest.main()
