"""Experiment metrics.

Waiting is split into two quantities that the first prototype mixed together:

* ``transport_queue_wait`` - time a job waits because every AGV is still busy
  with earlier tasks (max(0, AGV free time - job ready time) per request).
* ``edge_wait`` - time AGVs are blocked at a node because the next physical
  edge is reserved by another AGV (traffic waiting).

``infeasible_routes`` and ``deadlocks`` are not implemented; they are ``None``
(written as NA in the CSV) instead of a misleading 0.
"""

from dataclasses import dataclass
from typing import Optional

@dataclass
class Metrics:
    makespan: float = 0.0
    total_tardiness: float = 0.0
    mean_tardiness: float = 0.0
    tardy_jobs: int = 0
    jobs_with_due_date: int = 0
    transport_queue_wait: float = 0.0
    edge_wait: float = 0.0
    conflicts: int = 0            # edge entries delayed by an existing reservation
    transport_requests: int = 0
    skipped_transports: int = 0   # consecutive operations on the same machine
    infeasible_routes: Optional[int] = None   # not implemented
    deadlocks: Optional[int] = None           # not implemented
    schedule_changes: int = 0  # changes to already committed work (not supported)
    dispatch_replans: int = 0  # reevaluation triggers, not schedule changes
    arrival_events: int = 0       # number of dynamic arrivals processed
    decision_time: float = 0.0    # wall-clock seconds spent in dispatch decisions
