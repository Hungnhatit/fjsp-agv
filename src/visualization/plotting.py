"""Paper-style Gantt: vehicle lanes above machine lanes."""
from __future__ import annotations
from pathlib import Path


def gantt_row_labels(sim) -> list[str]:
    """Rows in display order (top to bottom), independent of plotting backend."""
    return [f"AGV{x.agv_id}" for x in sim.agvs] + [f"M{i}" for i in range(sim.instance.machines)]


def draw_gantt(sim, result, destination: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    # Top-to-bottom order matches EJOR Fig. 6: vehicles first, machines below.
    rows = gantt_row_labels(sim)
    height = min(15, max(4, 0.46 * len(rows) + 2))
    fig, ax = plt.subplots(figsize=(14, height))
    pos = {name: len(rows) - 1 - i for i, name in enumerate(rows)}
    colors = plt.get_cmap("tab20")

    def block(row, left, right, color, label="", edgecolor=None):
        if right <= left + 1e-9:
            return
        y = pos[row]
        ax.barh(y, right-left, left=left, height=.75, color=color,
                edgecolor=edgecolor or color, linewidth=.4)
        if label and (right-left > max(1.8, .035 * result.metrics.makespan)):
            ax.text((left+right)/2, y, label, ha="center", va="center", fontsize=6.8,
                    color="black" if color in ("#e2e8f0", "#ffb4ac") else "white")

    for r in result.records:
        block(f"M{r.machine}", r.start, r.end, colors((r.job-1)%20), f"J{r.job}.{r.operation}")
    for trip in result.trips:
        row = f"AGV{trip.agv_id}"
        cursor = trip.empty_start
        for u,v,a,b in trip.empty_segments:
            if a > cursor + 1e-9:
                block(row, cursor, a, "#ffb4ac", "wait")
            block(row, a, b, "#e2e8f0", "empty", "#64748b")
            cursor = b
        for u,v,a,b in trip.loaded_segments:
            if a > cursor + 1e-9:
                block(row, cursor, a, "#ffb4ac", "wait")
            block(row, a, b, colors((trip.job-1)%20), f"J{trip.job}.{trip.operation}")
            cursor = b

    ax.set_yticks(list(pos.values()))
    ax.set_yticklabels(rows, fontsize=8)
    ax.set_xlabel("Simulation time")
    ax.set_xlim(0, result.metrics.makespan * 1.02 + 1)
    ax.grid(axis="x", alpha=.2)
    ax.set_axisbelow(True)
    ax.set_title(f"{sim.instance.name} | {result.policy}: Cmax={result.metrics.makespan:.2f}, "
                 f"edge wait={result.metrics.edge_wait:.2f}", loc="left", fontsize=11)
    # Keep the legend below the x-axis label instead of allowing overlap.
    fig.tight_layout(rect=(0, 0.15, 1, 1))
    fig.legend(handles=[Patch(facecolor="#e2e8f0", edgecolor="#64748b", label="Empty travel"),
                        Patch(facecolor="#ffb4ac", label="Blocked at edge"),
                        Patch(facecolor=colors(1), label="Production / loaded travel")],
               fontsize=8, loc="lower center", bbox_to_anchor=(.5, .02),
               ncol=3, frameon=False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(destination, dpi=170)
    plt.close(fig)
