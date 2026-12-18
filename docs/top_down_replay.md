# Pygame top-down factory replay

## Included changes

1. **Benchmark Mk08**: stable overhead floor with LU and machines M0–M9. Every modeled input edge is drawn (10 LU spokes and 10 ring edges); no shortcut edges or new model constraints.
2. **Aisle drawing**: wide gray road ribbons, dashed center markings, machine bays and a LU bay, selected-edge highlighting, and paper-case direction arrows.
3. **Pickup/drop-off visualization**: derives timestamps from the *first and last recorded loaded edge* for each `(AGV, job, operation)` trip. A short pulse and parcel animation marks that time; the parcel remains visible between pickup and delivery, including edge waits. No artificial dwell time is inserted.
4. **Persistent legend** for loaded (blue), empty (purple), edge-wait (orange), pickup (cyan) and drop-off (green); EJOR also displays red shared-road occupancy as a diagnostic.
5. **AGV overlap correction**: park positions depend on AGV ID and the node, not on other AGVs leaving/arriving. Draw-only glyph offsets and connector leaders help at intersections; reported coordinates and road reservations are unaffected.

## Quick start

Install the optional dependency using `python -m pip install -r requirements-pygame.txt`. Generate the source trace first, then open the viewer:

```bash
# Small, including dynamic arrival of J4 at t=4
python main.py --case small --reschedule-small
python tools/pygame_simulator.py --case small --policy reactive --at 4

# Mk08, 10 machines and 4 AGVs
python main.py --case benchmark
python tools/pygame_simulator.py --case benchmark --policy traffic_aware --agvs 4 --at 50

# Published EJOR example (two uncapacitated directed-road scenarios)
python tools/build_ejor_example.py
python tools/pygame_simulator.py --case paper --policy figure6

# Check the CSV-to-replay data integrity without opening a window
python tools/pygame_simulator.py --check --all

# Pure geometry and event tests; no pygame needed
python -m unittest tests.test_factory_floor -v
```

Use Space for pause/play, LEFT/RIGHT to seek, 1/2/3 for policies, `A` for benchmark fleet, `F` for Gantt zoom, and `S` for a screenshot.

## Scientific scope and limits

- The source instance contains *logical road edges and travel time weights*, not surveyed factory floor coordinates. The positions of blocks and bends are illustrative and fixed for each scenario. The 10 Mk08 machines follow a two-row loop around LU for clarity.
- A model edge has the same source/destination node and the same start/end time as in the simulator's CSV. Vehicle animation interpolates along the drawn polyline over that **recorded edge interval**; this does not alter its travel time.
- In a bidirectional case, travel on `M1 -> LU` is visualized along the inverse of `LU -> M1`, correctly preserving the source/destination direction in the CSV.
- Edge waits use the recorded wait intervals and stationary positions. We do **not** simulate node collisions, visual-road-intersection capacity, acceleration, turns or the real vehicle body dynamics.
- Model edge occupancy is capacity-one for Small/Mk08/Custom. The published EJOR example is intentionally not road-edge-capacity constrained. Red highlights there are **diagnostics**, not resolved traffic conflicts.
- Pickup/drop-off indicators are instantaneous schedule events. Colored pulses are deliberately visible briefly after the event, with a window scaled to playback speed; this is not an additional service time or physical delay.
