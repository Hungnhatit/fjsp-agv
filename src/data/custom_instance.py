"""Validated user-defined FJSP/AGV instances using the standard simulation engine."""
from __future__ import annotations

import json
import math
from pathlib import Path

import networkx as nx

from src.core.fjsp_core import FJSPInstance, Job, MachineOption, Operation
from src.routing.transport import TransportNetwork

CUSTOM_CONFIG = Path('data/custom_instance.json')


def example() -> dict:
    """A self-contained, editable example with one dynamic arrival."""
    return {
        'name': 'custom_demo', 'machines': 3, 'agvs': 2,
        'distance_scale': 1.0, 'speed': 1.0,
        'edges': [['LU', 'M0', 2], ['LU', 'M1', 3], ['M0', 'M1', 2], ['M1', 'M2', 2]],
        'jobs': [
            {'id': 1, 'release': 0, 'due': 18, 'operations': [
                [{'machine': 0, 'processing': 5}, {'machine': 1, 'processing': 7}],
                [{'machine': 2, 'processing': 4}]]},
            {'id': 2, 'release': 0, 'due': 17, 'operations': [
                [{'machine': 1, 'processing': 4}],
                [{'machine': 0, 'processing': 3}, {'machine': 2, 'processing': 4}]]},
        ],
        'dynamic_job': {'id': 3, 'release': 4, 'due': 20, 'operations': [
            [{'machine': 0, 'processing': 3}, {'machine': 2, 'processing': 4}]]},
    }


def validate(cfg: dict) -> list[str]:
    """Validate semantics before any simulation; return actionable errors."""
    errors: list[str] = []
    if not isinstance(cfg, dict):
        return ['Configuration must be a JSON object']
    def integer(key: str, minimum: int) -> int | None:
        v = cfg.get(key)
        if isinstance(v, bool) or not isinstance(v, int) or v < minimum:
            errors.append(f'{key} must be an integer >= {minimum}')
            return None
        return v
    machines = integer('machines', 1)
    integer('agvs', 1)
    for key in ('distance_scale', 'speed'):
        v = cfg.get(key, 1)
        if isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) or v <= 0:
            errors.append(f'{key} must be a finite positive number')
    jobs = cfg.get('jobs')
    if not isinstance(jobs, list):
        return errors + ['jobs must be a list of initial jobs']
    dynamic = cfg.get('dynamic_job')
    combined = jobs + ([dynamic] if dynamic is not None else [])
    if not combined:
        errors.append('At least one job is required')
    ids = set()
    for i, job in enumerate(combined):
        label = f'jobs[{i}]' if i < len(jobs) else 'dynamic_job'
        if not isinstance(job, dict):
            errors.append(f'{label} must be an object'); continue
        jid = job.get('id')
        if isinstance(jid, bool) or not isinstance(jid, int) or jid < 1:
            errors.append(f'{label}.id must be a positive integer')
        elif jid in ids:
            errors.append(f'Job ID {jid} is duplicated')
        else:
            ids.add(jid)
        for key in ('release','due'):
            v = job.get(key)
            if isinstance(v, bool) or not isinstance(v, (int,float)) or not math.isfinite(v) or v < 0:
                errors.append(f'{label}.{key} must be a finite nonnegative number')
        if job is dynamic and job.get('release',0) <= 0:
            errors.append('dynamic_job.release must be > 0')
        ops = job.get('operations')
        if not isinstance(ops,list) or not ops:
            errors.append(f'{label}.operations must contain at least one operation'); continue
        for op_idx, options in enumerate(ops,1):
            path = f'{label}.operations[{op_idx}]'
            if not isinstance(options,list) or not options:
                errors.append(f'{path} requires at least one eligible machine'); continue
            seen = set()
            for option in options:
                if not isinstance(option,dict):
                    errors.append(f'{path} machine option must be an object'); continue
                mid = option.get('machine')
                p = option.get('processing')
                if isinstance(mid,bool) or not isinstance(mid,int) or (machines is not None and not 0 <= mid < machines):
                    errors.append(f'{path} has machine {mid!r} outside 0..{machines-1 if machines else "?"}')
                elif mid in seen:
                    errors.append(f'{path} repeats machine M{mid}')
                else:
                    seen.add(mid)
                if isinstance(p,bool) or not isinstance(p,(int,float)) or not math.isfinite(p) or p <= 0:
                    errors.append(f'{path} processing time must be positive and finite')
    if machines is None:
        return errors
    edges = cfg.get('edges')
    if not isinstance(edges,list):
        return errors + ['edges must be a list of [source, target, distance]']
    network = nx.Graph()
    network.add_nodes_from(['LU'] + [f'M{i}' for i in range(machines)])
    expected = set(network.nodes)
    seen_edges = set()
    for i, edge in enumerate(edges):
        if not isinstance(edge,list) or len(edge)!=3:
            errors.append(f'edges[{i}] must be [node, node, distance]'); continue
        a,b,d = edge
        if not isinstance(a,str) or not isinstance(b,str) or a not in expected or b not in expected or a == b:
            errors.append(f'edges[{i}] has invalid endpoints {a!r}, {b!r}'); continue
        if isinstance(d,bool) or not isinstance(d,(int,float)) or not math.isfinite(d) or d <= 0:
            errors.append(f'edges[{i}] distance must be finite and positive'); continue
        key=tuple(sorted((a,b)))
        if key in seen_edges:
            errors.append(f'Duplicate road {a}--{b}'); continue
        seen_edges.add(key)
        network.add_edge(a,b)
    for i in range(machines):
        if not nx.has_path(network, 'LU', f'M{i}'):
            errors.append(f'M{i} cannot be reached from LU through the road network')
    return errors


def load(path: Path) -> dict:
    path = Path(path)
    try:
        cfg = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError(f'Cannot load custom configuration {path}: {exc}') from exc
    errors = validate(cfg)
    if errors:
        raise ValueError('Invalid custom instance:\n - ' + '\n - '.join(errors))
    return cfg


def build(cfg: dict) -> tuple[FJSPInstance, Job | None, TransportNetwork, dict]:
    errors = validate(cfg)
    if errors:
        raise ValueError('Invalid custom instance:\n - ' + '\n - '.join(errors))
    def make_job(j: dict) -> Job:
        return Job(j['id'], [Operation(j['id'], idx, [MachineOption(o['machine'], float(o['processing']))
                       for o in options]) for idx, options in enumerate(j['operations'],1)],
                   float(j['release']), float(j['due']))
    instance=FJSPInstance(str(cfg.get('name','Custom instance')), cfg['machines'],
                          [make_job(j) for j in cfg['jobs']])
    dynamic=make_job(cfg['dynamic_job']) if cfg.get('dynamic_job') is not None else None
    return instance, dynamic, TransportNetwork(cfg['edges'], float(cfg.get('distance_scale',1))), cfg
