"""Create trace-grounded diagrams comparable to Figs. 3, 5, 6 of the EJOR paper.

Run after: python main.py --case small
Then:      python -m tools.figures.plot_small_case_figures

The disjunctive and directed task graphs represent abstract scheduling tasks,
NOT physical AGV positions. The selected-schedule graph uses free-flow distances
and cannot capture edge-reservation waiting. Images show this distinction.
"""
from __future__ import annotations
import json
import sys
from collections import defaultdict
from pathlib import Path
import math

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Rectangle, FancyArrowPatch, Patch
from matplotlib.lines import Line2D
import networkx as nx

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data' / 'small_case.json'
LOGS = ROOT / 'results' / '.source_data' / 'small'
OUTPUT = ROOT / 'results' / 'small' / 'figures'
sys.path.insert(0, str(ROOT))
from src.reporting.result_export import load_plot_data

C = {'navy':'#152E52','blue':'#2868C7','green':'#14866D','orange':'#E28A28',
     'purple':'#8855B8','red':'#D14B4B','light':'#E9F1FB','grey':'#A6B1BF',
     'charcoal':'#27374A','job1':'#3678C8','job2':'#379C74',
     'job3':'#DA8E36','job4':'#9D6FC9','wait':'#F5B6B5','empty':'#E6E9EF'}
JCOL={1:C['job1'],2:C['job2'],3:C['job3'],4:C['job4']}


def load_data():
    cfg=json.loads(DATA.read_text(encoding='utf-8'))
    records, trips, events = load_plot_data(LOGS)
    return cfg, records, trips, events


def setup(fig, ax=None, title='', subtitle=''):
    fig.patch.set_facecolor('#FFFFFF')
    if title:
        fig.suptitle(title, x=.05,y=.985,ha='left',fontsize=16,fontweight='bold',color=C['navy'])
    if subtitle:
        fig.text(.05,.917,subtitle,ha='left',fontsize=9.6,color='#5B6C7D')


def save(fig, filename):
    OUTPUT.mkdir(parents=True,exist_ok=True)
    fig.savefig(OUTPUT/filename,dpi=190,facecolor='white',bbox_inches='tight',pad_inches=.24)
    plt.close(fig)
    print('Saved:',(OUTPUT/filename).relative_to(ROOT))


def node(ax, name, x,y, kind):
    if kind=='t':
        ax.add_patch(Rectangle((x-.235,y-.235),.47,.47,fc='#EDF2FA',ec=C['blue'],lw=1.85,zorder=6))
    elif kind in ('s','e'):
        ax.add_patch(Circle((x,y),.245,fc='#F0F3F7',ec=C['navy'],lw=1.75,zorder=6))
    else:
        ax.add_patch(Circle((x,y),.247,fc='white',ec=C['blue'],lw=1.85,zorder=6))
    ax.text(x,y,name,ha='center',va='center',fontsize=11,fontweight='bold',color=C['navy'],zorder=8)


def arrow(ax,p,q,color,lw=1.7,style='-',curve=0.0,alpha=1,z=2,head=11):
    dx,dy=q[0]-p[0],q[1]-p[1]
    d=math.hypot(dx,dy)
    if d<.001: return
    r=.255
    a=(p[0]+dx*r/d,p[1]+dy*r/d)
    b=(q[0]-dx*r/d,q[1]-dy*r/d)
    ax.add_patch(FancyArrowPatch(a,b,arrowstyle='-' if head==0 else '-|>',mutation_scale=max(10,head),
            connectionstyle=f'arc3,rad={curve}',color=color,lw=lw,linestyle=style,
            alpha=alpha,zorder=z,shrinkA=0,shrinkB=0))


# Common abstract scheduling-task positions. These are NOT plant coordinates.
POS={'S':(.25,2.03),'t11':(2.02,3.62),'o11':(3.62,3.62),
     't12':(5.3,3.62),'o12':(6.87,3.62),
     't21':(2.02,2.45),'o21':(3.62,2.45),
     't31':(2.02,1.27),'o31':(3.62,1.27),
     't32':(5.3,1.27),'o32':(6.87,1.27),
     't41':(2.02,.10),'o41':(3.62,.10),'E':(9.10,2.03)}
JOBPATHS=[['S','t11','o11','t12','o12','E'],['S','t21','o21','E'],
          ['S','t31','o31','t32','o32','E'],['S','t41','o41','E']]
MACHINE=[('o11','o21'),('o21','o41'),('o12','o32')]
VEHICLE=[('t11','t31'),('t31','t32'),('t21','t41'),('t41','t12')]
CRITICAL=[('S','t11'),('t11','t31'),('t31','o31'),('o31','t32'),('t32','o32'),('o32','E')]


def graph_axes():
    fig,ax=plt.subplots(figsize=(15,7.3))
    fig.subplots_adjust(left=.05,right=.95,top=.84,bottom=.19)
    ax.set_xlim(-.42,10);ax.set_ylim(-.55,4.13);ax.set_aspect('equal');ax.axis('off')
    return fig,ax


def graph_bases(ax):
    for i,items in enumerate(JOBPATHS,1):
        for a,b in zip(items,items[1:]): arrow(ax,POS[a],POS[b],C['charcoal'],1.9,head=13,z=3)
    for n,(x,y) in POS.items():
        node(ax, '0' if n=='S' else '*' if n=='E' else n.replace('t','T').replace('o','O'),x,y,
             's' if n=='S' else 'e' if n=='E' else 't' if n.startswith('t') else 'o')
    for i,y in enumerate([3.62,2.45,1.27,.10],1):
        ax.text(-.25,y+.39,f'Job {i}',fontsize=10,color=C['navy'],fontweight='bold')
    ax.text(.15,.00,'J4 released at t = 4',fontsize=9,color=C['purple'],va='center',ha='left')


def fig1_layout(cfg):
    fig,ax=plt.subplots(figsize=(12.5,6.3));setup(fig,title='Figure A  |  Physical transportation network (small instance)',
          subtitle='Real locations and undirected roads. Edge labels = travel time at AGV speed 1; each edge has capacity 1.')
    fig.subplots_adjust(left=.06,right=.94,top=.82,bottom=.16)
    xy={'LU':(.8,1.8),'M0':(3.1,3.55),'M1':(5.8,1.85),'M2':(8.35,3.55)}
    G=nx.Graph()
    for u,v,d in cfg['edges']:
        G.add_edge(u,v,weight=float(d))
        x1,y1=xy[u];x2,y2=xy[v]
        ax.plot([x1,x2],[y1,y2],color='#A5B7CC',lw=4,solid_capstyle='round',zorder=1)
        dx,dy=x2-x1,y2-y1
        # A manually-offset label for the shortcut LU-M1.
        ox,oy=(0,-.25) if {u,v}=={'LU','M1'} else (0,.17)
        ax.text((x1+x2)/2+ox,(y1+y2)/2+oy,f'{d:g}',color=C['navy'],fontsize=12,
                weight='bold',ha='center',va='center',bbox=dict(boxstyle='round,pad=.24',fc='white',ec='#DAE4F0'),zorder=4)
    for n,(x,y) in xy.items():
        fc=C['green'] if n=='LU' else C['blue']
        ax.add_patch(Rectangle((x-.35,y-.34),.7,.68,fc=fc,ec='white',lw=2,zorder=5))
        ax.text(x,y,n,color='white',ha='center',va='center',fontsize=12,fontweight='bold',zorder=6)
    ax.text(.8,1.05,'Depot / load-unload station\nBoth AGVs start here',ha='center',fontsize=11,color=C['green'])
    ax.text(7.5,.58,'Physical roads (not scheduling arcs)',ha='center',fontsize=11,color='#536477')
    ax.set_xlim(-.25,9.3);ax.set_ylim(.25,4.05);ax.set_aspect('equal');ax.axis('off')
    fig.text(.06,.055,'Key distinction: nodes LU/M0/M1/M2 are physical places. T11/T21/... in the next figures are transport tasks, not AGVs or fixed positions.',fontsize=10,color=C['navy'])
    save(fig,'01_physical_layout.png')


def fig2_disjunctive():
    fig,ax=graph_axes();setup(fig,title='Figure B  |  Disjunctive graph of production and transportation tasks',
                subtitle='Comparable in purpose to EJOR Fig. 3, but using the project\'s 4-job instance and one added arrival event.')
    # Undirected disjunctive alternatives; draw only representative pairs to stay readable.
    for a,b in MACHINE:
        arrow(ax,POS[a],POS[b],C['orange'],1.85,'--',curve=.13,alpha=.88,z=2,head=0)
    for a,b in VEHICLE:
        curve=.23 if (a,b)==('t41','t12') else (-.11 if (a,b)==('t31','t32') else .22)
        arrow(ax,POS[a],POS[b],C['purple'],1.75,'--',curve=curve,alpha=.82,z=2,head=0)
    graph_bases(ax)
    # schematic labels
    legend=[Line2D([0],[0],color=C['charcoal'],lw=2,label='Job precedence (directed)'),
            Line2D([0],[0],color=C['orange'],lw=2,ls='--',label='Example machine disjunctions (unordered)'),
            Line2D([0],[0],color=C['purple'],lw=2,ls='--',label='Example vehicle disjunctions (unordered)'),
            Line2D([0],[0],marker='s',linestyle='None',color=C['blue'],markerfacecolor='#EDF2FA',markersize=11,label='Transport task T'),
            Line2D([0],[0],marker='o',linestyle='None',color=C['blue'],markerfacecolor='white',markersize=11,label='Production operation O')]
    fig.legend(handles=legend,loc='lower center',bbox_to_anchor=(.5,.098),frameon=False,ncol=3,fontsize=10)
    fig.text(.05,.045,'Task-node diagram only. Resource conflicts are schematic examples; the full set of possible vehicle/machine disjunctions is omitted for readability.',fontsize=9.7,color='#526476')
    save(fig,'02_disjunctive_graph_like_fig3.png')


def weighted_schedule(cfg, records, trips):
    G=nx.DiGraph(); machine_by_operation={}; processing={}
    for r in records:
        key=f'o{r["job"]}{r["operation"]}'
        machine_by_operation[key]=f'M{r["machine"]}'
        processing[key]=float(r['end'])-float(r['start'])
    R=nx.Graph()
    for a,b,d in cfg['edges']:
        R.add_edge(a,b,weight=float(d)*float(cfg['distance_scale']))
    task={f't{t["job"]}{t["operation"]}':t for t in trips}
    for tkey,t in task.items():
        ok=f'o{t["job"]}{t["operation"]}'
        G.add_edge(tkey,ok,weight=nx.shortest_path_length(R,t['source'],t['target'],weight='weight'),kind='loaded')
    groups=defaultdict(list)
    for r in records:groups[int(r['job'])].append(r)
    for jid, rs in groups.items():
        rs.sort(key=lambda r:r['operation'])
        for a,b in zip(rs,rs[1:]):
            p=f'o{jid}{a["operation"]}'
            q=f't{jid}{b["operation"]}'
            G.add_edge(p,q,weight=processing[p],kind='job')
        initial=f't{jid}{rs[0]["operation"]}'
        release=float(cfg['dynamic_job']['release'] if jid==int(cfg['dynamic_job']['id']) else 0)
        # EJOR model does not include dynamic releases: this is an explicit extension.
        G.add_edge('S',initial,weight=release,kind='release')
        G.add_edge(f'o{jid}{rs[-1]["operation"]}','E',weight=processing[f'o{jid}{rs[-1]["operation"]}'],kind='completion')
    for a,b in MACHINE:G.add_edge(a,b,weight=processing[a],kind='machine')
    for a,b in VEHICLE:
        before=task[a];after=task[b]
        # Outgoing vehicle arc = loaded travel from current transport task
        # + empty travel from its destination to the next task pickup.
        current_loaded=nx.shortest_path_length(R,before['source'],before['target'],weight='weight')
        empty=nx.shortest_path_length(R,before['target'],after['source'],weight='weight')
        G.add_edge(a,b,weight=current_loaded+empty,kind='vehicle')
    if not nx.is_directed_acyclic_graph(G):raise ValueError('Selected schedule graph contains a directed cycle')
    return G,nx.dag_longest_path(G,weight='weight'),nx.dag_longest_path_length(G,weight='weight')


def fig3_selected(cfg,records,trips):
    G,critical,value=weighted_schedule(cfg,records,trips)
    fig,ax=graph_axes();setup(fig,title='Figure C  |  Directed graph for the selected small-case schedule',
        subtitle='Comparable to EJOR Fig. 5. Arrows orient the chosen machine and AGV orders; weights here use free-flow travel.')
    critical_edges=set(zip(critical,critical[1:]))
    # Draw job precedence: use red if critical; otherwise black.
    for group in JOBPATHS:
        for a,b in zip(group,group[1:]):
            color=C['red'] if (a,b) in critical_edges else C['charcoal']
            arrow(ax,POS[a],POS[b],color,2.7 if color==C['red'] else 1.5,z=4,head=12)
    for a,b in MACHINE:
        color=C['red'] if (a,b) in critical_edges else C['orange']
        arrow(ax,POS[a],POS[b],color,2.7 if color==C['red'] else 2.,curve=.2,z=4,head=13)
    for a,b in VEHICLE:
        color=C['red'] if (a,b) in critical_edges else C['purple']
        curve=(-.25 if (a,b)==('t11','t31') else .18 if (a,b)==('t21','t41') else .45 if (a,b)==('t41','t12') else -.16)
        arrow(ax,POS[a],POS[b],color,2.7 if color==C['red'] else 2.,curve=curve,z=4,head=13)
    for n,(x,y) in POS.items():
        node(ax,'0' if n=='S' else '*' if n=='E' else n.replace('t','T').replace('o','O'),x,y,
             's' if n=='S' else 'e' if n=='E' else 't' if n.startswith('t') else 'o')
    for jid,y in [(1,3.62),(2,2.45),(3,1.27),(4,.10)]:
        ax.text(-.28,y+.37,f'J{jid}',fontsize=10,color=C['navy'],fontweight='bold')
    leg=[Line2D([0],[0],color=C['charcoal'],lw=2,label='Job precedence'),
         Line2D([0],[0],color=C['orange'],lw=2,label='Machine order'),
         Line2D([0],[0],color=C['purple'],lw=2,label='AGV task order'),
         Line2D([0],[0],color=C['red'],lw=3,label='Free-flow longest path')]
    fig.legend(handles=leg,loc='lower center',bbox_to_anchor=(.5,.13),ncol=4,frameon=False,fontsize=10)
    fig.text(.05,.095, f'Free-flow selected-order longest path = {value:g}: '+' → '.join(x.replace('t','T').replace('o','O') for x in critical),fontsize=10,color=C['red'],fontweight='bold')
    fig.text(.05,.057,'Outgoing from T11: T11→O11 = loaded 2; T11→T31 = loaded 2 + empty (M0→LU) 2 = 4. Job 4 is released at t=4.',fontsize=9.6,color=C['navy'])
    fig.text(.05,.028,'Observed simulation Cmax = 19 (NOT 17): this abstract graph omits traffic reservations, which delay the selected movements.',fontsize=10,color='#8B2727',fontweight='bold')
    save(fig,'03_directed_schedule_like_fig5.png')
    return value


def fig4_gantt(cfg,records,trips,events):
    fig,axes=plt.subplots(2,1,figsize=(15.6,9.2),sharex=True,gridspec_kw={'height_ratios':[1.05,1]})
    setup(fig,title='Figure D  |  Vehicle and machine Gantt charts (actual simulation trace)',
        subtitle='Comparable to EJOR Fig. 6. Includes edge-reservation waiting (unlike the paper\'s free-flow graph).')
    fig.subplots_adjust(left=.10,right=.97,top=.87,bottom=.16,hspace=.22)
    machines=[f'M{i}' for i in range(cfg['machines'])]
    my={m:len(machines)-1-i for i,m in enumerate(machines)}
    ay={1:1,2:0}
    ax=axes[1]
    for r in records:
        y=my[f'M{r["machine"]}'];x=r['start'];w=r['end']-x
        ax.barh(y,w,left=x,height=.60,color=JCOL[r['job']],edgecolor='white',lw=1,zorder=3)
        ax.text(x+w/2,y,f'J{r["job"]}.O{r["operation"]}',ha='center',va='center',color='white',weight='bold',fontsize=10,zorder=4)
    ax.set_yticks(list(my.values()),list(my.keys()))
    ax.set_ylim(-.65,2.75)
    ax.set_title('Production operations on machines',loc='left',fontweight='bold',fontsize=12,color=C['navy'])
    ax=axes[0]
    for t in trips:
        y=ay[int(t['agv_id'])];cursor=float(t['empty_start']);td=f'J{t["job"]}.O{t["operation"]}'
        for u,v,a,b in t['empty_segments']:
            a=float(a);b=float(b)
            if a>cursor+1e-8:
                ax.barh(y,a-cursor,left=cursor,height=.68,color=C['wait'],ec='#D97474',lw=.8,zorder=3)
                if a-cursor>=1.1:ax.text((cursor+a)/2,y,'edge wait',ha='center',va='center',fontsize=8,color='#8D3434',zorder=4)
            ax.barh(y,b-a,left=a,height=.68,color=C['empty'],hatch='///',edgecolor='#758497',lw=.6,zorder=3)
            if b-a>=1.0:ax.text((a+b)/2,y,'empty',ha='center',va='center',fontsize=8,color=C['charcoal'],zorder=4)
            cursor=b
        for u,v,a,b in t['loaded_segments']:
            a=float(a);b=float(b)
            if a>cursor+1e-8:
                ax.barh(y,a-cursor,left=cursor,height=.68,color=C['wait'],ec='#D97474',lw=.8,zorder=3)
                if a-cursor>=1.1:ax.text((cursor+a)/2,y,'edge wait',ha='center',va='center',fontsize=8,color='#8D3434',zorder=4)
            ax.barh(y,b-a,left=a,height=.68,color=JCOL[t['job']],edgecolor='white',lw=.6,zorder=3)
            cursor=b
        # Print transport task label above each loaded journey, even if multi-segment.
        loaded=t['loaded_segments']
        if loaded:
            a=loaded[0][2];b=loaded[-1][3]
            ax.text((a+b)/2,y+.40,td,ha='center',va='bottom',fontsize=8.3,weight='bold',color=JCOL[t['job']],zorder=5)
    ax.set_yticks([1,0],['AGV 1','AGV 2'])
    ax.set_ylim(-.65,1.85)
    ax.set_title('AGV movements: loaded / empty / edge waiting',loc='left',fontweight='bold',fontsize=12,color=C['navy'])
    for a in axes:
        a.axvline(4,ls='--',lw=1.7,color=C['purple'],zorder=1)
        a.set_xlim(0,20.3)
        a.set_xticks(range(0,21,2))
        a.grid(axis='x',color='#DDE5EC',lw=.65,zorder=0)
        a.spines[['top','right','left']].set_visible(False)
        a.tick_params(axis='y',length=0)
    axes[1].text(4.12,2.57,'t = 4: J4 released',color=C['purple'],fontsize=10,weight='bold')
    # Tick labels already identify the time axis; omit a redundant xlabel so it does not overlap the legend.
    legend=[Patch(fc=JCOL[j],label=f'Job {j}') for j in range(1,5)]
    legend += [Patch(fc=C['empty'],ec='#758497',hatch='///',label='Empty travel'),Patch(fc=C['wait'],label='Wait for reserved edge')]
    fig.legend(handles=legend,loc='lower center',bbox_to_anchor=(.5,.098),ncol=6,frameon=False,fontsize=9)
    fig.text(.105,.048,'Cmax = 19  |  Total tardiness = 12  |  Request queue wait = 5  |  Edge wait = 6  |  Delayed edge entries = 3',fontsize=11,color=C['navy'],fontweight='bold')
    fig.text(.105,.026,'Request queue wait is NOT plotted as AGV edge wait. Blank intervals indicate no scheduled AGV movement.',fontsize=9.4,color='#536477')
    save(fig,'04_machine_vehicle_gantt_like_fig6.png')


def fig5_traffic(trips,events):
    trace=[]
    for t in trips:
        for mode in ('empty','loaded'):
            for u,v,a,b in t[f'{mode}_segments']:
                if {u,v}=={'LU','M0'}:
                    trace.append(dict(a=float(a),b=float(b),id=t['agv_id'],job=t['job'],op=t['operation'],mode=mode,source=u,target=v))
    trace.sort(key=lambda r:r['a'])
    fig,ax=plt.subplots(figsize=(14.7,5.6));setup(fig,title='Figure E  |  Capacity-1 traffic reservation on the LU–M0 road',
            subtitle='Physical road occupancy extracted from the real AGV trip log; both directions share the same capacity.')
    fig.subplots_adjust(left=.07,right=.96,top=.80,bottom=.22)
    ax.set_xlim(0,12.0);ax.set_ylim(-.8,1.95)
    for s in trace:
        y=1.0 if s['id']==1 else 0.0
        color=JCOL[s['job']] if s['mode']=='loaded' else C['empty']
        ax.barh(y,s['b']-s['a'],left=s['a'],height=.58,color=color,ec=C['charcoal'],lw=.7,zorder=3,
                hatch='///' if s['mode']=='empty' else None)
        ax.text((s['a']+s['b'])/2,y+.02,('L ' if s['mode']=='loaded' else 'E ')+f"J{s['job']}",fontsize=9,
                color='white' if s['mode']=='loaded' else C['charcoal'],weight='bold',ha='center',va='center')
    ax.axvline(4,ls='--',color=C['purple'],lw=1.8)
    ax.text(4.15,1.65,'J4 arrives at t = 4',color=C['purple'],weight='bold',fontsize=11)
    ax.set_yticks([1,0],['AGV 1','AGV 2']);ax.set_xticks(range(0,13,2));ax.set_xlabel('Time')
    ax.grid(axis='x',color='#DDE5EC');ax.spines[['top','right','left']].set_visible(False)
    fig.text(.075,.13,'Road occupancy: [0,2] AGV1 (loaded J1); [2,4] AGV2 (loaded J2); [4,6] AGV1 (empty); [6,8] AGV2 (empty); [8,10] AGV2 (loaded J4).',fontsize=9.4,color=C['navy'])
    fig.text(.075,.09,'These intervals do not overlap. Three edge-entry delays are counted across the full simulation; they are not physical collisions.',fontsize=9.4,color='#8B2727')
    save(fig,'05_traffic_edge_reservation.png')


def main():
    cfg, records, trips, events=load_data()
    fig1_layout(cfg)
    fig2_disjunctive()
    value=fig3_selected(cfg,records,trips)
    fig4_gantt(cfg,records,trips,events)
    fig5_traffic(trips,events)
    print(f'Selected-order free-flow longest path: {value:g} (actual traffic-aware simulation makespan: 19)')
    print('All figures created in:', OUTPUT.relative_to(ROOT))


if __name__=='__main__':
    main()
