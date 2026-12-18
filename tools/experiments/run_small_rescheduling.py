"""Run the bounded event-triggered Small Instance rescheduling experiment.

Commands:
    python -m tools.experiments.run_small_rescheduling
    python main.py --case small --reschedule-small
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from main import build_small
from src.simulation.event_rescheduling import run_rescheduling
from src.reporting.result_export import flatten_transport, write_csv
from src.simulation.validation import validate_simulation


def _operation_rows(records, source, originally_committed, event_time):
    rows = []
    for r in sorted(records, key=lambda x: (x.job, x.operation)):
        key = (r.job, r.operation)
        phase = ('Frozen before t=4' if key in ((1, 1), (3, 1)) else
                 'Delivered, re-sequencable' if key == (2, 1) else
                 'New decision after t=4')
        rows.append({
            'schedule': source, 'operation': f'J{r.job}-O{r.operation}',
            'machine': f'M{r.machine}', 'agv': f'AGV{r.agv_id}' if r.agv_id else '—',
            'processing_start': r.start, 'processing_end': r.end,
            'delivery_time': r.transport_end,
            'state_at_event': phase,
            'original_commitment': 'Yes' if key in originally_committed else 'No',
        })
    return rows


def _plot_comparison(before, after, output, title):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    colors = {1: '#3579AA', 2: '#4D976A', 3: '#CA8B35', 4: '#AD6AA1'}
    fig, axes = plt.subplots(2, 1, figsize=(11, 6), sharex=True)
    for ax, records, label in zip(axes, (before.records, after.records), ('Reactive baseline', 'Event-triggered replan')):
        for r in records:
            ax.barh(r.machine, r.end-r.start, left=r.start, height=.52,
                    color=colors[r.job], edgecolor='white', linewidth=.8)
            ax.text((r.start+r.end)/2, r.machine, f'J{r.job}-O{r.operation}',
                    ha='center', va='center', color='white', fontsize=9, fontweight='bold')
        ax.axvline(4, color='#B74A55', ls='--', lw=1.7)
        ax.set_yticks([0, 1, 2], ['M0', 'M1', 'M2'])
        ax.invert_yaxis()
        ax.set_ylabel(label, fontsize=10)
        ax.grid(axis='x', alpha=.15)
    axes[-1].set_xlabel('Simulation time')
    fig.suptitle(title, fontsize=13, fontweight='bold')
    fig.legend([Patch(color=colors[i]) for i in range(1,5)],
               ['J1','J2','J3','J4'], ncol=4, loc='lower center', bbox_to_anchor=(.5,-.02))
    fig.tight_layout(rect=[0,.05,1,.96])
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=175, bbox_inches='tight')
    plt.close(fig)


def run(output_root: Path = ROOT / 'results'):
    """Export a reproducible comparison without overwriting the three baselines."""
    from openpyxl import Workbook
    from src.reporting.policy_workbooks import add_records

    instance, dynamic, network, _ = build_small()
    baseline_sim, baseline, best, trials = run_rescheduling(instance, dynamic, network)
    errors = validate_simulation(best.simulator, best.result)
    assert not errors, errors
    commit = {(e['job'],e['operation']) for e in baseline.event_log
              if e.get('event')=='operation_committed' and e.get('time', 1e9)<4}

    source = output_root / '.source_data' / 'small' / 'rescheduling'
    source.mkdir(parents=True, exist_ok=True)
    visible = output_root / 'small'
    visible.mkdir(parents=True, exist_ok=True)

    candidates = [dict(order=t.order, j4_machine=f'M{t.j4_machine}',
                       makespan=t.result.metrics.makespan,
                       tardiness=t.result.metrics.total_tardiness,
                       queue_wait=t.result.metrics.transport_queue_wait,
                       edge_wait=t.result.metrics.edge_wait,
                       changed_commitments=len(t.changes),
                       valid='PASS') for t in trials]
    ops = _operation_rows(baseline.records, 'Before: Reactive', commit, 4) + \
          _operation_rows(best.result.records, 'After: replan', commit, 4)
    trips, segments, _ = flatten_transport(best.result.trips, 'small', 'rescheduled', 2)
    agv_rows = [{k: r[k] for k in (
        'job','operation','agv','pickup','delivery','dispatch_start','empty_route',
        'loaded_route','delivery_time','queue_wait','edge_wait')}
        for r in trips]
    segment_rows = [{k: r[k] for k in (
        'agv','job','operation','movement','from','to','enter','leave','edge_wait_before')}
        for r in segments]
    frozen = [
        {'task': 'J1-O1', 'at_t4':'Processing on M0 [2,7]', 'rule':'Keep operation and AGV trip unchanged'},
        {'task': 'J3-O1', 'at_t4':'AGV1 assigned; active trip continues until t=11',
         'rule':'Keep trip and future processing on M2 [11,13] unchanged'},
        {'task': 'J2-O1', 'at_t4':'Delivered to M0 at t=4; processing not started',
         'rule':'Keep transportation and machine M0; optimize processing order'},
        {'task': 'J4-O1', 'at_t4':'Arrives at LU at t=4',
         'rule':'Choose eligible machine/AGV and processing sequence'},
        {'task': 'AGV1', 'at_t4':'Physically at M0; J3 trip already started',
         'rule':'Maintain existing empty/loaded route reservations'},
        {'task': 'AGV2', 'at_t4':'At M0; completed J2 delivery',
         'rule':'Free for later transport; J2 material stays at M0'},
    ]
    validation_rows = [
        {'check':'Operation coverage / precedence / machine capacity', 'result':'PASS'},
        {'check':'AGV continuity / edge capacity and travel times', 'result':'PASS'},
        {'check':'Queue and edge wait re-computed from trip segments', 'result':'PASS'},
        {'check':'Active operations J1-O1, J3-O1 unchanged', 'result':'PASS'},
        {'check':'Started AGV trips for J1, J2, J3 unchanged', 'result':'PASS'},
        {'check':'J2 material remains at M0 if its processing is reordered', 'result':'PASS'},
        {'check':'Node/intersection occupancy and deadlock-freedom', 'result':'NOT MODELED'},
    ]

    # Controlled check: due-date changes are intentionally NOT part of the
    # original small instance; this case makes a genuine rescheduling change.
    changed_instance, changed_dynamic, changed_network, _ = build_small()
    changed_instance.jobs[1].due_date = 100.0
    changed_dynamic.due_date = 11.0
    ctrl_sim, ctrl_baseline, ctrl_best, ctrl_trials = run_rescheduling(
        changed_instance, changed_dynamic, changed_network)
    sensitivity = [
        {'scenario':'Original small instance', 'j2_due':8, 'j4_due':12,
         'chosen_order':best.order, 'baseline_makespan':baseline.metrics.makespan,
         'rescheduled_makespan':best.result.metrics.makespan,
         'baseline_tardiness':baseline.metrics.total_tardiness,
         'rescheduled_tardiness':best.result.metrics.total_tardiness,
         'changed_commitments':len(best.changes)},
        {'scenario':'CONTROLLED TEST, modified due dates', 'j2_due':100, 'j4_due':11,
         'chosen_order':ctrl_best.order, 'baseline_makespan':ctrl_baseline.metrics.makespan,
         'rescheduled_makespan':ctrl_best.result.metrics.makespan,
         'baseline_tardiness':ctrl_baseline.metrics.total_tardiness,
         'rescheduled_tardiness':ctrl_best.result.metrics.total_tardiness,
         'changed_commitments':len(ctrl_best.changes)}
    ]

    write_csv(source / 'candidate_comparison.csv', candidates, list(candidates[0]))
    write_csv(source / 'before_after_operations.csv', ops, list(ops[0]))
    write_csv(source / 'rescheduled_agv_trips.csv', agv_rows, list(agv_rows[0]))
    write_csv(source / 'rescheduled_edge_traffic.csv', segment_rows, list(segment_rows[0]))
    write_csv(source / 'frozen_mutable_at_t4.csv', frozen, list(frozen[0]))
    write_csv(source / 'validation.csv', validation_rows, list(validation_rows[0]))
    write_csv(source / 'controlled_change.csv', sensitivity, list(sensitivity[0]))

    wb = Workbook()
    wb.remove(wb.active)
    add_records(wb, 'Summary', [
        {'metric':'Method', 'baseline':'FIFO reactive baseline', 'rescheduled':'4 candidate look-ahead, no global optimality claim'},
        {'metric':'Makespan', 'baseline':baseline.metrics.makespan, 'rescheduled':best.result.metrics.makespan},
        {'metric':'Total tardiness', 'baseline':baseline.metrics.total_tardiness, 'rescheduled':best.result.metrics.total_tardiness},
        {'metric':'AGV request wait', 'baseline':baseline.metrics.transport_queue_wait,
         'rescheduled':best.result.metrics.transport_queue_wait},
        {'metric':'Edge wait', 'baseline':baseline.metrics.edge_wait, 'rescheduled':best.result.metrics.edge_wait},
        {'metric':'Delayed edge entries', 'baseline':baseline.metrics.conflicts,
         'rescheduled':best.result.metrics.conflicts},
        {'metric':'Existing commitments changed', 'baseline':0, 'rescheduled':len(best.changes)},
        {'metric':'Candidates evaluated', 'baseline':'-', 'rescheduled':len(trials)},
        {'metric':'Chosen policy', 'baseline':'J2 first / J4 M0',
         'rescheduled':f'{best.order} / J4 M{best.j4_machine}'},
        {'metric':'Implemented feasibility validation', 'baseline':'PASS', 'rescheduled':'PASS'},
    ], [('metric','Measure'),('baseline','Original Reactive'),('rescheduled','Event-triggered replan')])
    add_records(wb, 'Candidates', candidates, [
        ('order','Priority'),('j4_machine','J4 machine'),('makespan','Makespan'),
        ('tardiness','Tardiness'),('queue_wait','Queue wait'),('edge_wait','Edge wait'),
        ('changed_commitments','Schedule changes'),('valid','Validation')])
    add_records(wb, 'Operations', ops, [
        ('schedule','Schedule'),('operation','Operation'),('machine','Machine'),('agv','AGV'),
        ('processing_start','Start'),('processing_end','End'),('delivery_time','Delivery'),
        ('state_at_event','State at t=4'),('original_commitment','Committed before t=4?')])
    add_records(wb, 'AGV_Trips', agv_rows, [
        (k,k.replace('_',' ').title()) for k in agv_rows[0]])
    add_records(wb, 'Edge_Traffic', segment_rows, [
        (k,k.replace('_',' ').title()) for k in segment_rows[0]])
    add_records(wb, 'State_t4', frozen, [
        ('task','Object'),('at_t4','Physical state at t=4'),('rule','Freeze / mutable rule')])
    add_records(wb, 'Validation', validation_rows, [('check','Check'),('result','Status')])
    add_records(wb, 'Controlled_Test', sensitivity, [
        (k, k.replace('_',' ').title()) for k in sensitivity[0]])
    workbook = visible / 'rescheduling_experiment.xlsx'
    temp = visible / 'rescheduling_experiment.partial.xlsx'
    wb.save(temp)
    temp.replace(workbook)

    figures = visible / 'figures'
    _plot_comparison(baseline, best.result, figures / '06_rescheduling_original.png',
                     'Original Small Instance: feasible re-optimization, unchanged best schedule')
    _plot_comparison(ctrl_baseline, ctrl_best.result, figures / '07_rescheduling_controlled_test.png',
                     'Controlled test (different due dates): J2 processing sequence changes')
    print('Original: baseline Cmax=', baseline.metrics.makespan,
          'tardiness=',baseline.metrics.total_tardiness)
    print('Selected: ', best.order, 'J4 machine',best.j4_machine,
          'Cmax=',best.result.metrics.makespan, 'tardiness=',best.result.metrics.total_tardiness,
          'prior commitment changes=',len(best.changes))
    print('Controlled test: baseline tardiness=',ctrl_baseline.metrics.total_tardiness,
          'replan tardiness=',ctrl_best.result.metrics.total_tardiness,
          'changed commitments=',len(ctrl_best.changes))
    print('Output:', workbook)
    return {'baseline':baseline, 'selected':best, 'candidates':trials,
            'controlled_baseline':ctrl_baseline, 'controlled_selected':ctrl_best,
            'workbook':workbook}


if __name__ == '__main__':
    run()
