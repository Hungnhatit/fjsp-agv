"""Independent exact exhaustive enumeration for static FJSP (initial 3 jobs only).

No OR-Tools dependency. This validates only the production-only static subproblem.
Run: python -m tools.verification.verify_static_small_exact
"""
from __future__ import annotations
import itertools
import csv
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
sys.path.insert(0, str(ROOT))
from main import build_small
from src.reporting.result_export import write_csv
import networkx as nx


def solve_exact():
    instance, _, _, _ = build_small()
    operations = list(instance.operations)
    job_arcs=[]
    for job in instance.jobs:
        job_arcs.extend(((a.job,a.index),(b.job,b.index))
                        for a,b in zip(job.operations,job.operations[1:]))
    option_sets = [[(opt.machine,float(opt.processing)) for opt in op.options]
                   for op in operations]
    best=None
    tested=0
    feasible=0
    for options in itertools.product(*option_sets):
        assignment={(op.job,op.index):option for op,option in zip(operations,options)}
        by_machine={m:[] for m in range(instance.machines)}
        for op in operations:
            by_machine[assignment[(op.job,op.index)][0]].append((op.job,op.index))
        for machines_orders in itertools.product(*[itertools.permutations(by_machine[m])
                                                   for m in range(instance.machines)]):
            tested+=1
            graph=nx.DiGraph()
            for op in operations:
                graph.add_node((op.job,op.index))
            graph.add_edges_from(job_arcs)
            for order in machines_orders:
                graph.add_edges_from(zip(order,order[1:]))
            if not nx.is_directed_acyclic_graph(graph):
                continue
            feasible+=1
            starts={}
            for node in nx.topological_sort(graph):
                starts[node]=max((starts[pred]+assignment[pred][1]
                                  for pred in graph.predecessors(node)), default=0.)
            cmax=max(starts[node]+assignment[node][1] for node in graph.nodes)
            if best is None or cmax < best["makespan"]-1e-9:
                best={"makespan":cmax,
                      "schedule":[{"job":f"J{job}","operation":f"O{op}",
                                   "machine":f"M{assignment[(job,op)][0]}",
                                   "start":starts[(job,op)],
                                   "end":starts[(job,op)]+assignment[(job,op)][1]}
                                  for job,op in sorted(starts)],
                      "machine_orders":{f"M{m}":[f"J{j}-O{o}" for j,o in order]
                                        for m,order in enumerate(machines_orders)}}
    assert best
    return {"scope":"Static FJSP of the 3 initially available jobs; no AGV, no traffic, no dynamic J4",
            "method":"Exhaustive enumeration of all eligible-machine choices and machine permutations; cyclic schedules discarded",
            "candidate_orderings_tested":tested,"acyclic_orderings":feasible,
            "status":"EXACT_OPTIMUM_BY_ENUMERATION",**best}

if __name__=='__main__':
    data=solve_exact()
    output=ROOT/'results'/'.source_data'/'small'/'revision_evidence'
    output.mkdir(parents=True, exist_ok=True)
    fields=["scope","method","candidate_orderings_tested","acyclic_orderings","status","makespan"]
    write_csv(output/'13_static_exact_reference.csv',
              [{k:data[k] for k in fields}], fields)
    write_csv(output/'13_static_exact_schedule.csv', data['schedule'],
              ["job","operation","machine","start","end"])
    write_csv(output/'13_static_exact_machine_orders.csv',
              [{"machine":machine,"sequence":" -> ".join(ops)}
               for machine,ops in data['machine_orders'].items()],
              ["machine","sequence"])
    (output/'13_static_exact_reference.json').unlink(missing_ok=True)
    print('Exact static FJSP:', data['status'], 'makespan =',data['makespan'])
    print('CSV evidence:',output)
