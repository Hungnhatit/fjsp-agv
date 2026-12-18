"""Interactive Pygame display of recorded FJSP + finite-AGV executions.

Every moving vehicle follows the physical edge interval exported by the
simulation/transport code; machines use actual processing intervals. This is
an interactive *replay* of a completed deterministic simulation, not a new
optimizer or a continuous-time collision solver.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict

from src.visualization.factory_floor import (
    build_floor_layout,
    path_key,
    oriented_route,
    point_on_polyline,
    polyline_midpoint,
    recent_moments,
    transport_moments,
)
from pathlib import Path

import pygame

from src.visualization.pygame_replay_data import Scenario, available, load_scenario

BASE_W, BASE_H = 1440, 900
NAVY = (13, 23, 43)
DARK = (19, 33, 57)
PANEL = (25, 43, 71)
PANEL2 = (31, 53, 83)
BORDER = (55, 78, 106)
TEXT = (235, 244, 255)
DIM = (158, 178, 203)
GREEN = (75, 222, 173)
BLUE = (76, 175, 235)
ORANGE = (255, 179, 80)
RED = (244, 116, 133)
PURPLE = (181, 143, 244)
VEHICLES = [(57, 208, 224), (253, 166, 81), (181, 139, 245), (93, 219, 149)]
JOBS = [
    (63, 177, 231),
    (113, 206, 160),
    (255, 188, 96),
    (189, 148, 249),
    (242, 122, 143),
    (74, 219, 210),
    (148, 171, 245),
    (233, 206, 119),
]


def job_color(job: int):
    return JOBS[(job - 1) % len(JOBS)]


def blend(a, b, ratio):
    return tuple(int((1 - ratio) * x + ratio * y) for x, y in zip(a, b))


def fmt(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def cap(text, n):
    return text if len(text) <= n else text[: n - 1] + "…"


def gantt_lanes(scenario: Scenario) -> list[str]:
    """Pygame Gantt lanes from top to bottom, consistent with EJOR Figure 6."""
    return [f"V{i}" for i in range(1, scenario.fleet + 1)] + list(
        scenario.machine_labels
    )


class Viewer:
    def __init__(
        self,
        root: Path,
        case="small",
        policy="reactive",
        fleet=2,
        mode="baseline",
        start_time=0.0,
        speed=None,
        headless=False,
    ):
        self.root = Path(root)
        self.entries = available(self.root)
        if not self.entries:
            raise RuntimeError(
                "No results found. Run main.py --case small --reschedule-small first."
            )
        self.headless = headless
        pygame.init()
        pygame.display.set_caption("FJSP + Finite AGVs | Physical Simulation Replay")
        self.window = pygame.display.set_mode((BASE_W, BASE_H), pygame.RESIZABLE)
        self.canvas = pygame.Surface((BASE_W, BASE_H))
        self.clock = pygame.time.Clock()
        self.fonts = {
            size: pygame.font.Font(None, size)
            for size in (12, 14, 15, 16, 18, 19, 20, 22, 24, 26, 30, 34, 38, 46)
        }
        self.scenario = None
        self.t = max(0.0, start_time)
        self.playing = True
        self.zoom = False
        self.gantt_page = 0
        self.help = False
        self.drag = False
        self.message = ""
        self.message_until = 0.0
        self.selected_agv = None
        self.hitboxes: list[tuple[pygame.Rect, str]] = []
        self.speed = speed if speed and speed > 0 else 1.0
        self.set_scenario(case, policy, fleet, mode, initial=True)
        self.t = max(0.0, min(float(start_time), self.scenario.makespan))
        if speed is None:
            self.speed = (
                1.0 if self.scenario.case in ("small", "paper", "custom") else 24.0
            )

    def set_scenario(self, case, policy, fleet, mode, initial=False):
        query = (case, policy, fleet, mode)
        if query not in self.entries:
            if not initial:
                self.notify(
                    f"No exported CSV for {query}; generate data first.", error=True
                )
                return False
            raise FileNotFoundError(
                f"Scenario {query} not exported. Available: {self.entries}"
            )
        sc = load_scenario(self.root, case, policy, fleet, mode)
        errors = sc.validate()
        if errors:
            raise ValueError("Inconsistent CSV data:\n" + "\n".join(errors[:20]))
        self.scenario = sc
        self.transport_events = transport_moments(sc)
        # Actual loaded intervals are used to keep the parcel visible while
        # the AGV is stationary during an in-transit reserved-edge wait.
        interval_events = defaultdict(dict)
        for event in self.transport_events:
            interval_events[(event.agv, event.job, event.operation)][
                event.kind
            ] = event.time
        self.loaded_intervals = {
            key: (values["pickup"], values["delivery"])
            for key, values in interval_events.items()
            if "pickup" in values and "delivery" in values
        }
        self._floor_layout = None
        self.t = 0.0
        self.playing = True
        self.selected_agv = None
        self.gantt_page = 0
        self.speed = 1.0 if case in ("small", "paper", "custom") else 24.0
        self.notify(f"Loaded {case} / {policy} / {fleet} AGVs / {mode}")
        return True

    def notify(self, text, error=False):
        self.message = ("ERROR: " if error else "") + text
        self.message_until = time.monotonic() + 4

    def text(self, surface, string, x, y, color=TEXT, size=22, align="left"):
        img = self.fonts[size].render(str(string), True, color)
        if align == "right":
            x -= img.get_width()
        elif align == "center":
            x -= img.get_width() // 2
        surface.blit(img, (round(x), round(y)))
        return img.get_width()

    def pill(self, surface, rect, label, active=False, action=None, color=None):
        bg = (44, 94, 128) if active else PANEL2
        if color is not None and active:
            bg = blend(color, NAVY, 0.63)
        pygame.draw.rect(surface, bg, rect, border_radius=9)
        pygame.draw.rect(
            surface, color if active and color else BORDER, rect, 1, border_radius=9
        )
        self.text(
            surface,
            label,
            rect.centerx,
            rect.centery - 9,
            TEXT if active else DIM,
            20,
            "center",
        )
        if action:
            self.hitboxes.append((rect, action))

    def panel(self, surface, rect):
        pygame.draw.rect(surface, PANEL, rect, border_radius=14)
        pygame.draw.rect(surface, BORDER, rect, 1, border_radius=14)

    def section_title(self, surface, label, x, y, right=None):
        self.text(surface, label.upper(), x, y, TEXT, 22)
        if right:
            self.text(surface, right, 920, y + 2, DIM, 18, "right")

    def controls(self, surface):
        self.text(surface, "FJSP", 22, 12, BLUE, 38)
        self.text(surface, "+ FINITE AGV SIMULATION", 116, 19, TEXT, 30)
        self.text(
            surface,
            "Recorded events · real physical edge reservations · deterministic playback",
            24,
            48,
            DIM,
            19,
        )
        self.text(
            surface,
            f"t = {fmt(self.t)} / {fmt(self.scenario.makespan)}",
            1414,
            12,
            GREEN,
            34,
            "right",
        )
        self.text(
            surface,
            f"{fmt(self.speed)} simulation time units / second",
            1414,
            48,
            DIM,
            19,
            "right",
        )
        paper = self.scenario.case == "paper"
        controls = [
            ("CASE: " + ("EJOR" if paper else self.scenario.case.upper()), "case", 183),
            (
                ("VIEW: " if paper else "POLICY: ")
                + self.scenario.policy.replace("_", " ").upper(),
                "policy",
                250,
            ),
            (f"FLEET: {self.scenario.fleet} AGVs", "fleet", 155),
            (
                (
                    "PAPER EXAMPLE"
                    if paper
                    else (
                        "REPLANNED"
                        if self.scenario.mode == "rescheduled"
                        else "BASELINE"
                    )
                ),
                "mode",
                140,
            ),
            ("PAUSE" if self.playing else "PLAY", "play", 100),
            ("- SPEED", "slower", 104),
            ("+ SPEED", "faster", 105),
            ("FIT" if self.zoom else "FOCUS", "zoom", 94),
            ("HELP", "help", 85),
            ("RESET", "reset", 88),
        ]
        x = 21
        for label, action, width in controls:
            rect = pygame.Rect(x, 79, width, 42)
            active = action == "play" and self.playing
            if action == "mode":
                active = self.scenario.mode == "rescheduled"
            self.pill(
                surface,
                rect,
                label,
                active,
                action,
                GREEN if action == "play" else BLUE,
            )
            x += width + 9

    def points(self, rect: pygame.Rect):
        inner_x, inner_y = rect.x + 50, rect.y + 62
        inner_w, inner_h = rect.w - 100, rect.h - 117
        if self.scenario.case == "custom":
            count = self.scenario.machines
            if count == 1:
                normalized = {"LU": (0.15, 0.55), "M0": (0.75, 0.50)}
            else:
                normalized = {"LU": (0.5, 0.5)}
                for machine in range(count):
                    theta = -math.pi / 2 + machine * math.tau / count
                    normalized[f"M{machine}"] = (
                        0.5 + 0.42 * math.cos(theta),
                        0.5 + 0.40 * math.sin(theta),
                    )
        elif self.scenario.case == "paper":
            normalized = {
                "LU": (0.12, 0.55),
                "M1": (0.49, 0.15),
                "M2": (0.88, 0.55),
                "M3": (0.49, 0.85),
            }
        elif self.scenario.case == "small":
            normalized = {
                "LU": (0.11, 0.54),
                "M0": (0.44, 0.17),
                "M1": (0.54, 0.83),
                "M2": (0.9, 0.54),
            }
        else:
            normalized = {"LU": (0.5, 0.50)}
            for machine in range(10):
                theta = -math.pi / 2 + machine * math.tau / 10
                normalized[f"M{machine}"] = (
                    0.5 + 0.435 * math.cos(theta),
                    0.5 + 0.43 * math.sin(theta),
                )
        return {
            n: (int(inner_x + x * inner_w), int(inner_y + y * inner_h))
            for n, (x, y) in normalized.items()
        }

    def _factory_layout(self, rect: pygame.Rect):
        """Stable top-down layout, driven exclusively by the scenario road graph."""
        if getattr(self, "_floor_layout", None) is not None:
            return self._floor_layout
        inner = pygame.Rect(rect.x + 29, rect.y + 62, rect.w - 58, rect.h - 113)
        layout = build_floor_layout(
            self.scenario.case,
            self.scenario.machine_labels,
            self.scenario.edges,
            inner.x,
            inner.y,
            inner.w,
            inner.h,
        )
        layout["inner"] = inner
        self._floor_layout = layout
        return layout

    def _draw_road_dashes(self, surface, points, color, period=19, dash=6):
        """Visible dashed road centerlines for the static top-down floor."""
        for a, b in zip(points, points[1:]):
            length = math.dist(a, b)
            if length < 19:
                continue
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            for t in range(8, int(length) - 4, period):
                start = (int(a[0] + t * ux), int(a[1] + t * uy))
                end = (
                    int(a[0] + min(length, t + dash) * ux),
                    int(a[1] + min(length, t + dash) * uy),
                )
                pygame.draw.line(surface, color, start, end, 2)

    def _draw_processing_effect(self, surface, box, op, dense=False):
        """Animate machine processing using the recorded operation times."""

        # Actual processing progress
        duration = max(0.001, op.end - op.start)
        progress = max(0.0, min(1.0, (self.t - op.start) / duration))

        # Pulsating green border
        pulse = (math.sin(self.t * 7) + 1.0) / 2.0
        color = (25, 130 + int(50 * pulse), 95)

        pygame.draw.rect(surface, color, box.inflate(8, 8), 2, border_radius=12)

        # Rotating indicator in the machine's top-right corner
        spinner = pygame.Rect(box.right - 18, box.top + 4, 13, 13)
        angle = self.t * 5

        pygame.draw.arc(surface, color, spinner, angle, angle + 4.1, 2)
        pygame.draw.circle(surface, color, spinner.center, 2)

        # Processing progress bar inside the bottom of the machine
        bar = pygame.Rect(box.x + 6, box.bottom - 5, box.width - 12, 4)

        pygame.draw.rect(surface, (165, 195, 188), bar, border_radius=2)

        if progress > 0:
            filled = pygame.Rect(
                bar.x, bar.y, max(1, round(bar.width * progress)), bar.height
            )
            pygame.draw.rect(surface, (20, 150, 105), filled, border_radius=2)

        # Show completion percentage next to the machine
        if not dense:
            self.text(
                surface, f"{progress:.0%}", box.right + 8, box.y + 15, (25, 112, 82), 14
            )

    def _draw_factory_network(self, surface, rect: pygame.Rect, layout: dict):
        """Draw the same recorded edge trips in an aisle-based factory view.

        Spatial positions are illustrative. Time/AGV/edge ordering is taken
        directly from exported simulator CSV, not inferred from screen length.
        """
        paper = layout["directed"]
        dense = layout["dense"]
        self.section_title(surface, "Fixed factory floor / AGV movement", 38, 148)
        # Keep the capacity disclaimer immediately visible in the title area.
        self.text(surface, layout["subtitle"], 920, 151, DIM, 16, "right")
        inner = layout["inner"]
        floor = pygame.Rect(inner.x - 12, inner.y - 8, inner.w + 24, inner.h + 14)
        pygame.draw.rect(surface, (221, 231, 237), floor, border_radius=17)
        pygame.draw.rect(surface, (126, 148, 165), floor, 2, border_radius=17)

        # Light machine areas and decorative work cells on the fixed floor.
        if dense:
            for top, bottom, label in layout["decorations"]:
                zone = pygame.Rect(
                    top[0], top[1], bottom[0] - top[0], bottom[1] - top[1]
                )
                pygame.draw.rect(surface, (203, 215, 225), zone, border_radius=9)
                pygame.draw.rect(surface, (187, 202, 213), zone, 1, border_radius=9)
        else:
            # A few stationary work cells make the layout read as a factory,
            # without creating extra modeled machine or road nodes.
            zones = [
                pygame.Rect(
                    inner.x + int(inner.w * 0.43),
                    inner.y + int(inner.h * 0.39),
                    int(inner.w * 0.16),
                    int(inner.h * 0.18),
                ),
                pygame.Rect(
                    inner.x + int(inner.w * 0.69),
                    inner.y + int(inner.h * 0.64),
                    int(inner.w * 0.13),
                    int(inner.h * 0.12),
                ),
            ]
            for zone in zones:
                pygame.draw.rect(surface, (207, 218, 227), zone, border_radius=7)
                pygame.draw.rect(surface, (180, 196, 208), zone, 1, border_radius=7)

        active = self.scenario.active_segments(self.t)
        active_by_edge = defaultdict(list)
        for seg in active:
            active_by_edge[path_key(seg.src, seg.dst, paper)].append(seg)
        blocked = set()
        for wait in self.scenario.active_edge_wait(self.t):
            # The same recorded segment that starts at the end of the wait.
            following = [
                s
                for s in self.scenario._by_agv[wait.agv]
                if s.job == wait.job
                and s.operation == wait.operation
                and s.src == wait.node
                and abs(s.start - wait.end) < 0.001
            ]
            if following:
                blocked.add(path_key(following[0].src, following[0].dst, paper))

        # Base physical aisle ribbons. Every ribbon corresponds to a modeled
        # road edge; the visual junctions do NOT introduce new road edges.
        for edge in self.scenario.edges:
            src, dst, _ = edge
            pts = oriented_route(layout, src, dst)
            pygame.draw.lines(
                surface, (84, 111, 130), False, pts, 21 if not dense else 15
            )
            pygame.draw.lines(
                surface, (161, 183, 194), False, pts, 15 if not dense else 10
            )
        for src, dst, _ in self.scenario.edges:
            self._draw_road_dashes(
                surface, oriented_route(layout, src, dst), (225, 232, 231)
            )

        # Highlight actual edge occupation and edge-reservation waiting.
        for src, dst, distance in self.scenario.edges:
            key = path_key(src, dst, paper)
            pts = oriented_route(layout, src, dst)
            occupants = active_by_edge.get(key, [])
            if key in blocked:
                pygame.draw.lines(surface, ORANGE, False, pts, 12)
            if occupants:
                movement = occupants[0].movement
                color = BLUE if movement == "loaded" else PURPLE
                if paper and len(occupants) > 1:
                    color = RED  # EJOR reference does not enforce road capacity.
                pygame.draw.lines(surface, color, False, pts, 8)
            if paper:
                # Direction belongs to the actual directed graph.
                a, b = pts[-2], pts[-1]
                length = max(1.0, math.dist(a, b))
                ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
                tip = (b[0] - ux * 14, b[1] - uy * 14)
                pygame.draw.polygon(
                    surface,
                    (55, 88, 107),
                    [
                        (round(tip[0]), round(tip[1])),
                        (
                            round(tip[0] - ux * 8 - uy * 4),
                            round(tip[1] - uy * 8 + ux * 4),
                        ),
                        (
                            round(tip[0] - ux * 8 + uy * 4),
                            round(tip[1] - uy * 8 - ux * 4),
                        ),
                    ],
                )
            if not dense or occupants:
                mx, my = polyline_midpoint(pts)
                label = pygame.Rect(round(mx) - 14, round(my) - 9, 28, 18)
                pygame.draw.rect(surface, (42, 66, 87), label, border_radius=7)
                self.text(
                    surface,
                    fmt(distance),
                    label.centerx,
                    label.y + 1,
                    TEXT,
                    14,
                    "center",
                )

        processing = {op.machine: op for op in self.scenario.running(self.t)}

        buffer_waiting = defaultdict(list)

        for waiting_op in self.scenario.waiting_at_machine(self.t):
            buffer_waiting[waiting_op.machine].append(waiting_op)

        for name, port in layout["nodes"].items():
            pos = layout["stations"][name]
            is_lu = name == "LU"
            busy = name in processing
            station_width = 78 if dense else 102
            station_height = 38 if dense else 45
            if is_lu:
                station_width, station_height = (86, 42) if dense else (104, 49)
            box = pygame.Rect(0, 0, station_width, station_height)
            box.center = pos
            # Connector is a presentation-only loading bay, not a new road edge.
            if pos != port:
                pygame.draw.line(surface, (122, 152, 164), pos, port, 4)
            pygame.draw.circle(surface, (67, 108, 134), port, 6)
            if is_lu:
                bg, outline = (201, 233, 220), (62, 138, 118)
            elif busy:
                bg, outline = (219, 238, 233), (58, 157, 119)
            else:
                bg, outline = (236, 243, 246), (123, 153, 172)
            pygame.draw.rect(surface, bg, box, border_radius=8)
            pygame.draw.rect(surface, outline, box, 2, border_radius=8)
            self.text(
                surface,
                ("LU" if is_lu else name),
                pos[0],
                box.y + (2 if dense else 3),
                (23, 53, 72),
                20 if dense else 24,
                "center",
            )
            if busy:
                self.text(
                    surface,
                    cap(processing[name].name, 10),
                    pos[0],
                    box.y + (21 if dense else 26),
                    (26, 111, 81),
                    14 if dense else 15,
                    "center",
                )

            if busy:
                self.text(
                    surface,
                    cap(processing[name].name, 10),
                    pos[0],
                    box.y + (21 if dense else 26),
                    (26, 111, 81),
                    14 if dense else 15,
                    "center",
                )

                # NEW: animated processing operation
                self._draw_processing_effect(surface, box, processing[name], dense)

                current_op = processing[name]

                fraction = min(
                    1.0,
                    max(
                        0.0,
                        (self.t - current_op.start)
                        / max(1e-6, current_op.end - current_op.start),
                    ),
                )

                track = pygame.Rect(box.left + 6, box.bottom - 5, box.width - 12, 3)

                pygame.draw.rect(surface, (172, 203, 193), track, border_radius=2)

                if fraction > 0:
                    fill = track.copy()
                    fill.width = max(1, round(track.width * fraction))

                    pygame.draw.rect(surface, (38, 165, 120), fill, border_radius=2)

            elif is_lu:
                self.text(
                    surface,
                    "LOAD / UNLOAD",
                    pos[0],
                    box.y + (22 if dense else 30),
                    (38, 98, 88),
                    12 if dense else 14,
                    "center",
                )
            elif not dense:
                self.text(
                    surface, "IDLE", pos[0], box.y + 26, (88, 118, 135), 14, "center"
                )

            # Machine input buffer:
            # Job delivered but waiting for processing.
            waiting = buffer_waiting.get(name, [])

            if not is_lu and waiting:
                if dense:
                    # Compact badge for Benchmark.
                    badge = pygame.Rect(box.right - 7, box.top - 13, 31, 19)
                    label = f"Q{len(waiting)}"

                else:
                    # Show queue next to the machine.
                    badge = pygame.Rect(box.right + 7, box.top + 12, 111, 23)

                    if badge.right > inner.right - 7:
                        badge.x = box.left - badge.width - 7

                    label = (
                        f"WAIT {waiting[0].name}"
                        if len(waiting) == 1
                        else f"Q{len(waiting)} {waiting[0].name}"
                    )

                pygame.draw.rect(surface, (255, 231, 186), badge, border_radius=7)

                pygame.draw.rect(surface, (185, 117, 38), badge, 1, border_radius=7)

                self.text(
                    surface,
                    cap(label, 4 if dense else 14),
                    badge.centerx,
                    badge.y + 3,
                    (104, 61, 21),
                    14,
                    "center",
                )

        # All recorded pickup and drop-off events are derived from the first
        # and last *loaded* segment of the corresponding transportation task.
        window = max(0.85, min(12.0, self.speed * 0.75))
        moments = recent_moments(self.transport_events, self.t, window, 3)
        for moment in moments:
            if moment.node not in layout["nodes"]:
                continue
            at = layout["nodes"][moment.node]
            progress = min(1.0, max(0.0, (self.t - moment.time) / max(window, 0.01)))
            color = GREEN if moment.kind == "delivery" else (21, 163, 194)
            radius = round(12 + progress * 24)
            pygame.draw.circle(surface, color, at, radius, 3)
            pygame.draw.circle(surface, color, at, 8, 3)

            radius = round(12 + progress * 24)

            # Keep the pickup/drop-off animation
            pygame.draw.circle(surface, color, at, radius, 3)
            pygame.draw.circle(surface, color, at, 8, 3)

            # Event text is already displayed in the top status banner.
            # Do not draw labels over machine operation names.

            # Animated parcel icon
            package_y = at[1] + round(
                (5 if moment.kind == "pickup" else -7) * (1 - progress)
            )

            pygame.draw.rect(
                surface, color, (at[0] - 5, package_y - 5, 10, 10), border_radius=2
            )

            # Animated parcel icon; indicator only (no synthetic loading delay).
            package_y = at[1] + round(
                (5 if moment.kind == "pickup" else -7) * (1 - progress)
            )
            pygame.draw.rect(
                surface, color, (at[0] - 5, package_y - 5, 10, 10), border_radius=2
            )

        # Calculate physical centers first, then separate only the DRAWN glyphs
        # if labels would overlap. True simulator locations remain unchanged.
        draw_positions = []
        for agv in range(1, self.scenario.fleet + 1):
            kind, node, seg, frac = self.scenario.position_at(agv, self.t)
            if seg:
                route = oriented_route(layout, seg.src, seg.dst)
                x, y = point_on_polyline(route, frac)
            else:
                bx, by = layout["nodes"].get(node, layout["nodes"]["LU"])
                # Stable vehicle-ID parking slot: other vehicles arriving or
                # leaving never make a waiting AGV visually jump to a new slot.
                rank = agv - 1
                columns = 4 if self.scenario.fleet >= 4 else 2
                col = rank % columns
                row = rank // columns
                dx = (col - (columns - 1) / 2) * (33 if dense else 44)
                dy = (23 + 24 * row) * (-1 if by > inner.centery + 15 else 1)
                x, y = bx + dx, by + dy
            draw_positions.append([agv, kind, node, seg, (x, y), (x, y)])

        # Small graphical offsets prevent AGVs and V/J badges overlapping at
        # visual aisle intersections (not an assertion about extra road lanes).
        occupied_centers: list[tuple[float, float]] = []
        for item in sorted(draw_positions, key=lambda item: item[3] is not None):
            x, y = item[4]
            final = (x, y)
            if item[3] is not None:  # only shift MOVING glyphs, not waiting ones
                for step in range(7):
                    if all(
                        math.dist(final, other) > (31 if dense else 42)
                        for other in occupied_centers
                    ):
                        break
                    delta = 14 * (step // 2 + 1)
                    final = (
                        x + (delta if step % 2 == 0 else -delta),
                        y + (delta if step % 3 == 0 else -delta),
                    )
            item[5] = final
            occupied_centers.append(final)

        for agv, kind, node, seg, true_pos, displayed in draw_positions:
            x, y = displayed
            if math.dist(true_pos, displayed) > 4:
                pygame.draw.line(
                    surface,
                    VEHICLES[(agv - 1) % len(VEHICLES)],
                    tuple(round(v) for v in true_pos),
                    tuple(round(v) for v in displayed),
                    2,
                )
            color = VEHICLES[(agv - 1) % len(VEHICLES)]
            width, height = (29, 21) if dense else (38, 27)
            body = pygame.Rect(
                round(x - width / 2), round(y - height / 2), width, height
            )
            pygame.draw.rect(surface, (22, 43, 62), body.inflate(7, 7), border_radius=8)
            pygame.draw.rect(surface, color, body, border_radius=7)
            pygame.draw.rect(
                surface,
                (233, 244, 252),
                (body.x + 3, body.y + 4, 5, 6),
                border_radius=2,
            )
            pygame.draw.circle(surface, NAVY, (body.x + 7, body.bottom), 3)
            pygame.draw.circle(surface, NAVY, (body.right - 7, body.bottom), 3)
            self.text(surface, f"V{agv}", x, y - 9, NAVY, 16 if dense else 18, "center")
            ongoing_trip = self.scenario.current_trip(agv, self.t)
            interval = (
                self.loaded_intervals.get(
                    (agv, ongoing_trip.job, ongoing_trip.operation)
                )
                if ongoing_trip
                else None
            )
            carrying = bool(
                (seg and seg.movement == "loaded")
                or (interval and interval[0] <= self.t < interval[1])
            )
            if carrying:
                # Parcel remains onboard during loaded edge waits, without
                # adding any synthetic loading or unloading time.
                parcel_job = (
                    seg.job if (seg and seg.movement == "loaded") else ongoing_trip.job
                )
                pygame.draw.rect(
                    surface,
                    job_color(parcel_job),
                    (round(x) - 5, round(y) + 3, 10, 8),
                    border_radius=2,
                )
                if not dense:
                    badge = pygame.Rect(body.right + 1, body.y - 10, 29, 20)
                    pygame.draw.rect(
                        surface, job_color(parcel_job), badge, border_radius=7
                    )
                    pygame.draw.rect(surface, NAVY, badge, 1, border_radius=7)
                    self.text(
                        surface,
                        f"J{parcel_job}",
                        badge.centerx,
                        badge.y + 2,
                        NAVY,
                        16,
                        "center",
                    )
            if kind == "edge wait":
                wx = min(rect.right - 80, max(rect.left + 30, x))
                self.text(surface, "WAIT", wx, y - 31, (206, 118, 35), 16, "center")
            self.hitboxes.append((body.inflate(12, 12), f"agv:{agv}"))

        # Persistent, readable legend (never superimposed on moving AGVs).
        legend_y = rect.y + rect.h - 33
        legend = [
            (BLUE, "LOADED"),
            (PURPLE, "EMPTY"),
            (ORANGE, "EDGE WAIT"),
            ((21, 163, 194), "PICKUP"),
            (GREEN, "DROP-OFF"),
        ]
        if paper:
            legend.append((RED, "EJOR OVERLAP"))
        lx = rect.x + 27
        for color, label in legend:
            pygame.draw.rect(
                surface, color, (lx, legend_y + 7, 13, 13), border_radius=3
            )
            self.text(surface, label, lx + 18, legend_y + 3, DIM, 16)
            lx += {
                "LOADED": 126,
                "EMPTY": 112,
                "EDGE WAIT": 143,
                "PICKUP": 124,
                "DROP-OFF": 149,
                "EJOR OVERLAP": 155,
            }[label]

        if moments:
            latest = moments[-1]
            event_label = (
                f"t={fmt(latest.time)}  AGV{latest.agv}  "
                f'{"DELIVER" if latest.kind == "delivery" else "PICKUP"} '
                f"J{latest.job} @ {latest.node}"
            )
            self.text(
                surface,
                event_label,
                inner.right - 3,
                inner.y - 19,
                GREEN if latest.kind == "delivery" else BLUE,
                16,
                "right",
            )
        elif paper:
            self.text(
                surface,
                "Reference only: shared edges are NOT capacity constrained",
                inner.right - 2,
                inner.y - 19,
                ORANGE,
                16,
                "right",
            )

    def network(self, surface):
        rect = pygame.Rect(20, 135, 946, 368)
        self.panel(surface, rect)
        layout = self._factory_layout(rect)
        if layout is not None:
            self._draw_factory_network(surface, rect, layout)
            return
        paper = self.scenario.case == "paper"
        self.section_title(
            surface,
            "Reference directed layout" if paper else "Physical transportation network",
            38,
            148,
            (
                "EJOR 2024  /  NO ROAD CAPACITY MODEL"
                if paper
                else f"{len(self.scenario.edges)} roads / edge capacity 1"
            ),
        )
        xy = self.points(rect)
        active_segments = self.scenario.active_segments(self.t)
        active = {seg.edge: seg for seg in active_segments}
        overlaps_now = set()
        if paper:
            by_road = {}
            for seg in active_segments:
                by_road.setdefault((seg.src, seg.dst), set()).add(seg.agv)
            overlaps_now = {key for key, agvs in by_road.items() if len(agvs) > 1}
        waiting = set()
        for wait in self.scenario.active_edge_wait(self.t):
            subsequent = [
                seg
                for seg in self.scenario._by_agv[wait.agv]
                if seg.job == wait.job
                and seg.operation == wait.operation
                and seg.src == wait.node
                and abs(seg.start - wait.end) < 0.001
            ]
            if subsequent:
                waiting.add(subsequent[0].edge)
        for src, dst, d in self.scenario.edges:
            a, b = xy[src], xy[dst]
            edge = tuple(sorted((src, dst)))
            color = blend(BORDER, (155, 177, 209), 0.15)
            thickness = 4 if self.scenario.case in ("small", "paper", "custom") else 3
            if edge in waiting:
                pygame.draw.line(surface, ORANGE, a, b, thickness + 7)
            if edge in active:
                color = BLUE if active[edge].movement == "loaded" else PURPLE
                thickness += 3
            if paper and (src, dst) in overlaps_now:
                color = RED
                thickness += 4
            pygame.draw.line(surface, color, a, b, thickness)
            if paper:
                dx, dy = b[0] - a[0], b[1] - a[1]
                length = max(1, math.hypot(dx, dy))
                ux, uy = dx / length, dy / length
                tip = (int(b[0] - ux * 37), int(b[1] - uy * 30))
                pygame.draw.polygon(
                    surface,
                    color,
                    [
                        tip,
                        (
                            int(tip[0] - ux * 11 - uy * 6),
                            int(tip[1] - uy * 11 + ux * 6),
                        ),
                        (
                            int(tip[0] - ux * 11 + uy * 6),
                            int(tip[1] - uy * 11 - ux * 6),
                        ),
                    ],
                )
            if self.scenario.case in ("small", "paper", "custom"):
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                pygame.draw.circle(surface, PANEL, (int(mid[0]), int(mid[1])), 14)
                self.text(surface, fmt(d), mid[0], mid[1] - 10, DIM, 19, "center")
        processing = {o.machine: o for o in self.scenario.running(self.t)}
        for name, (x, y) in xy.items():
            is_lu = name == "LU"
            busy = name in processing
            w, h = (
                (77, 46)
                if self.scenario.case in ("small", "paper", "custom")
                else (69, 42)
            )
            if is_lu:
                w, h = (84, 52)
            nodebox = pygame.Rect(x - w // 2, y - h // 2, w, h)
            bgcolor = (
                blend(GREEN, NAVY, 0.73)
                if busy
                else (35, 67, 91) if not is_lu else (45, 64, 100)
            )
            pygame.draw.rect(surface, bgcolor, nodebox, border_radius=10)
            pygame.draw.rect(
                surface,
                GREEN if busy else BLUE if is_lu else BORDER,
                nodebox,
                2,
                border_radius=10,
            )
            self.text(surface, name, x, y - 15 if busy else y - 10, TEXT, 24, "center")
            if busy:
                op = processing[name]
                self.text(surface, op.name, x, y + 6, job_color(op.job), 16, "center")
                progress = (self.t - op.start) / max(0.01, op.end - op.start)
                pygame.draw.rect(
                    surface,
                    BORDER,
                    (x - w // 2 + 8, y + h // 2 - 7, w - 16, 3),
                    border_radius=2,
                )
                pygame.draw.rect(
                    surface,
                    GREEN,
                    (
                        x - w // 2 + 8,
                        y + h // 2 - 7,
                        (w - 16) * max(0.0, min(1.0, progress)),
                        3,
                    ),
                    border_radius=2,
                )
            elif is_lu:
                self.text(surface, "LOAD / UNLOAD", x, y + 10, DIM, 16, "center")
            else:
                self.text(surface, "IDLE", x, y + 7, DIM, 16, "center")
        occupied_labels = []
        for agv in range(1, self.scenario.fleet + 1):
            kind, node, seg, alpha = self.scenario.position_at(agv, self.t)
            if seg:
                a, b = xy[seg.src], xy[seg.dst]
                x = int(a[0] + (b[0] - a[0]) * alpha)
                y = int(a[1] + (b[1] - a[1]) * alpha)
                if paper:
                    # Visual offset for overlapping vehicles; NOT extra road lanes.
                    sign = -1 if agv == 1 else 1
                    length = max(1.0, math.hypot(b[0] - a[0], b[1] - a[1]))
                    x += round(sign * 10 * (b[1] - a[1]) / length)
                    y -= round(sign * 10 * (b[0] - a[0]) / length)
            else:
                x, y = xy[node]
                # offset stationary vehicles to avoid hiding them under the node
                x += -22 if agv % 2 == 1 else 22
                y += 36 + (agv - 1) // 2 * 22
            color = VEHICLES[(agv - 1) % len(VEHICLES)]
            r = pygame.Rect(x - 20, y - 14, 40, 26)
            pygame.draw.rect(surface, NAVY, r.inflate(5, 5), border_radius=8)
            pygame.draw.rect(surface, color, r, border_radius=7)
            pygame.draw.circle(surface, NAVY, (x - 12, y + 13), 4)
            pygame.draw.circle(surface, NAVY, (x + 12, y + 13), 4)
            self.text(surface, f"V{agv}", x, y - 11, NAVY, 20, "center")
            if kind == "edge wait":
                self.text(surface, "WAIT", x, y - 34, ORANGE, 18, "center")
            if seg and seg.movement == "loaded":
                occupied_labels.append((x, y + 23, f"J{seg.job}", job_color(seg.job)))
            self.hitboxes.append((r.inflate(12, 12), f"agv:{agv}"))
        for x, y, lab, color in occupied_labels:
            self.text(surface, lab, x, y, color, 20, "center")
        self.text(
            surface,
            (
                "EJOR reference: blue loaded, purple empty, red shared-edge overlap"
                if paper
                else "Blue = loaded edge    Purple = empty edge    Orange = edge waiting"
            ),
            40,
            468,
            ORANGE if paper else DIM,
            18,
        )

    def _timeline_range(self):
        end = max(self.scenario.makespan, 1.0)

        # Use a common, even-numbered time axis for EJOR examples.
        if self.scenario.case in ("paper", "small") and not self.zoom:
            return 0.0, float(math.ceil(end / 2) * 2)

        if not self.zoom:
            return 0.0, end

        width = 20.0 if self.scenario.case in ("small", "paper", "custom") else 170.0
        start = max(0.0, min(self.t - width * 0.47, end - width))
        return start, min(end, start + width)

    def _bar(self, surface, rect, s, e, start_t, end_t, color, label="", tiny=False):
        if e < start_t or s > end_t or e <= s:
            return
        x0 = rect.x + (max(s, start_t) - start_t) / max(0.001, end_t - start_t) * rect.w
        x1 = rect.x + (min(e, end_t) - start_t) / max(0.001, end_t - start_t) * rect.w
        if x1 < x0 + 0.7:
            x1 = x0 + 0.7
        bar = pygame.Rect(round(x0), rect.y, max(1, round(x1 - x0)), rect.h)
        pygame.draw.rect(surface, blend(color, PANEL, 0.74), bar, border_radius=2)
        done_end = min(self.t, e, end_t)
        if done_end > max(start_t, s):
            width = (done_end - max(start_t, s)) / max(0.001, end_t - start_t) * rect.w
            done = pygame.Rect(round(x0), rect.y, max(1, round(width)), rect.h)
            pygame.draw.rect(surface, color, done, border_radius=2)
        if label and bar.w >= (44 if not tiny else 65):
            self.text(surface, label, bar.centerx, bar.centery - 8, TEXT, 16, "center")

    def gantt(self, surface):
        frame = pygame.Rect(20, 515, 946, 321)
        self.panel(surface, frame)
        self.section_title(
            surface,
            "Production and AGV Gantt",
            38,
            528,
            "FOCUS around playhead" if self.zoom else "Full makespan view",
        )
        start_t, end_t = self._timeline_range()
        graph_x, graph_y = 86, 583
        graph_w, graph_h = 856, 220
        # Paper-style Gantt: V1..Vn at the top, machine rows below.
        lanes = gantt_lanes(self.scenario)
        page_size = 14
        page_count = max(1, (len(lanes) + page_size - 1) // page_size)
        self.gantt_page = min(self.gantt_page, page_count - 1)
        visible = lanes[self.gantt_page * page_size : (self.gantt_page + 1) * page_size]
        lane_h = graph_h / max(1, len(visible))
        if page_count > 1:
            self.text(
                surface,
                f"GANTT PAGE {self.gantt_page+1}/{page_count}  (PgUp/PgDn)",
                924,
                527,
                DIM,
                18,
                "right",
            )
        for i, lab in enumerate(visible):
            y = graph_y + (i + 0.5) * lane_h
            self.text(
                surface,
                lab,
                75,
                y - 8,
                BLUE if lab.startswith("M") else ORANGE,
                18,
                "right",
            )
            pygame.draw.line(
                surface,
                (43, 64, 91),
                (graph_x, int(y + lane_h * 0.44)),
                (graph_x + graph_w, int(y + lane_h * 0.44)),
                1,
            )
        # Generate time ticks for the Gantt chart.
        if self.scenario.case in ("paper", "small"):
            # Both worked examples: integer ticks, including focused views.
            first = math.ceil(start_t / 2) * 2
            last = math.floor(end_t / 2) * 2
            ticks = range(first, last + 1, 2)
        else:
            # Preserve the original ticks for other simulation cases.
            ticks = [start_t + (end_t - start_t) * k / 5 for k in range(6)]

        for t in ticks:
            # Convert simulation time into screen coordinates.
            x = graph_x + graph_w * (t - start_t) / max(0.001, end_t - start_t)

            # Draw the vertical grid line.
            pygame.draw.line(
                surface,
                (53, 76, 102),
                (round(x), graph_y),
                (round(x), graph_y + graph_h),
                1,
            )

            # Show integer labels for the EJOR example.
            label = str(int(t)) if self.scenario.case in ("paper", "small") else fmt(t)

            self.text(surface, label, x, 807, DIM, 18, "center")

        release_times = (
            {t for t in self.scenario.releases.values() if t > 0}
            if self.scenario.case == "custom"
            else {self.scenario.event_time}
        )
        for release in sorted(t for t in release_times if start_t <= t <= end_t):
            x = graph_x + graph_w * (release - start_t) / max(0.01, end_t - start_t)
            pygame.draw.line(surface, RED, (x, graph_y - 6), (x, graph_y + graph_h), 2)
            if len(release_times) <= 3:
                self.text(surface, f"Arrival {fmt(release)}", x + 4, 560, RED, 18)
        for op in self.scenario.operations:
            try:
                idx = visible.index(op.machine)
            except ValueError:
                continue
            y = int(graph_y + idx * lane_h + max(1, lane_h * 0.14))
            self._bar(
                surface,
                pygame.Rect(graph_x, y, graph_w, max(3, int(lane_h * 0.64))),
                op.start,
                op.end,
                start_t,
                end_t,
                job_color(op.job),
                label=(
                    op.name
                    if self.scenario.case in ("small", "paper", "custom")
                    else ""
                ),
                tiny=True,
            )
        for seg in self.scenario.segments:
            lane = f"V{seg.agv}"
            if lane not in visible:
                continue
            idx = visible.index(lane)
            y = int(graph_y + idx * lane_h + max(1, lane_h * 0.14))
            color = job_color(seg.job) if seg.movement == "loaded" else PURPLE
            self._bar(
                surface,
                pygame.Rect(graph_x, y, graph_w, max(3, int(lane_h * 0.64))),
                seg.start,
                seg.end,
                start_t,
                end_t,
                color,
            )
        if start_t <= self.t <= end_t:
            x = graph_x + graph_w * (self.t - start_t) / max(0.01, end_t - start_t)
            pygame.draw.line(
                surface, GREEN, (x, graph_y - 8), (x, graph_y + graph_h + 1), 2
            )
        self.text(
            surface,
            (
                "EJOR illustrative Gantt – not a capacity-one traffic schedule"
                if self.scenario.case == "paper"
                else "Bars fill as simulated time advances. Jobs use consistent colors."
            ),
            40,
            813,
            ORANGE if self.scenario.case == "paper" else DIM,
            18,
        )

    def stats(self, surface):
        rect = pygame.Rect(979, 135, 441, 701)
        self.panel(surface, rect)
        self.section_title(surface, "Live simulation state", 997, 148)
        self.text(
            surface,
            (
                f"Makespan {fmt(self.scenario.makespan)}    Due dates: not provided"
                if self.scenario.case == "paper"
                else f"Makespan {fmt(self.scenario.makespan)}    Total tardiness {fmt(self.scenario.tardiness)}"
            ),
            998,
            169,
            DIM,
            18,
        )
        row_y = 196
        metrics = [
            (
                "JOBS RELEASED",
                f"{self.scenario.jobs_released(self.t)}/{self.scenario.job_count}",
            ),
            (
                "JOBS FINISHED",
                f"{self.scenario.done_jobs(self.t)}/{self.scenario.job_count}",
            ),
            (
                "OPERATIONS DONE",
                f"{self.scenario.done_operations(self.t)}/{len(self.scenario.operations)}",
            ),
            (
                "PROCESSING / BUFFER Q",
                f"{len(self.scenario.running(self.t))} / "
                f"{len(self.scenario.waiting_at_machine(self.t))}",
            ),
        ]
        for i, (label, value) in enumerate(metrics):
            x = 997 + (i % 2) * 204
            y = row_y + (i // 2) * 75
            r = pygame.Rect(x, y, 193, 65)
            pygame.draw.rect(surface, PANEL2, r, border_radius=9)
            self.text(surface, label, x + 12, y + 9, DIM, 16)
            self.text(surface, value, x + 12, y + 26, TEXT, 30)
        row_y += 159
        pygame.draw.line(surface, BORDER, (999, row_y), (1402, row_y), 1)
        self.text(
            surface, "TRANSPORT DELAYS (elapsed / total)", 998, row_y + 10, TEXT, 20
        )
        q_elapsed = self.scenario.wait_elapsed(self.t, "queue")
        e_elapsed = self.scenario.wait_elapsed(self.t, "edge")
        if self.scenario.case == "paper":
            self.text(surface, "Queue wait:  NOT MODELED", 998, row_y + 39, ORANGE, 24)
            self.text(surface, "Edge wait:    NOT MODELED", 998, row_y + 69, PURPLE, 24)
            self.text(
                surface,
                "The reference example ignores road capacity.",
                998,
                row_y + 100,
                DIM,
                18,
            )
            self.text(
                surface,
                "Red roads show simultaneous occupation.",
                998,
                row_y + 128,
                RED,
                18,
            )
            self.text(
                surface,
                "Figure 6 and Table 3 differ on J1-O1/M2.",
                998,
                row_y + 151,
                DIM,
                18,
            )
        else:
            self.text(
                surface,
                f"Queue wait:  {fmt(q_elapsed)} / {fmt(self.scenario.queue_wait)}",
                998,
                row_y + 39,
                ORANGE,
                24,
            )
            self.text(
                surface,
                f"Edge wait:    {fmt(e_elapsed)} / {fmt(self.scenario.edge_wait)}",
                998,
                row_y + 69,
                PURPLE,
                24,
            )
            self.text(
                surface,
                f"Delayed edge entries: {self.scenario.delayed_entries}",
                998,
                row_y + 100,
                DIM,
                19,
            )
            self.text(
                surface, "Queue: request waiting for an AGV", 998, row_y + 128, DIM, 18
            )
            self.text(
                surface,
                "Edge: AGV waiting before a reserved road",
                998,
                row_y + 151,
                DIM,
                18,
            )
        agv_y = row_y + 169
        pygame.draw.line(surface, BORDER, (999, agv_y), (1402, agv_y), 1)
        self.text(
            surface,
            "VEHICLE STATUS  ·  click an AGV to inspect",
            997,
            agv_y + 11,
            TEXT,
            20,
        )
        for agv in range(1, self.scenario.fleet + 1):
            kind, node, seg, alpha = self.scenario.position_at(agv, self.t)
            trip = self.scenario.current_trip(agv, self.t)
            waiting = any(w.agv == agv for w in self.scenario.active_edge_wait(self.t))
            status = (
                "EDGE WAIT at " + node
                if waiting
                else (
                    "LOADED " + seg.src + " > " + seg.dst
                    if seg and seg.movement == "loaded"
                    else (
                        "EMPTY " + seg.src + " > " + seg.dst
                        if seg
                        else "IDLE at " + node
                    )
                )
            )
            color = VEHICLES[(agv - 1) % len(VEHICLES)]
            y = agv_y + 43 + (agv - 1) * 43
            bg = blend(PANEL2, BLUE, 0.16) if self.selected_agv == agv else PANEL2
            pygame.draw.rect(surface, bg, (997, y, 406, 39), border_radius=7)
            self.text(surface, f"AGV{agv}", 1008, y + 9, color, 19)
            self.text(
                surface, cap(status, 31), 1081, y + 9, ORANGE if waiting else TEXT, 19
            )
            self.hitboxes.append((pygame.Rect(997, y, 406, 39), f"agv:{agv}"))
        end_y = agv_y + 48 + self.scenario.fleet * 43
        if self.selected_agv is not None:
            trip = self.scenario.current_trip(self.selected_agv, self.t)
            self.text(
                surface,
                f"INSPECT AGV{self.selected_agv}: "
                + (
                    f"J{trip.job}-O{trip.operation} to {trip.delivery}"
                    if trip
                    else "no active transportation task"
                ),
                1001,
                end_y,
                BLUE,
                19,
            )
            end_y += 32
        if self.scenario.case in ("small", "paper", "custom") and end_y < 748:
            queues = self.scenario.active_queue_wait(self.t)
            edge_waits = self.scenario.active_edge_wait(self.t)
            if queues:
                self.text(
                    surface, "REQUESTS WAITING FOR AGV", 999, end_y + 4, ORANGE, 19
                )
                for i, wait in enumerate(queues[:2]):
                    self.text(
                        surface,
                        f"J{wait.job}-O{wait.operation}: queue until t={fmt(wait.end)}",
                        1002,
                        end_y + 27 + 22 * i,
                        DIM,
                        18,
                    )
                end_y += 30 + 22 * min(2, len(queues))
            if end_y < 753:
                self.text(
                    surface, "CURRENT MACHINE ACTIVITIES", 999, end_y + 4, TEXT, 19
                )
                for i, op in enumerate(self.scenario.running(self.t)[:2]):
                    self.text(
                        surface,
                        f"{op.name} on {op.machine}, finish t={fmt(op.end)}",
                        1002,
                        end_y + 26 + 23 * i,
                        job_color(op.job),
                        18,
                    )
        if self.scenario.case == "paper":
            self.text(
                surface,
                "STATIC REFERENCE EXAMPLE - no dynamic arrival",
                999,
                809,
                ORANGE,
                19,
            )
        else:
            upcoming = sorted(
                (release, jid)
                for jid, release in self.scenario.releases.items()
                if release > self.t + 1e-6
            )
            if upcoming:
                next_t, next_j = upcoming[0]
                self.text(
                    surface,
                    f"NEXT RELEASE: J{next_j} at t={fmt(next_t)}",
                    999,
                    809,
                    ORANGE,
                    19,
                )
            elif any(release > 0 for release in self.scenario.releases.values()):
                self.text(surface, "ALL JOBS RELEASED", 999, 809, GREEN, 19)
            else:
                self.text(surface, "ALL JOBS AVAILABLE AT t=0", 999, 809, DIM, 19)
        # Avoid displaying numerical benchmark tardiness as hypothetical due dates.

    def footer(self, surface):
        pygame.draw.line(surface, BORDER, (20, 849), (1420, 849), 1)
        bar = pygame.Rect(28, 857, 1380, 13)
        pygame.draw.rect(surface, PANEL2, bar, border_radius=6)
        ratio = min(1.0, self.t / max(0.001, self.scenario.makespan))
        pygame.draw.rect(
            surface,
            BLUE,
            (bar.x, bar.y, max(0, int(bar.w * ratio)), bar.h),
            border_radius=6,
        )
        x = int(bar.x + bar.w * ratio)
        pygame.draw.circle(surface, GREEN, (x, bar.centery), 9)
        releases = (
            {t for t in self.scenario.releases.values() if t > 0}
            if self.scenario.case == "custom"
            else {self.scenario.event_time}
        )
        for event_t in sorted(t for t in releases if t <= self.scenario.makespan):
            ex = int(bar.x + bar.w * event_t / self.scenario.makespan)
            pygame.draw.polygon(
                surface,
                RED,
                [(ex, bar.y - 7), (ex - 5, bar.y - 15), (ex + 5, bar.y - 15)],
            )
        self.hitboxes.append((bar.inflate(0, 20), "scrub"))
        self.text(
            surface,
            "SPACE play/pause    ←/→ step    [ / ] speed    B cases    1/2/3 policy/view    PgUp/PgDn Gantt    R replan    F focus    S save    H help",
            28,
            878,
            DIM,
            18,
        )
        if self.message and time.monotonic() < self.message_until:
            pygame.draw.rect(
                surface, (40, 66, 88), (385, 14, 660, 40), border_radius=10
            )
            self.text(
                surface,
                cap(self.message, 87),
                715,
                22,
                RED if self.message.startswith("ERROR") else GREEN,
                20,
                "center",
            )

    def help_overlay(self, surface):
        overlay = pygame.Surface((BASE_W, BASE_H), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 178))
        surface.blit(overlay, (0, 0))
        r = pygame.Rect(298, 153, 850, 570)
        pygame.draw.rect(surface, PANEL2, r, border_radius=20)
        pygame.draw.rect(surface, BLUE, r, 2, border_radius=20)
        self.text(surface, "FJSP-AGV PYGAME VIEWER", 339, 183, TEXT, 34)
        lines = [
            "SPACE / toolbar    Play or pause the recorded execution",
            "Mouse on progress bar    Scrub to any simulation time",
            "LEFT / RIGHT    Step backward / forward (relative to case size)",
            "B    Cycle Small Instance / Mk08 Benchmark / EJOR example",
            "1 / 2 / 3    Policies; EJOR example: 1=Fig.6, 2=Table 3",
            "A    Toggle 2 / 4 AGVs (Benchmark only)",
            "R    Toggle baseline / event-triggered rescheduling",
            "[ / ]    Decrease / increase playback speed",
            "F    Zoom the Gantt around the time cursor",
            "E    Reload CSVs exported by the project",
            "S    Save screenshot into results/pygame/screenshots/",
            "H / ESC    Close this help panel",
        ]
        for i, line in enumerate(lines):
            self.text(surface, line, 342, 241 + i * 34, DIM, 22)
        self.text(
            surface,
            "Small/Mk08 replay simulator edge reservations; the EJOR reference",
            342,
            661,
            ORANGE,
            20,
        )
        self.text(
            surface,
            "does not include physical road-capacity constraints.",
            342,
            686,
            ORANGE,
            20,
        )

    def draw(self):
        surface = self.canvas
        surface.fill(NAVY)
        self.hitboxes = []
        self.controls(surface)
        self.network(surface)
        self.gantt(surface)
        self.stats(surface)
        self.footer(surface)
        if self.help:
            self.help_overlay(surface)
        window_size = self.window.get_size()
        if window_size != (BASE_W, BASE_H):
            self.window.blit(pygame.transform.smoothscale(surface, window_size), (0, 0))
        else:
            self.window.blit(surface, (0, 0))
        pygame.display.flip()

    def pointer(self, pos):
        w, h = self.window.get_size()
        return int(pos[0] * BASE_W / max(1, w)), int(pos[1] * BASE_H / max(1, h))

    def action(self, action):
        s = self.scenario
        if action == "play":
            self.playing = not self.playing
        elif action == "reset":
            self.t = 0.0
            self.playing = False
        elif action == "help":
            self.help = not self.help
        elif action == "zoom":
            self.zoom = not self.zoom
        elif action == "slower":
            self.speed = max(0.125, self.speed / 2)
        elif action == "faster":
            self.speed = min(512.0, self.speed * 2)
        elif action == "case":
            cases = [
                c
                for c in ("small", "benchmark", "paper", "custom")
                if any(item[0] == c for item in self.entries)
            ]
            case = cases[(cases.index(s.case) + 1) % len(cases)]
            fleet = next(item[2] for item in self.entries if item[0] == case)
            self.set_scenario(
                case, "figure6" if case == "paper" else "reactive", fleet, "baseline"
            )
        elif action == "fleet":
            if s.case == "benchmark":
                self.set_scenario(
                    s.case, s.policy, 4 if s.fleet == 2 else 2, "baseline"
                )
            else:
                self.notify(
                    "Change fleet count in the instance editor and rerun simulation"
                )
        elif action == "mode":
            if s.case in ("paper", "custom"):
                self.notify(
                    "No selective rescheduling for this case. Choose a baseline policy."
                )
                return
            mode = "rescheduled" if s.mode == "baseline" else "baseline"
            self.set_scenario(s.case, s.policy, s.fleet, mode)
        elif action == "policy":
            policies = (
                ("figure6", "table3")
                if s.case == "paper"
                else ("fixed", "reactive", "traffic_aware")
            )
            idx = (policies.index(s.policy) + 1) % len(policies)
            self.set_scenario(s.case, policies[idx], s.fleet, "baseline")
        elif action.startswith("policy:"):
            requested = action.split(":")[1]
            if s.case == "paper" and requested not in ("figure6", "table3"):
                self.notify("Paper view has two choices: Figure 6 or Table 3")
                return
            self.set_scenario(s.case, requested, s.fleet, "baseline")
        elif action.startswith("agv:"):
            self.selected_agv = int(action.split(":")[1])

    def screenshot(self):
        dest = self.root / "results" / "pygame" / "screenshots"
        dest.mkdir(parents=True, exist_ok=True)
        filename = (
            dest
            / f"{self.scenario.case}_{self.scenario.policy}_{self.scenario.fleet}agv_{self.scenario.mode}_t{self.t:.2f}.png"
        )
        pygame.image.save(self.canvas, str(filename))
        self.notify("Saved screenshot: " + str(filename.relative_to(self.root)))

    def handle_key(self, key):
        if key in (pygame.K_ESCAPE, pygame.K_h):
            self.help = not self.help
            return
        if self.help:
            return
        if key == pygame.K_SPACE:
            self.action("play")
        elif key == pygame.K_LEFT:
            self.t = max(
                0.0,
                self.t
                - (1 if self.scenario.case in ("small", "paper", "custom") else 5),
            )
        elif key == pygame.K_RIGHT:
            self.t = min(
                self.scenario.makespan,
                self.t
                + (1 if self.scenario.case in ("small", "paper", "custom") else 5),
            )
        elif key == pygame.K_PAGEUP:
            self.gantt_page = max(0, self.gantt_page - 1)
        elif key == pygame.K_PAGEDOWN:
            self.gantt_page += 1
        elif key == pygame.K_HOME:
            self.t = 0.0
        elif key == pygame.K_END:
            self.t = self.scenario.makespan
            self.playing = False
        elif key in (pygame.K_LEFTBRACKET, pygame.K_MINUS):
            self.action("slower")
        elif key in (pygame.K_RIGHTBRACKET, pygame.K_EQUALS):
            self.action("faster")
        elif key == pygame.K_b:
            self.action("case")
        elif key == pygame.K_a:
            self.action("fleet")
        elif key == pygame.K_r:
            self.action("mode")
        elif key == pygame.K_f:
            self.action("zoom")
        elif key == pygame.K_s:
            self.screenshot()
        elif key == pygame.K_e:
            self.entries = available(self.root)
            self.set_scenario(
                self.scenario.case,
                self.scenario.policy,
                self.scenario.fleet,
                self.scenario.mode,
            )
        elif key in (pygame.K_1, pygame.K_2, pygame.K_3):
            idx = key - pygame.K_1
            options = (
                ("figure6", "table3")
                if self.scenario.case == "paper"
                else ("fixed", "reactive", "traffic_aware")
            )
            if idx < len(options):
                self.action("policy:" + options[idx])

    def scrub(self, x):
        fraction = min(1.0, max(0.0, (x - 28) / 1380))
        self.t = fraction * self.scenario.makespan
        self.playing = False

    def loop(self, max_frames=None):
        running = True
        frames = 0
        while running:
            dt = min(0.1, self.clock.tick(60) / 1000.0)
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    self.handle_key(event.key)
                elif (
                    event.type == pygame.MOUSEBUTTONDOWN
                    and event.button == 1
                    and not self.help
                ):
                    x, y = self.pointer(event.pos)
                    for rect, action in reversed(self.hitboxes):
                        if rect.collidepoint(x, y):
                            if action == "scrub":
                                self.drag = True
                                self.scrub(x)
                            else:
                                self.action(action)
                            break
                elif event.type == pygame.MOUSEMOTION and self.drag:
                    x, y = self.pointer(event.pos)
                    self.scrub(x)
                elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                    self.drag = False
            if self.playing:
                self.t += dt * self.speed
                if self.t >= self.scenario.makespan:
                    self.t = self.scenario.makespan
                    self.playing = False
            self.draw()
            frames += 1
            if max_frames is not None and frames >= max_frames:
                running = False
        pygame.quit()
