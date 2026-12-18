"""Benchmark Mk08 revision experiments: safe event replan and sensitivity.

Run after baseline export, or standalone (baseline policy workbooks are created
by main.py). Workbook sheets are appended to fixed/reactive/traffic_aware.xlsx;
normalized CSV evidence lives under results/.source_data/benchmark/revision/.
No research claim of global optimization, node-collision safety or deadlocks.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from main import POLICIES, build_benchmark
from src.simulation.benchmark_rescheduling import run_benchmark_replan, key
from src.simulation.simulation import DynamicSimulator
from src.routing.transport import TransportNetwork
from src.simulation.validation import validate_simulation
from src.reporting.result_export import flatten_transport, write_csv, read_csv


BENCHMARK_SHEETS = (
    'Replan_Compare', 'Replan_Candidates', 'Replan_Changes',
    'Replan_Operations', 'Replan_AGV_Trips', 'Replan_Edge_Traffic',
    'Event_State', 'Sensitivity', 'Replan_Validation',
)


def metric_row(metrics):
    return {
        'makespan': round(metrics.makespan, 6),
        'total_tardiness': round(metrics.total_tardiness, 6),
        'queue_wait': round(metrics.transport_queue_wait, 6),
        'edge_wait': round(metrics.edge_wait, 6),
        'delayed_entries': metrics.conflicts,
        'requests': metrics.transport_requests,
    }


def _operation_rows(result, agvs, policy, event_time, prior_keys):
    commit = {(e['job'], e['operation']): float(e['time']) for e in result.event_log
              if e.get('event') == 'operation_committed'}
    rows = []
    for op in sorted(result.records, key=lambda r: (r.job, r.operation)):
        k = key(op)
        rows.append({
            'policy': policy, 'agvs': agvs, 'job': f'J{op.job}',
            'operation': f'O{op.operation}', 'machine': f'M{op.machine}',
            'agv': f'AGV{op.agv_id}' if op.agv_id is not None else 'none',
            'processing_start': op.start, 'processing_end': op.end,
            'delivery_time': op.transport_end,
            'original_commitment': 'yes' if k in prior_keys else 'no',
            'replay_commit_time': commit.get(k, ''),
        })
    return rows


def _candidate_rows(policy, count, baseline, selected, candidates, failures):
    rows = [dict(policy=policy, agvs=count, approach='baseline',
                 priority='original FIFO', j21_machine='baseline',
                 **metric_row(baseline.metrics), changed=0,
                 selected='yes' if selected is None else 'no', status='PASS')]
    for c in candidates:
        rows.append(dict(policy=policy, agvs=count,
                         approach='selective replan', priority=c.priority,
                         j21_machine=f'M{c.dynamic_machine}',
                         **metric_row(c.result.metrics), changed=len(c.changes),
                         selected='yes' if c is selected else 'no', status='PASS'))
    for fail in failures:
        rows.append(dict(policy=policy, agvs=count,
                         approach='selective replan', priority=fail['priority'],
                         j21_machine=f"M{fail['dynamic_machine']}",
                         status='FAIL: ' + fail['error'][:180]))
    return rows


def _event_rows(policy, count, state, event_time, selected, baseline):
    summary = [
        ('Committed production before arrival', state['operations_committed_before_event'],
         'Operations already assigned before t; some can be safely reconsidered'),
        ('Frozen production', state['frozen_operations'],
         'Started processing or a physically started AGV trip that must finish'),
        ('Frozen AGV trips', state['frozen_trips'],
         'Already started AGV trips remain unchanged, including future edges'),
        ('Delivered but unstarted', state['delivered_mutable'],
         'Material remains on delivery machine, processing may be reordered'),
        ('Committed but cancellable', state['cancellable_committed'],
         'Unstarted transport/processing assignments may change'),
        ('Arrival time', event_time, 'J21 release event'),
        ('Job arriving', 'J21', 'Copied Mk08 J1 operations, synthetic dynamic job'),
        ('Chosen approach', 'baseline' if selected is None else 'selective replan',
         'Fallback is original baseline if no candidate improves the lexicographic score'),
    ]
    rows = [dict(policy=policy, agvs=count, category='event', item=k,
                 state=v, interpretation=note) for k,v,note in summary]
    for agv, position in state['agv_positions'].items():
        rows.append(dict(policy=policy, agvs=count, category='physical AGV',
                         item=agv, state=position,
                         interpretation='Actual location at t; not future reserved destination'))
    return rows


def _sensitivity_cases(instance, cfg, event_time):
    # One-factor-at-a-time changes; baseline is the same across all comparisons.
    baseline_scale = float(cfg['distance_scale'])
    cases = [('baseline', event_time, baseline_scale, 'star_ring')]
    for t in (25., 100.):
        if abs(t - event_time) > 1e-9:
            cases.append((f'arrival_{int(t)}', t, baseline_scale, 'star_ring'))
    for distance_scale in (0.2, 0.5):
        if abs(distance_scale - baseline_scale) > 1e-9:
            cases.append((f'distance_{distance_scale:g}', event_time,
                          distance_scale, 'star_ring'))
    cases.append(('star_only_layout', event_time, baseline_scale, 'star_only'))
    return cases


def run(output_root=ROOT / 'results', *, fleets=(2,4), arrival_time=50.,
        with_sensitivity=True, with_excel=True, policies=POLICIES):
    """Run verified Mk08 replan candidates and optional sensitivity matrix.

    Experiments are deterministic and use one synthetic AGV layout; sensitivity
    changes one factor at a time. Full rescheduling global optimality, node
    capacity and deadlock-freedom are NOT established by these results.
    """
    from openpyxl import load_workbook
    from src.reporting.policy_workbooks import add_records

    output_root = Path(output_root)
    destination = output_root / 'benchmark'
    source = output_root / '.source_data' / 'benchmark' / 'revision'
    destination.mkdir(parents=True, exist_ok=True)
    source.mkdir(parents=True, exist_ok=True)
    baseline_settings = build_benchmark(arrival_time)[3]
    if with_excel:
        baseline_file = output_root / '.source_data' / 'benchmark' / 'per_run.csv'
        if not baseline_file.exists():
            raise FileNotFoundError('Missing baseline CSV; run main.py --case benchmark first')
        baseline_rows = read_csv(baseline_file)
        expected = {(p, n) for p in policies for n in fleets}
        found = {(r['policy'], int(r['agvs'])) for r in baseline_rows
                 if abs(float(r['arrival_time'])-arrival_time) < 1e-7}
        if not expected.issubset(found):
            raise ValueError('Baseline workbook and requested fleet/arrival settings do not match; '
                             'run python main.py --case benchmark --revise-benchmark with the same flags')

    comparisons, candidates, changes, operations = [], [], [], []
    agv_rows, edge_rows, states, validation, sensitivities = [], [], [], [], []
    base_by_combo = {}

    for count in fleets:
        for policy in policies:
            instance, arriving, network, cfg = build_benchmark(arrival_time)
            baseline_sim, baseline, selected, trials, errors = run_benchmark_replan(
                instance, arriving, network, policy=policy,
                agv_count=count, event_time=arrival_time)
            choice = selected.result if selected is not None else baseline
            choice_sim = selected.sim if selected is not None else baseline_sim
            state = trials[0].state
            base_by_combo[(policy, count)] = baseline.metrics

            if validate_simulation(choice_sim, choice):
                raise AssertionError('Selected benchmark outcome is infeasible')
            # The effective schedule is always at least as good as baseline by
            # the declared ordered objective, as baseline is a valid fallback.
            if (round(choice.metrics.makespan, 7), round(choice.metrics.total_tardiness, 7),
                round(choice.metrics.edge_wait, 7), round(choice.metrics.transport_queue_wait, 7)) > (
                round(baseline.metrics.makespan, 7), round(baseline.metrics.total_tardiness, 7),
                round(baseline.metrics.edge_wait, 7), round(baseline.metrics.transport_queue_wait, 7)):
                raise AssertionError('Selected schedule worse than baseline')
            before = metric_row(baseline.metrics)
            after = metric_row(choice.metrics)
            comparisons.append(dict(policy=policy, agvs=count,
                baseline_makespan=before['makespan'], selected_makespan=after['makespan'],
                baseline_tardiness=before['total_tardiness'],
                selected_tardiness=after['total_tardiness'],
                baseline_queue_wait=before['queue_wait'], selected_queue_wait=after['queue_wait'],
                baseline_edge_wait=before['edge_wait'], selected_edge_wait=after['edge_wait'],
                delta_makespan=round(after['makespan']-before['makespan'],6),
                delta_tardiness=round(after['total_tardiness']-before['total_tardiness'],6),
                changes=len(selected.changes) if selected is not None else 0,
                priority=selected.priority if selected else 'original FIFO',
                j21_machine=f'M{selected.dynamic_machine}' if selected else 'baseline',
                candidates_evaluated=len(trials), invalid_candidates=len(errors),
                status='PASS'))
            candidates.extend(_candidate_rows(policy, count, baseline, selected, trials, errors))
            changes.extend([dict(policy=policy, agvs=count, **row) for row in
                            (selected.changes if selected is not None else [])])
            originally = {(e['job'],e['operation']) for e in baseline.event_log
                          if e.get('event')=='operation_committed' and float(e['time']) < arrival_time-1e-7}
            operations.extend(_operation_rows(choice, count, policy, arrival_time, originally))
            agvs, segments, _ = flatten_transport(choice.trips, 'benchmark', policy, count)
            agv_rows.extend([{k:r.get(k) for k in ('policy','agvs','job','operation','agv',
                'pickup','delivery','dispatch_start','empty_route','loaded_route',
                'delivery_time','queue_wait','edge_wait')} for r in agvs])
            edge_rows.extend([{k:r.get(k) for k in ('policy','agvs','agv','job','operation',
                'movement','from','to','enter','leave','edge_wait_before')} for r in segments])
            states.extend(_event_rows(policy, count, state, arrival_time, selected, baseline))
            validation.append(dict(policy=policy, agvs=count, check='Independent feasibility',
                                   result='PASS', detail='Coverage, precedence, machine/AGV capacity, edges and metrics'))
            validation.append(dict(policy=policy, agvs=count, check='Physical freeze invariants',
                                   result='PASS', detail='Started trips/operations retained exactly; already delivered material does not move'))
            validation.append(dict(policy=policy, agvs=count, check='Candidate alternatives',
                                   result=f'{len(trials)} PASS / {len(errors)} FAIL',
                                   detail='3 deterministic priorities x 2 eligible machines for J21 first operation'))
            validation.append(dict(policy=policy, agvs=count, check='Node/intersection collisions; deadlocks',
                                   result='NOT MODELED', detail='Edge-only capacity; no node or intersection-capacity guarantee'))
            print(f'Replan {policy:13s} {count} AGVs | Cmax {before["makespan"]:.2f} -> '
                  f'{after["makespan"]:.2f} | changes={comparisons[-1]["changes"]} | '
                  f'candidates={len(trials)} | PASS', flush=True)

    # One-factor-at-a-time sensitivity: 5 non-baseline configurations + baseline.
    if with_sensitivity:
        for scenario_id, t, scale, layout in _sensitivity_cases(None, baseline_settings, arrival_time):
            instance, dyn, _, cfg = build_benchmark(t)
            roads = (cfg['edges'] if layout == 'star_ring'
                     else [e for e in cfg['edges'] if 'LU' in e[:2]])
            for count in fleets:
                for policy in policies:
                    n = TransportNetwork(roads, distance_scale=scale)
                    sim = DynamicSimulator(instance, policy, agv_count=count,
                                           speed=cfg['agv_speed'], network=n,
                                           dynamic_job=dyn, dynamic_time=t)
                    output = sim.run()
                    errors = validate_simulation(sim, output)
                    if errors:
                        raise AssertionError(f'Sensitivity failed {scenario_id}/{count}/{policy}: {errors[:6]}')
                    metrics = metric_row(output.metrics)
                    reference = base_by_combo[(policy, count)]
                    delta = 100*(output.metrics.makespan/reference.makespan-1.)
                    sensitivities.append(dict(
                        scenario=scenario_id, policy=policy, agvs=count,
                        arrival_time=t, distance_scale=scale, layout=layout,
                        **metrics, delta_makespan_pct=round(delta,3), status='PASS'))
            print(f'Sensitivity {scenario_id:20s} PASS', flush=True)

    outputs = {
        'replan_comparison.csv': comparisons,
        'replan_candidates.csv': candidates,
        'replan_changes.csv': changes,
        'replan_operations.csv': operations,
        'replan_agv_trips.csv': agv_rows,
        'replan_edge_traffic.csv': edge_rows,
        'event_state.csv': states,
        'sensitivity.csv': sensitivities,
        'replan_validation.csv': validation,
    }
    # A fixed explicit schema is needed for the possible empty changes table.
    schemas = {
        'replan_changes.csv': ['policy','agvs','job','operation','before_machine',
           'after_machine','before_start','after_start','before_end','after_end',
           'before_agv','after_agv'],
        'sensitivity.csv': ['scenario','policy','agvs','arrival_time','distance_scale',
           'layout','makespan','total_tardiness','queue_wait','edge_wait',
           'delayed_entries','requests','delta_makespan_pct','status'],
    }
    for filename, rows in outputs.items():
        fields = schemas.get(filename, list(rows[0]) if rows else [])
        write_csv(source / filename, rows, fields)

    if with_excel:
        # Reuse the same 3 professor-facing policy workbooks (no extra XLSX files).
        sheet_configs = [
            ('Replan_Compare', comparisons, [
                ('agvs','AGVs'),('baseline_makespan','Before Cmax'),
                ('selected_makespan','After Cmax'),('delta_makespan','Delta Cmax'),
                ('baseline_tardiness','Before tardiness'),
                ('selected_tardiness','After tardiness'),
                ('changes','Schedule changes'),('priority','Decision rule'),
                ('j21_machine','J21-O1 machine'),('status','Validation')]),
            ('Replan_Candidates', candidates, [
                ('agvs','AGVs'),('approach','Approach'),('priority','Priority'),
                ('j21_machine','J21 machine'),('makespan','Cmax'),
                ('total_tardiness','Tardiness'),('queue_wait','Queue wait'),
                ('edge_wait','Edge wait'),('changed','Changes'),
                ('selected','Chosen'),('status','Status')]),
            ('Replan_Changes', changes, [
                ('agvs','AGVs'),('job','Job'),('operation','Op'),
                ('before_machine','Before machine'),('after_machine','After machine'),
                ('before_start','Before start'),('after_start','After start'),
                ('before_end','Before end'),('after_end','After end'),
                ('before_agv','Before AGV'),('after_agv','After AGV')]),
            ('Replan_Operations', operations, [
                ('agvs','AGVs'),('job','Job'),('operation','Op'),
                ('machine','Machine'),('agv','AGV'),('processing_start','Start'),
                ('processing_end','End'),('delivery_time','Delivery'),
                ('original_commitment','Committed before event?')]),
            ('Replan_AGV_Trips', agv_rows, [
                ('agvs','AGVs'),('job','Job'),('operation','Op'),('agv','AGV'),
                ('pickup','Pickup'),('delivery','Delivery'),
                ('dispatch_start','Task start'),('empty_route','Empty route'),
                ('loaded_route','Loaded route'),('delivery_time','Delivered at'),
                ('queue_wait','Queue wait'),('edge_wait','Edge wait')]),
            ('Replan_Edge_Traffic', edge_rows, [
                ('agvs','AGVs'),('agv','AGV'),('job','Job'),('operation','Op'),
                ('movement','Movement'),('from','From'),('to','To'),
                ('enter','Enter'),('leave','Leave'),('edge_wait_before','Edge wait before')]),
            ('Event_State', states, [
                ('agvs','AGVs'),('category','Category'),('item','Item'),
                ('state','At event'),('interpretation','Meaning')]),
            ('Sensitivity', sensitivities, [
                ('scenario','Scenario'),('agvs','AGVs'),('arrival_time','Arrival'),
                ('distance_scale','Distance scale'),('layout','Layout'),
                ('makespan','Cmax'),('total_tardiness','Tardiness'),
                ('queue_wait','Queue wait'),('edge_wait','Edge wait'),
                ('delta_makespan_pct','Cmax change (%)'),('status','Validation')]),
            ('Replan_Validation', validation, [
                ('agvs','AGVs'),('check','Check'),('result','Result'),('detail','Scope')]),
        ]
        for policy in policies:
            path = destination / f'{policy}.xlsx'
            if not path.exists():
                raise FileNotFoundError(f'Run python main.py --case benchmark first: {path}')
            wb = load_workbook(path)
            for sheet in BENCHMARK_SHEETS:
                if sheet in wb.sheetnames:
                    del wb[sheet]
            for name, rows, columns in sheet_configs:
                selection = [row for row in rows if row.get('policy') == policy]
                add_records(wb, name, selection, columns)
            partial = path.with_suffix('.partial.xlsx')
            wb.save(partial)
            partial.replace(path)
            wb.close()
            print('Updated workbook:', path, flush=True)
    if with_sensitivity and set(fleets) >= {2, 4} and set(policies) == set(POLICIES):
        from tools.figures.plot_benchmark_figures import plot
        for path in plot(source.parent, destination / 'figures'):
            print('Saved benchmark figure:', path.name, flush=True)
    return {'comparisons': comparisons, 'candidates': candidates,
            'changes': changes, 'states': states, 'sensitivities': sensitivities,
            'validation': validation, 'source': source}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--agvs', type=int, nargs='+', default=[2,4])
    p.add_argument('--arrival-time', type=float, default=50.)
    p.add_argument('--no-sensitivity', action='store_true')
    p.add_argument('--no-excel', action='store_true')
    a = p.parse_args()
    run(fleets=a.agvs, arrival_time=a.arrival_time,
        with_sensitivity=not a.no_sensitivity, with_excel=not a.no_excel)


if __name__ == '__main__':
    main()
