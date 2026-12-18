# Research scope and experiment provenance

This file documents what the algorithms **do** and **do not** implement, so comparison claims remain defensible.

## Scheduling and travel

- Fixed: shortest-path, free-flow route and travel-time estimates. **Executed travel still reserves edges.**
- Reactive: shortest-path, reservation-aware travel-time estimates.
- Traffic-aware: reservation-penalized route selection with reservation-aware execution.
- All policies: FIFO operation priority; machine chosen by earliest estimated production completion; AGV chosen by estimated delivery time.
- Machine processing times and transportation times share a simulation-time unit. AGV movement is simulated on a connected, undirected network. Each physical road edge has capacity one shared across travel directions.
- Transport request queue wait is time before a vehicle begins the assigned task; road-edge wait is time before entering a reserved edge. They are **separate metrics**.
- Dynamic job arrivals trigger new dispatch decisions. Small/Mk08 revision studies test a **bounded set** of schedules and preserve already-started processing/travel. They do not implement complete global rescheduling.

## Four cases

1. **Small:** Custom-built example with 4 jobs, 3 machines, 2 AGVs, new J4 at time 4. Intended for detailed tracing and mathematical checks, not policy ranking.
2. **Mk08:** Brandimarte Mk08 provides 20 jobs, 10 machines and 225 operations. The 21st copied job, its release time, due-date rule and AGV road graph are **project-defined additions** and are not part of the published benchmark. Six policy/fleet baseline combinations and bounded rescheduling studies are available.
3. **EJOR 2024 paper:** This project recreates the Figure 6 illustrative schedule and Table 3 processing data from Berterottière, Dauzère-Pérès and Yugma (European Journal of Operational Research, 2024). Figure 6 depicts makespan 14; the same sequencing with literal Table 3 processing time gives 13. Specifically, the depicted processing duration of J1's first operation on M2 differs from Table 3. The source paper uses **directed travel-time data without physical road-edge capacity constraints**; projecting the schedule onto its reference roads may show simultaneous physical edge occupancy. Such overlaps are illustrative of a modeling distinction, **not** verified collisions in the reference model. Neither Tabu Search nor the theorems from that paper are implemented in this codebase.
4. **Custom:** User-controlled machine count, AGV count, processing alternatives, due dates, job release times and undirected roads. Uses the **same core simulator** as Small/Mk08. Supports FIFO event-driven job releases, one optional designated `dynamic_job`, three policies and detailed exports; **no custom selective rescheduling experiment** is implemented.

## Validation boundaries

The project checks modeled precedence, machine eligibility and non-overlap, road-edge reservations, AGV travel continuity, and timing/metric consistency. It does **not** fully model node/intersection occupancy, vehicle size, acceleration, multiple-lane effects, generalized deadlocks or physical collision recovery. A CSV replay is not a digital twin validated against a real factory.

The optional CP-SAT solver addresses static production scheduling only, not jointly optimized machine/AGV/traffic decisions. In particular, do not compare its objective with the dynamic simulator makespan as if both solved the same constrained problem.
