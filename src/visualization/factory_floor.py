"""Presentation-only top-down factory floor geometry for recorded AGV traces.

The physical *graph*, directedness, edge durations, and reservations are read
from simulation CSV + instance config. Screen coordinates are illustrative; the
geometry does not create road edges, shortcuts, capacities, or travel delays.
This module has no Pygame dependency so geometry can be regression-tested.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
from typing import Iterable

Point = tuple[int, int]
Edge = tuple[str, str, float]


def path_key(src: str, dst: str, directed: bool = False) -> tuple[str, str]:
    return (src, dst) if directed else tuple(sorted((src, dst)))


def point_on_polyline(points: list[Point], alpha: float, lateral: float = 0.0) -> tuple[float, float]:
    """Interpolate a recorded edge in screen space without changing its timing."""
    if not points:
        raise ValueError('Empty route')
    if len(points) == 1:
        return points[0]
    alpha = min(1., max(0., alpha))
    spans = [math.dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(spans)
    if total < 1e-9:
        return points[0]
    remaining = alpha * total
    for i, length in enumerate(spans):
        a, b = points[i], points[i + 1]
        if remaining <= length or i == len(spans) - 1:
            frac = min(1., remaining / max(length, 1e-9))
            x = a[0] + (b[0] - a[0]) * frac
            y = a[1] + (b[1] - a[1]) * frac
            if lateral:
                x -= lateral * (b[1] - a[1]) / max(length, 1e-9)
                y += lateral * (b[0] - a[0]) / max(length, 1e-9)
            return x, y
        remaining -= length
    return points[-1]


def polyline_midpoint(points: list[Point]) -> tuple[float, float]:
    return point_on_polyline(points, .5)


def _dedup(points: list[Point]) -> list[Point]:
    result: list[Point] = []
    for pt in points:
        if not result or pt != result[-1]:
            result.append(pt)
    return result


def _orthogonal(src: Point, dst: Point, *, horizontal_first: bool) -> list[Point]:
    if src[0] == dst[0] or src[1] == dst[1]:
        return [src, dst]
    bend = (dst[0], src[1]) if horizontal_first else (src[0], dst[1])
    return [src, bend, dst]


@dataclass(frozen=True)
class TransportMoment:
    time: float
    kind: str  # pickup / delivery
    agv: int
    job: int
    operation: int
    node: str


def transport_moments(scenario) -> list[TransportMoment]:
    """Pickup/delivery timestamps from actual loaded segments, never guessed.

    Trips can span many loaded edge segments and stationary reservation waits.
    Pickup is the first loaded-edge entry; delivery is the last loaded-edge end.
    We do not synthesize pickup/drop durations or alter job processing events.
    """
    grouped = defaultdict(list)
    for segment in scenario.segments:
        if segment.movement == 'loaded':
            grouped[(segment.agv, segment.job, segment.operation)].append(segment)
    moments = []
    for trip in scenario.trips:
        pieces = grouped.get((trip.agv, trip.job, trip.operation), [])
        if not pieces:
            continue  # zero-distance transfer: no animated road pickup
        first = min(pieces, key=lambda s: s.start)
        last = max(pieces, key=lambda s: s.end)
        moments.extend((
            TransportMoment(first.start, 'pickup', trip.agv, trip.job, trip.operation, first.src),
            TransportMoment(last.end, 'delivery', trip.agv, trip.job, trip.operation, last.dst),
        ))
    return sorted(moments, key=lambda e: (e.time, e.agv, e.kind))


def recent_moments(moments: list[TransportMoment], time: float, window: float, limit=3):
    return [m for m in moments if 0 <= time - m.time <= window][-limit:]


def build_floor_layout(
    case: str, machine_labels: Iterable[str], edges: Iterable[Edge],
    x: int, y: int, w: int, h: int,
) -> dict:
    """Construct a static plan whose road keys exactly match source graph.

    `stations`: equipment label centers; `nodes`: adjacent aisle/dock points.
    `edge_paths` is keyed by logical edges and stores its own orientation, so
    traversing undirected edges backwards works correctly.
    """
    names = list(machine_labels)
    edges = list(edges)
    if case not in ('small', 'paper', 'custom', 'benchmark'):
        raise ValueError(f'Unsupported factory layout case {case}')
    def P(xx, yy):
        return (round(x + xx * w), round(y + yy * h))
    directed = case == 'paper'
    nodes: dict[str, Point] = {}
    stations: dict[str, Point] = {}
    candidates: dict[tuple[str, str], list[Point]] = {}
    area = []
    decorations = []

    if case == 'benchmark' or (case == 'custom' and len(names) >= 7):
        # The Mk08 input has LU-Mi spokes and a 10-machine ring. Lay that
        # topology out as two rows of work cells and a central loading hub.
        columns = math.ceil(len(names) / 2)
        xs = [0.17 + .66 * i / max(1, columns - 1) for i in range(columns)]
        ring_places = [(xx, .34) for xx in xs] + [(xx, .68) for xx in reversed(xs)]
        nodes = {'LU': P(.50, .51)}
        stations = {'LU': P(.50, .51)}
        for idx, name in enumerate(names):
            px, py = ring_places[idx]
            nodes[name] = P(px, py)
            stations[name] = P(px, .12 if idx < columns else .90)
        # Bench graph edges connect consecutive machines, with the last
        # machine linked back to the first, and LU directly to all machines.
        # Do not add other physical connections to the route model.
        decorations = [
            (P(.08,.045), P(.92,.21), 'TOP WORK CELLS'),
            (P(.08,.80), P(.92,.98), 'BOTTOM WORK CELLS'),
        ]
    elif case == 'paper':
        nodes = {'LU': P(.12,.75), 'M1': P(.40,.26), 'M2': P(.87,.26), 'M3': P(.63,.75)}
        stations = {'LU': P(.12,.92), 'M1': P(.40,.075), 'M2': P(.87,.075), 'M3': P(.63,.92)}
        cross = {'a':P(.28,.75),'b':P(.28,.26),'c':P(.63,.26),'d':P(.87,.75)}
        candidates = {
            ('LU','M1'): [nodes['LU'],cross['a'],cross['b'],nodes['M1']],
            ('M1','M2'): [nodes['M1'],cross['c'],nodes['M2']],
            ('M2','M3'): [nodes['M2'],P(.87,.75),nodes['M3']],
            ('M3','LU'): [nodes['M3'],cross['a'],nodes['LU']],
            ('M1','M3'): [nodes['M1'],cross['c'],nodes['M3']],
            ('M3','M1'): [nodes['M3'],cross['c'],nodes['M1']],
        }
    elif case == 'small':
        nodes = {'LU':P(.11,.72), 'M0':P(.35,.26),'M1':P(.61,.72),'M2':P(.87,.26)}
        stations = {'LU':P(.11,.91),'M0':P(.35,.08),'M1':P(.61,.91),'M2':P(.87,.08)}
        candidates = {
            ('LU','M0'): [nodes['LU'], P(.35,.72), nodes['M0']],
            ('LU','M1'): [nodes['LU'], nodes['M1']],
            ('M0','M1'): [nodes['M0'], P(.35,.72),nodes['M1']],
            ('M1','M2'): [nodes['M1'], P(.61,.26),nodes['M2']],
        }
    else:  # custom with at most six machines
        slots = [(xx,.28) for xx in (.27,.52,.77)] + [(xx,.72) for xx in (.27,.52,.77)]
        nodes = {'LU':P(.09,.49)}
        stations = {'LU':P(.09,.71)}
        for idx, name in enumerate(names):
            px, py = slots[idx]
            nodes[name] = P(px,py)
            stations[name] = P(px,.08 if idx < 3 else .92)

    edge_paths = {}
    edge_direction = {}
    for i,(src,dst,_) in enumerate(edges):
        if src not in nodes or dst not in nodes:
            raise ValueError(f'Road references unknown floor location: {src}->{dst}')
        key = path_key(src, dst, directed)
        route = candidates.get((src,dst))
        if route is None and not directed:
            reverse = candidates.get((dst,src))
            if reverse is not None:
                route = list(reversed(reverse))
        if route is None:
            if case == 'benchmark' and src != 'LU' and dst != 'LU':
                # Adjacent nodes on the input ring have direct ring aisles.
                route = _orthogonal(nodes[src], nodes[dst], horizontal_first=True)
            elif case == 'benchmark':
                # Direct LU connection: private visual spoke of its road edge.
                route = [nodes[src],nodes[dst]]
            else:
                route = _orthogonal(nodes[src],nodes[dst], horizontal_first=(i % 2 == 0))
        route = _dedup(route)
        if len(route) < 2:
            raise ValueError(f'Invalid on-screen route for {src}->{dst}')
        if route[0] != nodes[src] or route[-1] != nodes[dst]:
            raise ValueError(f'Route geometry points do not match {src}->{dst}')
        edge_paths[key] = route
        edge_direction[key] = (src,dst)

    # Only display roads in the input network; no additional shortcuts.
    aisles = list(edge_paths.values())
    return dict(
        nodes=nodes, stations=stations, edge_paths=edge_paths,
        edge_direction=edge_direction, aisles=aisles, decorations=decorations,
        directed=directed, case=case, dense=(len(names) >= 7),
        title='FACTORY FLOOR · TOP VIEW',
        subtitle=('EJOR directed paths (no road-capacity constraints)'
                  if directed else f'{len(edges)} modeled road edges · capacity 1'),
    )


def oriented_route(layout: dict, src: str, dst: str) -> list[Point]:
    key = path_key(src,dst,layout['directed'])
    points = layout['edge_paths'].get(key)
    if points is None:
        raise KeyError(f'No road edge {src}->{dst} in the original network')
    if layout['edge_direction'][key] == (src,dst):
        return points
    if layout['directed']:
        raise KeyError(f'Reverse direction {src}->{dst} not modeled')
    return list(reversed(points))
