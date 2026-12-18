# FJSP–AGV project structure

This layout groups **existing** implementations by responsibility. It is a source-code refactor only: scheduling decisions, travel times, road reservations, makespan and recorded playback data have not been redesigned.

```text
fjsp-agv/
├── main.py                         # Stable experiment entry point
├── src/
│   ├── __init__.py                 # src is an importable Python package
│   ├── core/
│   │   ├── fjsp_core.py             # Job, operation, instance and model objects
│   │   └── metrics.py               # Simulation performance metrics
│   ├── algorithms/
│   │   └── fjsp_solver.py           # Optional CP-SAT static FJSP solver
│   ├── simulation/
│   │   ├── simulation.py            # Event-driven scheduling/simulator
│   │   ├── event_rescheduling.py    # Bounded small-instance replanning
│   │   ├── benchmark_rescheduling.py# Bounded Mk08 replanning
│   │   └── validation.py            # Schedule and reservation feasibility checks
│   ├── routing/
│   │   └── transport.py             # Dijkstra, policies, AGVs, edge reservations
│   ├── data/
│   │   ├── custom_instance.py       # Custom instance model and validation
│   │   ├── benchmark_io.py          # Brandimarte input parsing
│   │   └── ejor_paper_example.py    # Reference example schedule reconstruction
│   ├── reporting/
│   │   ├── result_export.py         # CSV data exports
│   │   └── policy_workbooks.py      # XLSX reporting
│   └── visualization/
│       ├── plotting.py              # Static scheduling Gantt charts
│       ├── factory_floor.py         # Fixed factory top-down geometry
│       ├── pygame_replay_data.py    # CSV replay model
│       └── pygame_visualizer.py     # Interactive Pygame viewer
├── tools/
│   ├── instance_gui.py              # Same launch command as before
│   ├── instance_editor.py           # Same launch command as before
│   ├── pygame_simulator.py          # Same launch command as before
│   ├── experiments/                # Study-specific scripts
│   ├── figures/                    # Figure exporters
│   └── verification/               # Exact small static study
├── data/                             # Input datasets and instance JSONs
├── notebooks/                        # Four experiment notebooks
├── tests/                            # Unit and integration tests
├── docs/                             # Research scope, audit and docs
└── results/                          # GENERATED only; not bundled
```

Each package contains `__init__.py`, and imports now use explicit paths, e.g.:

```python
from src.simulation.simulation import DynamicSimulator
from src.routing.transport import TransportNetwork
from src.visualization.pygame_replay_data import load_scenario
```

Run scripts from the **project root**. Stable commands remain unchanged:

```bash
python main.py --case small --reschedule-small
python main.py --case benchmark
python main.py --case custom
python tools/build_ejor_example.py
python tools/instance_gui.py
python tools/pygame_simulator.py --case small --policy reactive
python tools/pygame_simulator.py --check --all
python -m unittest discover -s tests -v
```

All replay and data-driven tests require CSV traces under `results/.source_data/`. Generate the data with `main.py` and the EJOR builder. Benchmark replan replay requires `python main.py --case benchmark --revise-benchmark`. When only validating the source code, omit the replay integration tests or generate their source data first.

The `algorithms/` directory holds the **optional static CP-SAT solver**, not the reference paper's Tabu Search. This project currently implements heuristic dispatching and traffic-aware routing; **integrated Tabu Search is not implemented**.

## Migration from the earlier flat `src/` layout

Replace the whole project folder with the new ZIP or merge its contents carefully. If merging over an existing folder, remove the old top-level `src/*.py` modules so Python does not accidentally use stale versions. Keep user-edited `data/custom_instance.json` and existing `results/` separately before replacing. Virtual environments (`.venv/`) are not included in the source archive.

If your own external scripts imported old modules, update their statements to the package-qualified imports above; the old top-level module names are intentionally not kept as aliases.

## Research experiments (extension)

`src/algorithms/tabu_search.py`: offline first-stage machine-assignment Tabu Search.
`src/experiments/`: policy trace diagnostics and scenario-based travel uncertainty.
`tools/experiments/run_tabu_search.py`: command-line Tabu Search/Gantt/CSV runner.
`tools/experiments/compare_policies.py`: per-policy job/operation/AGV trace comparison.
`notebooks/05_tabu_research.ipynb`: working, documented research notebook.

Run these scripts using `python -m tools.experiments.run_tabu_search ...` and
`python -m tools.experiments.compare_policies ...` from the project root.
Do not claim this is the paper's full integrated Tabu Search; see
`docs/tabu_research_extension.md` for scope and limitations.
