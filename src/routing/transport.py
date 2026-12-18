"""Finite-AGV transportation network with explicit physical edge occupancy."""

from __future__ import annotations

from dataclasses import dataclass, field
import heapq
from typing import Dict, List, Tuple
import networkx as nx


@dataclass
class AGV:
    agv_id: int
    node: str = "LU"
    available_time: float = 0.0
    waiting_time: float = 0.0
    empty_distance: float = 0.0
    loaded_distance: float = 0.0


@dataclass
class EdgeReservation:
    start: float
    end: float
    agv_id: int


class TransportNetwork:
    """Undirected physical network.

    One reservation table is used per physical edge, so opposite directions
    share the same resource. This is deliberate: it prevents two AGVs from
    occupying the same single-lane edge in opposite directions at the same time.
    """

    # Raw layout distances (6 machines + LU depot). These are kept as the
    # original "raw" units; __init__ multiplies them by distance_scale.
    _DEFAULT_EDGES = [
        ("LU", "M0", 10.0),
        ("LU", "M1", 12.0),
        ("LU", "M2", 15.0),
        ("LU", "M3", 18.0),
        ("LU", "M4", 20.0),
        ("LU", "M5", 22.0),
        ("M0", "M1", 5.0),
        ("M1", "M2", 5.0),
        ("M2", "M3", 6.0),
        ("M3", "M4", 7.0),
        ("M4", "M5", 8.0),
        ("M0", "M5", 16.0),
    ]

    def __init__(
        self,
        edges: List[Tuple[str, str, float]] | None = None,
        distance_scale: float = 1.0 / 3.0,
    ) -> None:
        """
        edges: optional custom (u, v, distance) layout, in the same "raw"
            units as _DEFAULT_EDGES. If omitted, the built-in 6-machine
            layout is used.
        distance_scale: multiplies every edge distance.

            Calibration note: the raw default layout (LU legs 10-22,
            inter-machine 5-16) was found to be far larger than typical FJSP
            processing times (e.g. Brandimarte Mk01's processing times are
            1-7). Left unscaled, travel time alone completely dominates the
            schedule once AGVs are added (observed makespan ~7x the
            transport-free baseline on Mk01), which makes the resulting
            metrics hard to interpret as a realistic AGV-constrained
            scenario rather than a pure transportation bottleneck. The
            default distance_scale=1/3 brings travel times down to roughly
            3-7, comparable to Mk01's processing-time scale. Because this is
            a *uniform* multiplicative scale, it exactly preserves the
            triangle inequality of the original layout (if d(a,b) <=
            d(a,c)+d(c,b), then k*d(a,b) <= k*d(a,c)+k*d(c,b) for any k>0).
            Pass distance_scale=1.0 to recover the original distances, or
            calibrate a different value when pairing this network with
            another benchmark instance.
        """
        if distance_scale <= 0:
            raise ValueError("distance_scale must be positive")
        self.graph = nx.Graph()
        # Preserve input edge insertion order. NetworkX's weighted shortest-path
        # resolver may choose different equal-length routes when neighbors are
        # reinserted in another order; that changes AGV reservations and Cmax.
        self.edge_definitions: list[tuple[str, str, float]] = []
        for u, v, distance in (edges if edges is not None else self._DEFAULT_EDGES):
            scaled_distance = distance * distance_scale
            self.graph.add_edge(u, v, distance=scaled_distance)
            self.edge_definitions.append((u, v, scaled_distance))

        self.reservations: Dict[Tuple[str, str], List[EdgeReservation]] = {
            self.edge_key(u, v): [] for u, v in self.graph.edges
        }

    @staticmethod
    # identify each physical road edge using a unique key,
    # both travel directions share the same edge reservation,
    # preventing AGVs from using a single-lane edge simultaneously
    def edge_key(u: str, v: str) -> Tuple[str, str]:
        return tuple(sorted((u, v)))

    def distance(self, path: List[str]) -> float:
        return sum(self.graph[u][v]["distance"] for u, v in zip(path, path[1:]))

    def travel_time(self, path: List[str], speed: float = 1.0) -> float:
        return self.distance(path) / speed

    # find the earliest time an AGV can enter a road edge
    # Existing reservations are checked to avoid overlapping movements between different AGVs.
    def _next_free_time(self, u: str, v: str, start: float, duration: float) -> float:
        t = start
        for reservation in sorted(
            self.reservations[self.edge_key(u, v)], key=lambda r: r.start
        ):
            if t + duration <= reservation.start:
                return t
            if t >= reservation.end:
                continue
            t = reservation.end
        return t

    # *----------------------------------------------------------------*
    # Reserve each road edge along the selected AGV route.
    # If an edge is occupied, the AGV waits until it becomes free.
    # Record travel intervals, waiting time, and delayed entries.
    def reserve_path(
        self,
        path: List[str],
        earliest_start: float,
        agv_id: int,
        speed: float,
        policy: str,
    ) -> Tuple[float, float, float, int, float, List[Tuple[str, str, float, float]]]:
        """Reserve a route.

        Returns (start, end, distance, conflicts, edge_delay, segments) where
        segments is a list of (u, v, enter_time, leave_time) and edge_delay is
        the total time the AGV had to wait at nodes for a reserved edge.

        The ``fixed`` option is for reference calculations without reservations.
        DynamicSimulator passes ``reactive`` for actual vehicle movement so
        every executed trip reserves its edges, irrespective of planning policy.
        """
        if len(path) < 2:
            return earliest_start, earliest_start, 0.0, 0, 0.0, []

        current = earliest_start
        total_distance = 0.0
        conflicts = 0
        edge_delay = 0.0
        segments: List[Tuple[str, str, float, float]] = []

        for u, v in zip(path, path[1:]):
            distance = self.graph[u][v]["distance"]
            duration = distance / speed
            if policy == "fixed":
                edge_start = current
            else:
                edge_start = self._next_free_time(u, v, current, duration)
                if edge_start > current + 1e-9:
                    conflicts += 1
                    edge_delay += edge_start - current

            edge_end = edge_start + duration

            if policy != "fixed":
                self.reservations[self.edge_key(u, v)].append(
                    EdgeReservation(edge_start, edge_end, agv_id)
                )

            segments.append((u, v, edge_start, edge_end))
            current = edge_end
            total_distance += distance

        return earliest_start, current, total_distance, conflicts, edge_delay, segments

    # *----------------------------------------------------------------*
    # Find the shortest route between two nodes.
    # Route selection is based on total travel distance
    # without considering current traffic congestion.
    def shortest_path(self, source: str, target: str) -> List[str]:
        """Find the distance-shortest route or raise a clear no-path error."""
        try:
            return nx.shortest_path(self.graph, source, target, weight="distance")
        except (nx.NetworkXNoPath, nx.NodeNotFound) as exc:
            raise ValueError(f"No transport route from {source} to {target}") from exc

    # *----------------------------------------------------------------*
    # Select a route using travel time and traffic penalties.
    # Occupied edges receive additional costs based on reservations, encouraging AGVs to avoid congested routes.
    def traffic_aware_path(
        self, source: str, target: str, start: float, speed: float
    ) -> List[str]:
        """Choose a path using distance plus current occupancy as a time penalty."""

        def weight(u: str, v: str, data: dict) -> float:
            duration = data["distance"] / speed
            key = self.edge_key(u, v)
            occupancy_penalty = 0.0
            for reservation in self.reservations[key]:
                if reservation.end > start:
                    occupancy_penalty += max(0.0, reservation.end - start)
            return duration + occupancy_penalty

        try:
            return nx.shortest_path(self.graph, source, target, weight=weight)
        except (nx.NetworkXNoPath, nx.NodeNotFound) as exc:
            raise ValueError(f"No transport route from {source} to {target}") from exc

    @classmethod
    def for_machine_count(cls, machines: int, distance_scale: float = 1 / 3):
        """Create a reproducible star-and-ring layout for larger FJSP instances.

        This is a *synthetic* layout, not part of the original FJSP benchmark.
        Its depot spokes give every machine a reachable path; ring links
        provide alternatives when a road segment is reserved.
        """
        if machines < 1:
            raise ValueError("machines must be positive")
        edges = [("LU", f"M{i}", float(10 + (i % 7) * 2)) for i in range(machines)]
        if machines > 2:
            edges.extend(
                (f"M{i}", f"M{(i + 1) % machines}", 5.0) for i in range(machines)
            )
        return cls(edges=edges, distance_scale=distance_scale)
