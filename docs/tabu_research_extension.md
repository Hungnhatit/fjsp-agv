# First-stage Tabu Search and professor-meeting evidence

This extension implements a **working but deliberately limited Tabu Search** over production-operation **machine assignments**. It is an adaptation inspired by the idea of Tabu Search in Berterottière et al. (EJOR 2024), **not** the integrated search proposed in the paper.

## Scope and mathematical decisions

For every production operation `u=(job_id, operation_index)` let `M_u` be the eligible machine set. A schedule is generated for a choice vector `a(u) in M_u`. A neighbor changes a single production assignment from `a(u)=m` to `a'(u)=m'`, with `m' in M_u` and `m' != m`.

The event-driven simulator retains FIFO production dispatch, estimated-earliest-delivery AGV selection, and the chosen Fixed, Reactive, or Traffic-aware routing policy. It reconstructs loaded/empty trips, capacity-one undirected edge reservations and all machine processing intervals **from scratch** for every candidate.

The Tabu Search uses:

1. **Initial solution:** full original heuristic schedule.
2. **Neighborhood:** one-operation machine reassignment.
3. **Feasibility:** independent `validate_simulation()` (machine/AGV scheduling and physical road-edge reservations).
4. **Score:** lexicographically minimize `(makespan, total tardiness, edge waiting, queue waiting)`.
5. **Tabu memory:** prevent reversing a recent assignment for `tabu_tenure` iterations, with aspiration if the move improves the global best.
6. **Output:** best feasible schedule, move history, machine assignment changes and Machine/AGV Gantt PNGs.

The algorithm may move to a worse schedule as part of exploration; the **best recorded** solution is returned. `seed` and candidate limits make the experiment reproducible. There is no global optimality guarantee.

## What is **not implemented**

- The paper's exact solution representation, integrated production and transportation neighborhood operators, fast O(1) head/tail screening, R1–R4 class rules or its full Tabu Search.
- Direct vehicle-assignment and vehicle-sequencing moves; vehicle choices are re-decoded heuristically when the machine plan changes.
- Freeze-safe, **online** Tabu Search at an arrival event. This implementation optimizes an **offline full-horizon** schedule for an instance with release times. For actual online rescheduling, only uncommitted decisions may be revised while active/previous work must be held fixed; the project already has separate bounded freeze-safe rescheduling experiments.
- Node-capacity safety or deadlock-free traffic guarantees beyond the existing **edge-capacity-one** reservation model.

## Commands from project root

```bash
python -m tools.experiments.run_tabu_search --case small --policy reactive --iterations 12 --candidates 12
python -m tools.experiments.compare_policies --case small
python -m tools.experiments.compare_policies --case benchmark --agvs 2
python -m tools.experiments.run_tabu_search --case benchmark --policy reactive --agvs 2 --iterations 4 --candidates 6
python -m tools.experiments.run_tabu_search --case small --policy reactive --stochastic-trials 30 --uncertainty 0.15
python -m unittest tests.test_tabu_research -v
```

Main output locations:

- `results/research/tabu/<case>/<policy>_<agvs>agv/summary.json`
- `results/research/tabu/<case>/<policy>_<agvs>agv/search_history.csv`
- `results/research/tabu/<case>/<policy>_<agvs>agv/machine_assignments.csv`
- `results/research/tabu/<case>/<policy>_<agvs>agv/baseline_gantt.png`
- `results/research/tabu/<case>/<policy>_<agvs>agv/tabu_gantt.png`
- `results/research/tabu/<case>/<policy>_<agvs>agv/heuristic_*.csv` and `tabu_best_*.csv`: normalized machine/AGV/road-edge traces
- `results/research/policies/<case>/<agvs>agv/comparison.md`, `policy_summary.csv`, `job_completion.csv`, `operation_trace.csv`

## Verified small instance, Reactive, 2 AGVs

With 12 requested iterations, 12 moves sampled per iteration and seed 7, this local run found a feasible **makespan 19 -> 15** schedule and **total tardiness 12 -> 3**. Two assignments differ from the baseline: `J1-O1: M0 -> M1`, `J3-O1: M2 -> M0`. The search evaluated eight unique feasible schedules. This is *not* proof of global optimality, and it changes full-horizon decisions; compare it against the original heuristic on the **same** instance and policy.

## Why Fixed can have a better Cmax despite Traffic-aware reducing waits

Run `python -m tools.experiments.compare_policies --case benchmark --agvs 2`. All three policies use identical production heuristics and the same road-edge capacity constraints. The generated report shows observed **per-job completions**, **operation and delivery times**, routes, loaded/empty distances and waits. An example 2-AGV run has:

| Policy | Makespan | Edge waiting | Loaded travel distance | Empty travel distance |
|---|---:|---:|---:|---:|
| Fixed | 967.67 | 46.33 | 1029.33 | 749.67 |
| Reactive | 997.67 | 52.33 | 1050.00 | 745.33 |
| Traffic-aware | 1040.00 | 14.67 | 1132.00 | 821.00 |

Traffic-aware's **total loaded and empty distances are longer in this run** (an observed route-level tradeoff). This is compatible with lower edge waiting but higher makespan. Do not claim this distance difference *proves* why makespan worsened without tracing the limiting precedence/resource chain or running a controlled counterfactual. The report identifies candidate operations and differing deliveries for closer inspection.

## Stochastic factor: road travel-time sensitivity

`--stochastic-trials N --uncertainty 0.15` independently perturbs each road's travel time by a bounded uniform multiplier `[0.85,1.15]` for each scenario. It holds each sampled road's travel time **constant during that entire run**. The baseline heuristic and fixed optimized machine assignment are evaluated on the **same sampled network**. This is a reproducible **scenario-based sensitivity test**, not a complete stochastic, per-trip/per-edge runtime model or risk-aware Tabu Search.

Next research phase: represent uncertainty explicitly per trip, sample with common random numbers, enforce dynamic reservations on realized time, evaluate robustness (e.g. mean/95th percentile makespan), and only then add freeze-safe online TS at job arrivals.

## Suggested concise oral explanation

> The reference paper develops an integrated Tabu Search over production and transportation scheduling decisions. My current research extension is a first-stage Tabu Search focused on machine reassignment. Each candidate is decoded through the existing AGV simulator and checked for machine capacity, job precedence and capacity-one road-edge conflicts. For the Small Instance, it improved makespan from 19 to 15 in a deterministic offline comparison. It is not yet a reproduction of the paper's full method or an online stochastic optimizer. I also generated trace-level comparisons for Fixed, Reactive and Traffic-aware policies and started testing travel-time uncertainty by paired scenario simulation.
