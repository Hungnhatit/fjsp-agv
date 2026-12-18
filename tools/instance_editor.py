#!/usr/bin/env python3
"""Create and edit the custom FJSP/AGV instance without hand-editing JSON.

Run `python tools/instance_editor.py` for the interactive menu, or use the
command-line operations for reproducible scripted instance creation.
Launch `python tools/instance_editor.py gui` for the Tkinter desktop editor.
"""
from __future__ import annotations

import argparse
import subprocess
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data.custom_instance import CUSTOM_CONFIG, example, load, validate

FILE = ROOT / CUSTOM_CONFIG


def read_draft() -> dict:
    if not FILE.exists():
        return example()
    try:
        cfg = json.loads(FILE.read_text(encoding='utf-8'))
        if not isinstance(cfg,dict):
            raise ValueError('Root must be an object')
        return cfg
    except (OSError, ValueError) as exc:
        raise ValueError(f'Cannot read {FILE}: {exc}') from exc


def write(cfg: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(cfg,indent=2,ensure_ascii=False) + '\n', encoding='utf-8')
    tmp.replace(FILE)
    print(f'Saved: {FILE.relative_to(ROOT)}')


def options(text: str) -> list[dict]:
    """Parse '0:5,1:7' as machine/processing alternatives."""
    result=[]
    try:
        for part in text.split(','):
            machine, duration = part.strip().split(':',1)
            result.append({'machine':int(machine.removeprefix('M').removeprefix('m')),
                           'processing':float(duration)})
    except (ValueError, AttributeError) as exc:
        raise ValueError('Use machine:processing pairs, for example 0:5,1:7') from exc
    if not result:
        raise ValueError('At least one machine option is needed')
    return result


def add_job(cfg: dict, spec: str, dynamic: bool=False) -> None:
    """Format: '3;4;20;0:5,1:7|2:4' (id;release;due;operations)."""
    try:
        jid, release, due, operation_text = spec.split(';',3)
        job = {'id':int(jid),'release':float(release),'due':float(due),
               'operations':[options(x) for x in operation_text.split('|')]}
    except (ValueError, KeyError) as exc:
        raise ValueError('Use id;release;due;op1|op2, e.g. 3;4;20;0:5,1:7|2:4') from exc
    if dynamic:
        cfg['dynamic_job']=job
    else:
        cfg.setdefault('jobs',[]).append(job)


def apply(cfg: dict, args: argparse.Namespace) -> bool:
    action = args.command
    if action == 'reset':
        cfg.clear(); cfg.update(example()); return True
    if action == 'set-machines':
        n = args.count
        if n < 1: raise ValueError('Machine count must be >= 1')
        old = cfg['machines']; cfg['machines']=n
        # Automatically attach each new machine to LU for connectivity.
        for m in range(old,n):
            cfg['edges'].append(['LU',f'M{m}', float(args.distance)])
        if n < old:
            names={f'M{i}' for i in range(n)}|{'LU'}
            cfg['edges']=[e for e in cfg['edges'] if e[0] in names and e[1] in names]
            for j in cfg['jobs']+([cfg['dynamic_job']] if cfg.get('dynamic_job') else []):
                for op in j['operations']:
                    op[:]=[x for x in op if x['machine'] < n]
            print('Warning: options for removed machines were deleted; run validate.')
        return True
    if action == 'set-agvs':
        cfg['agvs']=args.count; return True
    if action == 'set-speed':
        cfg['speed']=args.value; return True
    if action == 'set-scale':
        cfg['distance_scale']=args.value; return True
    if action == 'set-name':
        cfg['name']=args.name; return True
    if action == 'add-road':
        if args.source == args.target: raise ValueError('Road endpoints must differ')
        road={args.source,args.target}
        cfg['edges']=[e for e in cfg['edges'] if {e[0],e[1]}!=road]
        cfg['edges'].append([args.source,args.target,float(args.distance)])
        return True
    if action == 'remove-road':
        before=len(cfg['edges'])
        cfg['edges']=[e for e in cfg['edges'] if {e[0],e[1]}!={args.source,args.target}]
        if len(cfg['edges'])==before: raise ValueError('No matching road')
        return True
    if action in ('add-job','set-dynamic'):
        add_job(cfg,args.spec,dynamic=action=='set-dynamic'); return True
    if action == 'clear-dynamic':
        cfg['dynamic_job']=None; return True
    if action == 'remove-job':
        before=len(cfg['jobs']); cfg['jobs']=[j for j in cfg['jobs'] if j['id']!=args.job_id]
        if len(cfg['jobs'])==before:
            if cfg.get('dynamic_job') and cfg['dynamic_job']['id']==args.job_id:
                cfg['dynamic_job']=None
            else: raise ValueError(f'Job {args.job_id} not found')
        return True
    if action == 'add-operation':
        for j in cfg['jobs'] + ([cfg['dynamic_job']] if cfg.get('dynamic_job') else []):
            if j['id']==args.job_id:
                j['operations'].append(options(args.options));return True
        raise ValueError(f'Job {args.job_id} not found')
    if action == 'set-operation':
        for j in cfg['jobs'] + ([cfg['dynamic_job']] if cfg.get('dynamic_job') else []):
            if j['id']==args.job_id:
                if args.operation < 1 or args.operation > len(j['operations']):
                    raise ValueError('Operation index outside range')
                j['operations'][args.operation-1]=options(args.options)
                return True
        raise ValueError(f'Job {args.job_id} not found')
    if action == 'import':
        source=Path(args.path).expanduser()
        loaded=json.loads(source.read_text(encoding='utf-8'))
        errs=validate(loaded)
        if errs: raise ValueError('Imported file is invalid:\n - '+'\n - '.join(errs))
        cfg.clear();cfg.update(loaded);return True
    if action == 'export':
        dst=Path(args.path).expanduser()
        dst.parent.mkdir(parents=True,exist_ok=True)
        dst.write_text(json.dumps(cfg,indent=2)+'\n',encoding='utf-8')
        print(f'Exported {dst}')
        return False
    if action == 'validate':
        errs=validate(cfg)
        print('PASS: custom instance is valid' if not errs else 'FAIL:\n - '+'\n - '.join(errs))
        return False
    if action == 'show':
        print(json.dumps(cfg,indent=2)); return False
    raise ValueError(f'Unknown action {action}')


def interactive() -> None:
    print('Custom FJSP–AGV instance editor (type q to quit)')
    print('Changes are saved to data/custom_instance.json after every command.')
    choices = {
        '1':('set-machines',['count','distance']),
        '2':('set-agvs',['count']),
        '3':('add-job',['spec']),
        '4':('set-dynamic',['spec']),
        '5':('add-operation',['job_id','options']),
        '6':('set-operation',['job_id','operation','options']),
        '7':('add-road',['source','target','distance']),
        '8':('remove-road',['source','target']),
        '9':('remove-job',['job_id']),
        '10':('clear-dynamic',[]),
        '11':('validate',[]),
        '12':('show',[]),
        '13':('reset',[]),
        '14':('set-name',['name']),
        '15':('set-speed',['value']),
        '16':('set-scale',['value']),
        '17':('run',[]),
        '18':('view',[]),
        '19':('gui',[]),
    }
    while True:
        print('\n'+' | '.join(f'{k} {v[0]}' for k,v in choices.items()))
        value=input('Choice (q to quit): ').strip().lower()
        if value in ('q','quit','exit',''): break
        if value not in choices:
            print('Unknown choice.'); continue
        action,fields=choices[value]
        if action in ('run','view','gui'):
            cmd = ([sys.executable, 'main.py', '--case', 'custom'] if action=='run' else
                   [sys.executable, 'tools/instance_gui.py'] if action=='gui' else
                   [sys.executable, 'tools/pygame_simulator.py', '--case', 'custom'])
            print('Running:', ' '.join(cmd))
            subprocess.run(cmd, cwd=ROOT, check=False)
            continue
        kw={'command':action}
        try:
            for field in fields:
                label = {'spec':'id;release;due;0:5,1:7|2:4',
                     'options':'machine:processing, e.g. 0:5,1:7'}.get(field,field)
                raw=input(f'{label}: ').strip()
                kw[field]=int(raw) if field in ('count','job_id','operation') else (
                    float(raw) if field in ('distance','value') else raw)
        except ValueError as exc:
            print(f'Invalid numeric input: {exc}')
            continue
        try:
            cfg=read_draft()
            changed=apply(cfg,argparse.Namespace(**kw))
            if changed:
                write(cfg)
                errors=validate(cfg)
                if errors:
                    print('Draft needs attention:\n - '+'\n - '.join(errors))
        except (ValueError,OSError) as exc:
            print(f'ERROR: {exc}')


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command')
    for name in ('reset','clear-dynamic','validate','show','gui'):
        commands.add_parser(name)
    p=commands.add_parser('set-machines');p.add_argument('count',type=int);p.add_argument('--distance',type=float,default=5)
    p=commands.add_parser('set-agvs');p.add_argument('count',type=int)
    for name in ('set-speed','set-scale'):
        p=commands.add_parser(name);p.add_argument('value',type=float)
    p=commands.add_parser('set-name');p.add_argument('name')
    for name in ('add-road','remove-road'):
        p=commands.add_parser(name);p.add_argument('source');p.add_argument('target')
        if name=='add-road':p.add_argument('distance',type=float)
    for name in ('add-job','set-dynamic'):
        p=commands.add_parser(name);p.add_argument('spec',help='id;release;due;0:5,1:7|2:4')
    p=commands.add_parser('remove-job');p.add_argument('job_id',type=int)
    p=commands.add_parser('add-operation');p.add_argument('job_id',type=int);p.add_argument('options')
    p=commands.add_parser('set-operation');p.add_argument('job_id',type=int);p.add_argument('operation',type=int);p.add_argument('options')
    for name in ('import','export'):
        p=commands.add_parser(name);p.add_argument('path')
    args=parser.parse_args()
    if args.command is None:
        interactive();return 0
    if args.command == 'gui':
        return subprocess.call([sys.executable, 'tools/instance_gui.py'], cwd=ROOT)
    try:
        cfg=read_draft()
        changed=apply(cfg,args)
        if changed:
            write(cfg)
            errs=validate(cfg)
            if errs:
                print('Draft is not yet valid:\n - '+'\n - '.join(errs))
        return 1 if args.command=='validate' and validate(cfg) else 0
    except (ValueError,OSError) as exc:
        parser.exit(2,f'ERROR: {exc}\n')


if __name__=='__main__':
    raise SystemExit(main())
