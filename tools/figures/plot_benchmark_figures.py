"""Figures for Mk08 baselines, event-time replan and scenario sensitivity."""
from pathlib import Path
import sys
import csv
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'results' / '.source_data' / 'benchmark'
FIGS = ROOT / 'results' / 'benchmark' / 'figures'


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def plot(source=SOURCE, output=FIGS):
    source, output = Path(source), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    base = rows(source / 'per_run.csv')
    replan = rows(source / 'revision' / 'replan_comparison.csv')
    sensitivity = rows(source / 'revision' / 'sensitivity.csv')
    changes = rows(source / 'revision' / 'replan_changes.csv')
    policies = ['fixed', 'reactive', 'traffic_aware']
    labels = ['Fixed', 'Reactive', 'Traffic-aware']

    fig, ax = plt.subplots(figsize=(9, 5))
    x = np.arange(3)
    for shift, n, col in ((-.2,2,'#286A8E'),(.2,4,'#6F9B83')):
        vals=[float(next(r for r in base if r['policy']==p and int(r['agvs'])==n)['makespan'])
              for p in policies]
        b = ax.bar(x+shift, vals, .36, label=f'{n} AGVs',color=col)
        ax.bar_label(b,fmt='%.1f',padding=3,fontsize=9)
    ax.set_xticks(x,labels)
    ax.set_ylabel('Makespan (simulation-time units)')
    ax.set_title('Mk08 baseline: makespan by AGV fleet and policy')
    ax.legend(frameon=False)
    ax.grid(axis='y',alpha=.2)
    ax.set_ylim(0,1200)
    fig.tight_layout()
    fig.savefig(output/'01_baseline_makespan.png',dpi=170)
    plt.close(fig)

    fig,ax=plt.subplots(figsize=(11,5))
    labels2=[f'{p.replace("_","-")}\n{n} AGVs' for n in (2,4) for p in policies]
    ordered=[next(r for r in replan if r['policy']==p and int(r['agvs'])==n)
             for n in (2,4) for p in policies]
    x=np.arange(6)
    old=[float(r['baseline_makespan']) for r in ordered]
    new=[float(r['selected_makespan']) for r in ordered]
    ax.bar(x-.18,old,.35,color='#9CAEB8',label='Before event replan')
    ax.bar(x+.18,new,.35,color='#327B8C',label='Selected (or baseline fallback)')
    for k,(a,b) in enumerate(zip(old,new)):
        if abs(a-b)>1e-6:
            ax.text(k+.18,b+15,f'{b-a:.1f}',ha='center',fontsize=9,color='#285B68')
    ax.set_xticks(x,labels2)
    ax.set_ylabel('Makespan')
    ax.set_title('Mk08: bounded rescheduling at job arrival t=50')
    ax.legend(frameon=False)
    ax.grid(axis='y',alpha=.2)
    fig.tight_layout()
    fig.savefig(output/'02_replan_before_after.png',dpi=170)
    plt.close(fig)

    fig,ax=plt.subplots(figsize=(8,5.2))
    shape={2:'o',4:'s'}
    for r in base:
        p=r['policy']; n=int(r['agvs'])
        ax.scatter(float(r['edge_wait']),float(r['makespan']),s=80,
                   marker=shape[n],alpha=.88)
        ax.annotate(f'{p.replace("traffic_aware","traffic")} ({n})',
                    (float(r['edge_wait']),float(r['makespan'])),
                    xytext=(5,5),textcoords='offset points',fontsize=9)
    ax.set_title('Baseline trade-off: edge waiting vs makespan')
    ax.set_xlabel('Sum of all AGV edge waiting (time units)')
    ax.set_ylabel('Makespan (time units)')
    ax.grid(alpha=.2)
    fig.tight_layout()
    fig.savefig(output/'03_baseline_traffic_tradeoff.png',dpi=170)
    plt.close(fig)

    fig,ax=plt.subplots(figsize=(9,4.8))
    cases=list(dict.fromkeys(r['scenario'] for r in sensitivity if r['policy']=='reactive' and r['agvs']=='2'))
    for n,color in [(2,'#327B8C'),(4,'#BC815C')]:
        y=[]
        for case in cases:
            rec=next(r for r in sensitivity if r['policy']=='reactive'
                     and int(r['agvs'])==n and r['scenario']==case)
            y.append(float(rec['delta_makespan_pct']))
        ax.plot(np.arange(len(cases)),y,marker='o',color=color,label=f'Reactive, {n} AGVs')
    ax.axhline(0,color='gray',linewidth=1,linestyle='--')
    labels=[c.replace('arrival_','Arrival ').replace('distance_','Scale ')
            .replace('star_only_layout','Star only').replace('baseline','Baseline')
            for c in cases]
    ax.set_xticks(np.arange(len(cases)),labels,rotation=15)
    ax.set_ylabel('Makespan change vs matched baseline (%)')
    ax.set_title('One-factor-at-a-time sensitivity — Reactive Mk08')
    ax.legend(frameon=False)
    ax.grid(axis='y',alpha=.2)
    fig.tight_layout()
    fig.savefig(output/'04_sensitivity_reactive.png',dpi=170)
    plt.close(fig)

    changed=[r for r in changes if r['policy']=='reactive' and r['agvs']=='2']
    changed.sort(key=lambda x:(int(x['job']),int(x['operation'])))
    if changed:
        fig,ax=plt.subplots(figsize=(11,max(5,0.48*len(changed)+1.2)))
        for y,r in enumerate(changed):
            a,b=float(r['before_start']),float(r['before_end'])
            c,d=float(r['after_start']),float(r['after_end'])
            ax.barh(y-.16,b-a,left=a,height=.3,color='#ADBCC4',label='Before' if y==0 else None)
            ax.barh(y+.16,d-c,left=c,height=.3,color='#2D7886',label='After' if y==0 else None)
        ax.set_yticks(range(len(changed)), [f"J{r['job']}-O{r['operation']}" for r in changed])
        ax.invert_yaxis()
        ax.set_xlabel('Simulation time')
        ax.set_title('Reactive, 2 AGVs: changed production commitments')
        ax.axvline(50,color='#C06868',linestyle='--',linewidth=1,label='Arrival t=50')
        ax.legend(frameon=False,ncol=3)
        ax.grid(axis='x',alpha=.15)
        fig.tight_layout()
        fig.savefig(output/'05_reactive_2agv_changed_operations.png',dpi=170)
        plt.close(fig)
    return list(sorted(output.glob('*.png')))


if __name__=='__main__':
    for path in plot():
        print(path)
