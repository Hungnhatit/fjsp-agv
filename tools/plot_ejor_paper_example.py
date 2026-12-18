"""Plot original-vs-Table-3 reference data as reproducible research figures."""
from pathlib import Path
import sys
import csv
import matplotlib.pyplot as plt
import matplotlib.patches as patches

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data.ejor_paper_example import read_example, make_schedule

LABELS = ['V1', 'V2', 'M1', 'M2', 'M3']
COLORS = {1: '#EDBC98', 2: '#A6CD77'}


def plot_mode(ax, schedule, mode):
    for op in schedule.operations:
        y = LABELS.index(op['machine'])
        begin, end = op['processing_start'], op['processing_end']
        ax.broken_barh([(begin, end-begin)], (y-.34, .68),
                       facecolors=COLORS[op['job']], edgecolor='#475569',linewidth=.6)
        ax.text((begin+end)/2,y, f"J{op['job']}",ha='center',va='center',fontsize=9)
    for tr in schedule.trips:
        y = int(tr['agv'].replace('AGV',''))-1
        agv=int(tr['agv'].replace('AGV',''))
        all_legs = [s for s in schedule.segments if s['job']==tr['job'] and s['operation']==tr['operation'] and int(s['agv'].replace('AGV',''))==agv]
        if not all_legs:
            continue
        for movement in ('empty', 'loaded'):
            legs = [s for s in all_legs if s['movement']==movement]
            if not legs:
                continue
            start = min(x['enter'] for x in legs)
            end = max(x['leave'] for x in legs)
            color = '#D3DCE6' if movement=='empty' else COLORS[tr['job']]
            ax.broken_barh([(start, end-start)], (y-.34, .68),
                           facecolors=color, edgecolor='#475569',linewidth=.6)
            ax.text((start+end)/2, y, 'empty' if movement=='empty' else f"J{tr['job']}",
                    ha='center',va='center',fontsize=8.5)
    ax.set_yticks(range(len(LABELS)), LABELS)
    ax.invert_yaxis()
    ax.set_xlim(0, 14.4)
    ax.set_xticks(range(0,15,2))
    ax.set_xlabel('Simulation time')
    ax.set_title(('Published Figure 6 reconstruction' if mode=='figure6' else
                  'Table 3 literal processing time (same vehicle/machine order)')+
                 f'   — Cmax = {schedule.makespan:g}',loc='left',fontsize=11,weight='bold')
    ax.grid(axis='x',alpha=.18)
    ax.spines[['top','right']].set_visible(False)


def main():
    cfg=read_example(ROOT)
    output=ROOT/'results'/'paper'/'figures'
    output.mkdir(parents=True,exist_ok=True)
    schedules={mode:make_schedule(cfg,mode) for mode in ('figure6','table3')}
    fig,axes=plt.subplots(2,1,figsize=(12.8,7.4),constrained_layout=True)
    for ax,(mode,s) in zip(axes,schedules.items()):
        plot_mode(ax,s,mode)
    fig.suptitle('EJOR 2024 example  —  machine and vehicle Gantt comparison',fontsize=14,weight='bold')
    dest=output/'ejor_figure6_vs_table3.png'
    fig.savefig(dest,dpi=190)
    plt.close(fig)
    print(dest)
    for mode,s in schedules.items():
        fig,ax=plt.subplots(figsize=(12,3.7),constrained_layout=True)
        plot_mode(ax,s,mode)
        dest=output/f'ejor_{mode}_gantt.png'
        fig.savefig(dest,dpi=190)
        plt.close(fig)
        print(dest)
    fig,ax=plt.subplots(figsize=(9.7,3.6),constrained_layout=True)
    # Traffic-edge sharing occurs in the paper's vehicle plan, when paths
    # are expanded on Fig.4's directed road graph; it is not a queue delay.
    colors=['#BF6172','#CF8D57','#AC77A2']
    for i,c in enumerate(schedules['figure6'].conflicts):
        ax.barh(i,c['end']-c['start'],left=c['start'],height=.5,color=colors[i%3])
        ax.text((c['start']+c['end'])/2,i,c['road'],va='center',ha='center',fontsize=11,color='white',weight='bold')
    ax.set_yticks([0,1],['LU→M1: V1 and V2','M1→M2: V1 and V2'])
    ax.set_xlim(0,8)
    ax.set_xlabel('Time — overlapping road use (not prevented in paper)')
    ax.set_title('Figure 6: directed-road overlap diagnostic (capacity-one NOT enforced)',loc='left',fontsize=12)
    ax.invert_yaxis()
    ax.spines[['top','right']].set_visible(False)
    dest=output/'ejor_figure6_road_overlap.png'
    fig.savefig(dest,dpi=190)
    plt.close(fig)
    print(dest)


if __name__ == '__main__':
    main()
