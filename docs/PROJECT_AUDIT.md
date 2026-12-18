# FJSP–AGV: source audit and architecture

## Implemented (verified from Python modules)

| Layer | Modules | Implemented method |
| --- | --- | --- |
| Production + AGV simulation | `src/simulation/simulation.py`, `src/core/fjsp_core.py` | Event-driven schedule; FIFO job-ID priority, optional SPT; greedy machine selection by earliest estimated processing completion; AGV selection by earliest estimated delivery |
| Roads/traffic | `src/routing/transport.py` | NetworkX weighted shortest-path (Dijkstra when nonnegative), congestion-penalized route selection, undirected capacity-one edge reservations |
| Dynamic scheduling experiments | `src/simulation/event_rescheduling.py`, `src/simulation/benchmark_rescheduling.py`, `tools/experiments/` | Bounded, candidate-based replan experiments; frozen commitments when modeling arrivals |
| Static solver and checking | `src/algorithms/fjsp_solver.py`, `tools/verification/verify_static_small_exact.py` | Optional OR-Tools CP-SAT for static FJSP; exhaustive enumeration for a small static instance |
| Reference paper example | `src/data/ejor_paper_example.py`, `tools/build_ejor_example.py`, `tools/plot_ejor_paper_example.py` | Reconstructs published Table 3 / Figure 5–6 schedule as two alternative reference timelines |
| Outputs/validation | `src/reporting/result_export.py`, `src/reporting/policy_workbooks.py`, `src/simulation/validation.py`, `src/core/metrics.py`, `src/visualization/plotting.py` | Structured CSV, Excel workbooks, machine+AGV Gantt, schedule validation, metrics |
| Interfaces | `tools/instance_gui.py`, `tools/instance_editor.py`, `src/visualization/pygame_replay_data.py`, `src/visualization/pygame_visualizer.py`, `tools/pygame_simulator.py` | Tkinter GUI/CLI configuration, Pygame CSV-trace replay |
| Datasets | `data/*.json`, `data/brandimarte_mk08.txt` | Small, project-augmented Brandimarte Mk08, EJOR illustrative example, editable custom instance |
| Notebooks | `notebooks/01_*`–`04_*` | Analysis, comparison, Gantt/reference reporting |

## Not implemented (do NOT claim these in slides)

- The article's integrated **Tabu Search**, move neighborhoods and constant-time move-evaluation theorems.
- Globally optimal FJSP–AGV assignment and sequencing, including traffic as a full optimization model.
- Global re-optimization of already committed operations; bounded replan experiments are not a general dynamic optimizer.
- Intersection/node collision checks, vehicle geometry/kinematics, full deadlock guarantees or a validated industrial digital twin.
- The EJOR 'paper' replay is not an optimization run and does not enforce capacity-one road edges.

## Architecture and safe editing

- `main.py` orchestrates execution. `src/` owns reusable code, **not** generated results.
- `tools/` has stable user-facing CLIs; `tools/experiments`, `tools/figures`, `tools/verification` group non-UI helpers.
- `data/` stores reproducible inputs. Do not drop `brandimarte_mk08.txt` or its checked JSON conversion.
- `results/` is generated and excluded from the source package; the original user's ZIP retains the prior outputs.
- Keep notebook source cells but clear saved output caches.
- `tests/` performs regression checks, several of which require generated traces.

## Checks

Run from the repository root after installing `requirements.txt` and optional extras:

```bash
python main.py --case small --reschedule-small
python main.py --case benchmark --revise-benchmark
python main.py --case custom
python tools/build_ejor_example.py
python tools/plot_ejor_paper_example.py
python -m unittest discover -s tests -v
python tools/pygame_simulator.py --check --all
```

**Research interpretation:** A reduction in road-edge waiting under Traffic-aware policy does not imply lower makespan; all policies still use dispatching heuristics, and machine/AGV decisions are not jointly optimized in this code.
