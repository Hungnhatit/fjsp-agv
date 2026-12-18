#!/usr/bin/env python3
"""Pygame interface to FJSP/AGV simulation CSV results.

Quick launch:
    python tools/pygame_simulator.py
    python tools/pygame_simulator.py --case benchmark --policy reactive --agvs 2
    python tools/pygame_simulator.py --case benchmark --replanned
    python tools/pygame_simulator.py --check --all

The interface is a time-accurate playback of generated simulator results.
Only the existing simulation modules make scheduling decisions.
"""
from __future__ import annotations
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.visualization.pygame_replay_data import available, load_scenario


def main():
    parser = argparse.ArgumentParser(description='Replay machine/AGV scheduling and physical edge movements')
    parser.add_argument('--case', choices=['small','benchmark','paper','custom'], default='small')
    parser.add_argument('--policy', choices=['fixed','reactive','traffic_aware','figure6','table3'], default=None)
    parser.add_argument('--agvs',type=int,default=None)
    parser.add_argument('--replanned',action='store_true',help='Replay selected rescheduling (requires revision CSVs)')
    parser.add_argument('--speed',type=float,default=None,help='Simulation time units per second')
    parser.add_argument('--at',type=float,default=0.,help='Initial playback time')
    parser.add_argument('--check',action='store_true',help='Verify source data without opening Pygame')
    parser.add_argument('--all',action='store_true',help='With --check: validate all available configurations')
    parser.add_argument('--headless',action='store_true',help='Use SDL dummy display (for screenshots/CI)')
    parser.add_argument('--frames',type=int,default=None,help='Quit viewer automatically after N frames')
    parser.add_argument('--snapshot',action='store_true',help='Save a PNG screenshot of the first rendered frame')
    args=parser.parse_args()
    if args.agvs is None:
        if args.case == 'custom':
            from src.data.custom_instance import load, CUSTOM_CONFIG
            args.agvs = load(ROOT / CUSTOM_CONFIG)['agvs']
        else:
            args.agvs = 2
    if args.agvs < 1:
        parser.error('--agvs must be positive')
    if args.policy is None:
        args.policy = 'figure6' if args.case == 'paper' else 'reactive'
    if args.case == 'paper' and (args.policy not in ('figure6','table3') or args.replanned or args.agvs != 2):
        parser.error('For --case paper use --policy figure6|table3, --agvs 2, without --replanned')
    if args.case != 'paper' and args.policy not in ('fixed','reactive','traffic_aware'):
        parser.error('For Small/Mk08 use --policy fixed|reactive|traffic_aware')
    mode='rescheduled' if args.replanned else 'baseline'
    if args.check:
        targets=available(ROOT) if args.all else [(args.case,args.policy,args.agvs,mode)]
        if not targets:
            parser.error('No generated results found. Run main.py first.')
        failed=0
        for target in targets:
            try:
                scenario=load_scenario(ROOT,*target)
                errors=scenario.validate()
                status='PASS' if not errors else 'FAIL'
                if scenario.case == 'paper':
                    print(f'{status:4} {str(target):67} Ops={len(scenario.operations):3} '
                          f'Vehicle tasks={len(scenario.trips):3} Cmax={scenario.makespan:8.2f} '
                          'Queue=N/A Edge=N/A (reference replay, road capacity NOT enforced)')
                else:
                    print(f'{status:4} {str(target):67} Ops={len(scenario.operations):3} '
                          f'AGV trips={len(scenario.trips):3} Cmax={scenario.makespan:8.2f} '
                          f'Queue={scenario.queue_wait:9.2f} Edge={scenario.edge_wait:8.2f}')
                if errors:
                    failed+=1
                    print('\n'.join('  '+err for err in errors[:10]))
            except (FileNotFoundError,ValueError,KeyError) as exc:
                failed+=1
                print(f'FAIL {target}: {exc}')
        print(f'\nValidated {len(targets)-failed}/{len(targets)} data scenarios.')
        return 1 if failed else 0
    if args.headless:
        os.environ['SDL_VIDEODRIVER']='dummy'
        os.environ.setdefault('SDL_AUDIODRIVER','dummy')
    try:
        import pygame  # noqa: F401
    except ImportError:
        print("Pygame is not installed. In your active .venv, run:\n"
              "  python -m pip install -r requirements-pygame.txt\n"
              "This project uses pygame-ce, imported through the name 'pygame'.",file=sys.stderr)
        return 2
    from src.visualization.pygame_visualizer import Viewer
    try:
        viewer=Viewer(ROOT,args.case,args.policy,args.agvs,mode,args.at,args.speed,
                      headless=args.headless)
        if args.snapshot:
            viewer.draw()
            viewer.screenshot()
        viewer.loop(max_frames=args.frames)
    except (FileNotFoundError,ValueError,RuntimeError) as exc:
        print(f'Cannot display simulation: {exc}',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
