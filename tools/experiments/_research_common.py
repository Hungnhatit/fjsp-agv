"""Load unchanged project data for research extensions."""
from __future__ import annotations

from pathlib import Path

from main import ROOT, build_small, build_benchmark
from src.data.custom_instance import build as build_custom, load as load_custom, CUSTOM_CONFIG


def case_config(case: str, arrival_time: float):
    if case == "small":
        instance, dynamic_job, network, cfg = build_small()
        return instance, dynamic_job, network, cfg, int(cfg["agvs"]), float(dynamic_job.release_time), float(cfg.get("speed", 1.0))
    if case == "benchmark":
        instance, dynamic_job, network, cfg = build_benchmark(arrival_time)
        return instance, dynamic_job, network, cfg, 2, float(arrival_time), 1.0
    if case == "custom":
        instance, dynamic_job, network, cfg = build_custom(load_custom(ROOT / CUSTOM_CONFIG))
        return instance, dynamic_job, network, cfg, int(cfg["agvs"]), (float(dynamic_job.release_time) if dynamic_job else 0.0), float(cfg.get("speed", 1.0))
    raise ValueError(f"Unsupported case: {case}")
