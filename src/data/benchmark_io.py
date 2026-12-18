"""Strict parser for the standard zero-indexed FJSP benchmark text format.

Brandimarte processing options and durations are left unchanged.
"""
from __future__ import annotations


def parse_fjsp_txt(raw: str) -> dict:
    rows = [line.strip() for line in raw.splitlines() if line.strip()]
    if not rows:
        raise ValueError("Empty FJSP source")
    header = rows[0].split()
    if len(header) < 2:
        raise ValueError("Missing FJSP job/machine counts")
    jobs_count, machines = int(header[0]), int(header[1])
    if jobs_count < 1 or machines < 1 or len(rows) != jobs_count + 1:
        raise ValueError("Invalid job or machine count")
    jobs = []
    for job_id, row in enumerate(rows[1:], 1):
        values = list(map(int, row.split()))
        if not values or values[0] < 1:
            raise ValueError(f"J{job_id}: no operations")
        expected_ops, k, ops = values[0], 1, []
        for op_id in range(1, expected_ops + 1):
            if k >= len(values):
                raise ValueError(f"J{job_id}-O{op_id}: missing options count")
            count = values[k]; k += 1
            if not 1 <= count <= machines:
                raise ValueError(f"J{job_id}-O{op_id}: invalid options count")
            options, seen = [], set()
            for _ in range(count):
                if k + 1 >= len(values):
                    raise ValueError(f"J{job_id}-O{op_id}: truncated option")
                machine, processing = values[k:k+2]; k += 2
                if not 0 <= machine < machines or processing <= 0 or machine in seen:
                    raise ValueError(f"J{job_id}-O{op_id}: invalid/duplicate option")
                seen.add(machine)
                options.append({"machine": machine, "processing": processing})
            ops.append(options)
        if k != len(values):
            raise ValueError(f"J{job_id}: trailing data")
        jobs.append(ops)
    return {"machines": machines, "jobs": jobs}
