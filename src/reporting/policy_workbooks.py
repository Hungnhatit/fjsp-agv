"""Compact professor-facing XLSX exports, one workbook per dispatch policy.

Only nonredundant fields needed to explain the production schedule, AGV
transports, traffic, dynamic event, metrics and validation are visible. The
full normalized CSV audit trail is retained in results/.source_data/.

Commands:
    python main.py --case small
    python main.py --case benchmark
    python tools/export_policy_workbooks.py --case all
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

POLICIES = ("fixed", "reactive", "traffic_aware")
SUMMARY_COLUMNS = (
    ("agvs", "AGVs"),
    ("makespan", "Makespan"),
    ("total_tardiness", "Total tardiness"),
    ("tardy_jobs", "Tardy jobs"),
    ("request_queue_wait", "Request wait"),
    ("edge_wait", "Edge wait"),
    ("delayed_edge_entries", "Delayed edges"),
    ("arrival_events", "Arrivals"),
    ("schedule_changes", "Revisions"),
    ("status", "Validation"),
)

# Each operation is committed at a point in simulation time. This phase is
# calculated for display, never used to change the simulation schedule.
JOB_COLUMNS = (
    ("job", "Job"), ("release_time", "Release"),
    ("due_date", "Due"), ("completion_time", "Completion"),
    ("tardiness", "Tardiness"),
)
OPERATION_COLUMNS = (
    ("job", "Job"), ("operation", "Op"),
    ("machine", "Machine"), ("agv", "AGV"),
    ("commit_time", "Committed at"),
    ("processing_start", "Process start"),
    ("processing_end", "Process end"),
    ("delivery_time", "Delivered at"),
    ("decision_phase", "Decision phase"),
)
TRIP_COLUMNS = (
    ("job", "Job"), ("operation", "Op"), ("agv", "AGV"),
    ("pickup", "Pickup"), ("delivery", "Destination"),
    ("request_ready", "Ready at"),
    ("dispatch_start", "AGV start"),
    ("empty_route", "Empty route"),
    ("loaded_route", "Loaded route"),
    ("delivery_time", "Delivered at"),
    ("queue_wait", "Request wait"),
    ("edge_wait", "Edge wait"),
)
EDGE_COLUMNS = (
    ("agv", "AGV"), ("job", "Job"),
    ("operation", "Op"), ("movement", "Travel"),
    ("from", "From"), ("to", "To"),
    ("undirected_edge", "Shared edge"),
    ("enter", "Enter"), ("leave", "Leave"),
    ("edge_wait_before", "Wait before"),
)
EVENT_COLUMNS = (
    ("time", "Time"), ("event", "Event"),
    ("job", "New job"), ("committed_operations", "Committed ops"),
    ("physically_processing_jobs", "Processing jobs"),
    ("committed_not_yet_processing_jobs", "Committed not started"),
    ("candidate_operations", "Candidates"),
    ("freeze_rule", "Frozen decisions"),
    ("mutable_scope", "Allowed changes"),
)
EVENT_TYPES = {"dynamic_arrival", "dispatch_replan"}
STATE_COLUMNS = (
    ("category", "Category"), ("item", "Item"),
    ("state", "State"), ("node", "Node / edge"),
    ("start", "Start"), ("end", "End"),
    ("details", "Details"),
)
VALIDATION_COLUMNS = (
    ("check", "Check"), ("item", "Item"),
    ("recomputed", "Independent"), ("simulator", "Simulator"),
    ("status", "Status"), ("description", "Scope / method"),
)

NUMERIC = re.compile(r"^-?(?:\d+)(?:\.\d+)?(?:[Ee][+-]?\d+)?$")
FONT_NAME = "Aptos"
TITLE_FONT_SIZE = 18
HEADER_FONT_SIZE = 14
BODY_FONT_SIZE = 13
NOTE_FONT_SIZE = 12
HEADER_ROW_HEIGHT = 38
BODY_ROW_HEIGHT = 27
NAVY = "17365B"
TEAL = "187B82"
PALE = "F0F6FB"
SUBTLE = "55718D"


def read_rows(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def cast_value(value):
    """Convert numeric CSV values while keeping identifiers as text."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    if NUMERIC.fullmatch(cleaned) and not (
        cleaned.startswith("0") and len(cleaned) > 1 and cleaned[1].isdigit()
    ):
        try:
            number = float(cleaned)
            if number.is_integer() and abs(number) < 1e12:
                return int(number)
            return number
        except (ValueError, OverflowError):
            pass
    if cleaned.startswith(("=", "+", "@")):
        return "'" + cleaned
    return cleaned


def _style_header(ws, row=1, color=NAVY):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    ws.row_dimensions[row].height = HEADER_ROW_HEIGHT
    edge = Side(style="thin", color="CBD5E1")
    for cell in ws[row]:
        cell.font = Font(name=FONT_NAME, size=HEADER_FONT_SIZE, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=color)
        cell.border = Border(right=edge, bottom=edge)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _style_body(ws, first_row=2):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    body_font = Font(name=FONT_NAME, size=BODY_FONT_SIZE, color="263446")
    even_fill = PatternFill("solid", fgColor=PALE)
    thin = Side(style="hair", color="CDD8E3")
    border = Border(right=thin, bottom=thin)
    for row in ws.iter_rows(min_row=first_row):
        ws.row_dimensions[row[0].row].height = BODY_ROW_HEIGHT
        for cell in row:
            cell.font = body_font
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = border
            if row[0].row % 2 == 0:
                cell.fill = even_fill
            if isinstance(cell.value, float):
                cell.number_format = "0.00"


def _column_widths(ws, columns):
    from openpyxl.utils import get_column_letter
    for index, (_, header) in enumerate(columns, 1):
        label = header.lower()
        if any(x in label for x in (
            "route", "scope", "frozen", "changes", "processing jobs",
            "committed not started", "method", "details", "value", "setting",
        )):
            width = 37
        elif any(x in label for x in ("time", "start", "end", "arrival", "delivered")):
            width = 22
        else:
            width = max(14, min(28, len(header) + 6))
        ws.column_dimensions[get_column_letter(index)].width = width


def add_records(wb, name: str, records, columns) -> bool:
    """Format selected raw values into a bounded, readable worksheet."""
    columns = list(columns)
    ws = wb.create_sheet(title=name)
    ws.sheet_view.showGridLines = True
    ws.append([title for _, title in columns])
    for record in records:
        ws.append([cast_value(record.get(field)) for field, _ in columns])
    _style_header(ws)
    if len(records):
        _style_body(ws)
    _column_widths(ws, columns)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    return True


def add_csv_sheet(wb, name, source: Path, columns, *, predicate=None, derive=None):
    source = Path(source)
    if not source.exists():
        return False
    rows = read_rows(source)
    if predicate is not None:
        rows = [row for row in rows if predicate(row)]
    if derive is not None:
        rows = [derive(dict(row)) for row in rows]
    return add_records(wb, name, rows, columns)


def add_summary(wb, *, case: str, policy: str, rows: list[dict]):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    ws = wb.create_sheet("Summary", 0)
    ws.sheet_view.showGridLines = True
    ws.merge_cells("A1:J1")
    cell = ws["A1"]
    cell.value = f"{policy.replace('_', '-').title()}  |  {case.upper()}"
    cell.font = Font(name=FONT_NAME, size=TITLE_FONT_SIZE, color="FFFFFF", bold=True)
    cell.fill = PatternFill("solid", fgColor=NAVY)
    cell.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 44
    ws.merge_cells("A2:J2")
    ws["A2"] = "Concise results for the professor revision  |  detailed audit traces: results/.source_data/"
    ws["A2"].font = Font(name=FONT_NAME, size=NOTE_FONT_SIZE, color=SUBTLE)
    ws.row_dimensions[2].height = 27

    for col, (_, title) in enumerate(SUMMARY_COLUMNS, 1):
        ws.cell(row=4, column=col, value=title)
    _style_header(ws, row=4, color=TEAL)
    for i, row in enumerate(rows, 5):
        for j, (key, _) in enumerate(SUMMARY_COLUMNS, 1):
            ws.cell(i, j, cast_value(row.get(key)))
    if rows:
        _style_body(ws, first_row=5)
    for col, width in enumerate([15, 18, 24, 18, 21, 17, 20, 16, 16, 18], 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = "B5"
    ws.auto_filter.ref = f"A4:J{4 + len(rows)}"

    notes = (
        "Delayed edges = entries postponed by reservations, not collisions.",
        "Request wait = waiting for an AGV; edge wait = vehicle waiting before a road edge.",
        "Revisions = changes to already committed tasks (0: not full rescheduling).",
        "PASS validates implemented constraints only; intersections/deadlocks are not certified.",
    )
    ws["A9"] = "READING NOTES"
    ws["A9"].font = Font(name=FONT_NAME, size=HEADER_FONT_SIZE, color=NAVY, bold=True)
    for i, note in enumerate(notes, 10):
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=10)
        cell = ws.cell(i, 1, "• " + note)
        cell.font = Font(name=FONT_NAME, size=NOTE_FONT_SIZE, color=SUBTLE)
        ws.row_dimensions[i].height = 24
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    return ws


def _settings_rows(case: str, selected: list[dict], output: Path):
    """Only parameters needed to interpret/reproduce the shown results."""
    primary = selected[0]
    settings = {r["parameter"]: r["value"] for r in read_rows(output / "settings.csv")}
    source = "data/small_case.json" if case == "small" else "data/benchmark_scenario.json"
    rows = [
        {"setting": "Input", "value": source},
        {"setting": "Jobs (including arrival)", "value": primary["total_jobs"]},
        {"setting": "Machines", "value": primary["machines"]},
        {"setting": "Operations", "value": primary["operations"]},
        {"setting": "AGV fleets", "value": ", ".join(str(r["agvs"]) for r in selected)},
        {"setting": "Dynamic arrival time", "value": primary["arrival_time"]},
        {"setting": "Traffic assumption", "value": settings.get("environment", "")},
        {"setting": "Scheduling scope", "value": settings.get("scope", "")},
    ]
    if case == "benchmark":
        rows.extend([
            {"setting": "Production dataset", "value": settings.get("benchmark.dataset", "")},
            {"setting": "Production source", "value": settings.get("benchmark.production_source", "")},
            {"setting": "Transport network", "value": "Synthetic; see data/benchmark_scenario.json"},
            {"setting": "Dataset SHA-256", "value": settings.get("benchmark.source_sha256_for_bundled_txt", "")},
        ])
    return rows


def export_policy_workbooks(output: Path, *, case: str, policies=POLICIES,
                            fleet_sizes=None, include_evidence=True,
                            destination: Path | None = None) -> list[Path]:
    """Write one concise multi-sheet Excel report per policy, never modify source CSV."""
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise RuntimeError("Please install openpyxl: python -m pip install 'openpyxl>=3.1,<4'") from exc

    output = Path(output)
    destination = Path(destination) if destination is not None else output
    destination.mkdir(parents=True, exist_ok=True)
    runs = read_rows(output / "per_run.csv")
    if fleet_sizes is None:
        fleet_sizes = sorted({int(row["agvs"]) for row in runs})
    products = []

    for policy in policies:
        selected = [r for r in runs if r["policy"] == policy and int(r["agvs"]) in fleet_sizes]
        if not selected:
            continue
        wb = Workbook()
        wb.remove(wb.active)
        add_summary(wb, case=case, policy=policy, rows=selected)
        arrival = float(selected[0]["arrival_time"])

        for count in fleet_sizes:
            if not any(int(r["agvs"]) == count for r in selected):
                continue
            suffix = f"_{count}AGV" if case == "benchmark" else ""
            job_predicate = lambda row, p=policy, a=count: (
                row["policy"] == p and int(row["agvs"]) == a and row["row_type"] == "JOB"
            )
            add_csv_sheet(wb, "Jobs" + suffix, output / "simulation_results.csv",
                          JOB_COLUMNS, predicate=job_predicate)
            run = f"{policy}_{count}agv"
            ops = output / f"{run}_operations.csv"

            def decision_phase(row, t=arrival):
                time = float(row["commit_time"])
                row["decision_phase"] = "Before arrival" if time < t else "At/after arrival"
                return row

            add_csv_sheet(wb, "Operations" + suffix, ops, OPERATION_COLUMNS,
                          derive=decision_phase)
            add_csv_sheet(wb, "AGV_Trips" + suffix,
                          output / f"{run}_trips.csv", TRIP_COLUMNS)
            # The edge_wait_before column and the shared physical edge identify
            # each traffic delay, making a second Edge_Wait sheet redundant.
            add_csv_sheet(wb, "Edge_Traffic" + suffix,
                          output / f"{run}_edge_segments.csv", EDGE_COLUMNS)
            add_csv_sheet(wb, "Events" + suffix,
                          output / f"{run}_events.csv", EVENT_COLUMNS,
                          predicate=lambda row: row["event"] in EVENT_TYPES)

        if case == "small" and policy == "reactive" and include_evidence:
            evidence = output / "revision_evidence"
            add_csv_sheet(wb, "State_t4", evidence / "10_physical_state_at_t4.csv",
                          STATE_COLUMNS)
            add_csv_sheet(wb, "Validation", evidence / "11_independent_validation.csv",
                          VALIDATION_COLUMNS)

        add_records(wb, "Settings", _settings_rows(case, selected, output),
                    [("setting", "Setting"), ("value", "Value")])
        path = destination / f"{policy}.xlsx"
        partial = path.with_name(path.stem + ".partial.xlsx")
        try:
            wb.save(partial)
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
        products.append(path)
    return products
