"""Simulation-time and wall-clock performance metrics for WareTwin experiments."""
from __future__ import annotations

import math
from typing import Any

from engine import WarehouseSimulator


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return sorted_vals[lo]
    frac = k - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _mean(vals: list[float]) -> float | None:
    if not vals:
        return None
    return sum(vals) / len(vals)


def compute_metrics(sim: WarehouseSimulator, warmup_s: float = 120.0) -> dict[str, Any]:
    """Compute post-warmup operational (sim-time) and planning (wall-time) metrics.

    Only orders that ARRIVED strictly after ``warmup_s`` are included (when
    ``warmup_s <= 0``, all orders are included). Open orders at the end of the run
    are reported explicitly (count and mean age) and never hidden in completion averages.
    """
    eligible = [
        o
        for o in sim.orders.values()
        if (o.arrival_s > warmup_s if warmup_s > 0.0 else True)
    ]
    eligible_ids = {o.id for o in eligible}

    completed_orders = [
        o for o in eligible if o.status == "COMPLETED" and o.completed_s is not None
    ]
    open_orders = [o for o in eligible if o.status != "COMPLETED"]

    comp_times = sorted(
        (o.completed_s - o.arrival_s)
        for o in completed_orders
        if o.completed_s is not None
    )

    open_ages = [max(0.0, sim.time_s - o.arrival_s) for o in open_orders]
    open_mean_age = (sum(open_ages) / len(open_ages)) if open_ages else 0.0

    late_count = sum(
        1
        for o in completed_orders
        if o.completed_s is not None and o.completed_s > o.due_s
    )
    late_rate = (late_count / len(completed_orders)) if completed_orders else None

    effective_window_s = max(1.0, sim.time_s - max(0.0, warmup_s))
    throughput_per_hour = (len(completed_orders) / effective_window_s) * 3600.0

    # Derive buffer wait (DROP_END -> BELT_ENTER) and consolidation wait (BELT_EXIT -> PACK_START)
    drop_end_t: dict[str, float] = {}
    belt_enter_t: dict[str, float] = {}
    belt_exit_t: dict[str, float] = {}
    pack_start_t: dict[str, float] = {}

    for ev in sim.event_log:
        oid = ev.get("order_id")
        if oid not in eligible_ids:
            continue
        etype = ev.get("type")
        iid = ev.get("item_id")
        t = float(ev["time_s"])
        if etype == "DROP_END" and iid:
            drop_end_t[iid] = t
        elif etype == "BELT_ENTER" and iid:
            belt_enter_t[iid] = t
        elif etype == "BELT_EXIT" and iid:
            belt_exit_t[iid] = t
        elif etype == "PACK_START" and oid:
            pack_start_t[oid] = t

    buffer_waits: list[float] = []
    consolidation_waits: list[float] = []
    for o in eligible:
        p_start = pack_start_t.get(o.id)
        for iid in o.item_ids:
            if iid in drop_end_t and iid in belt_enter_t:
                buffer_waits.append(max(0.0, belt_enter_t[iid] - drop_end_t[iid]))
            if iid in belt_exit_t and p_start is not None:
                consolidation_waits.append(max(0.0, p_start - belt_exit_t[iid]))

    # Wall-clock planning metrics (strictly separate from simulation-time metrics)
    plan_decisions = [d for d in sim.decision_log if d.get("kind") == "plan"]
    wall_times_ms = [
        float(d["details"]["wall_ms"])
        for d in plan_decisions
        if "wall_ms" in d.get("details", {}) and d["details"]["wall_ms"] is not None
    ]
    plans_accepted = sum(
        1 for d in plan_decisions if bool(d.get("details", {}).get("accepted"))
    )
    total_evaluations = sum(
        int(d.get("details", {}).get("evaluations", 0)) for d in plan_decisions
    )

    def _r(val: float | None, digits: int = 3) -> float | None:
        return round(val, digits) if val is not None else None

    return {
        "warmup_s": round(warmup_s, 2),
        "sim_time_s": round(sim.time_s, 2),
        "generated": len(eligible),
        "completed": len(completed_orders),
        "open_at_end": len(open_orders),
        "open_at_end_mean_age_s": round(open_mean_age, 3),
        "mean_completion_s": _r(_mean(comp_times)),
        "median_completion_s": _r(_percentile(comp_times, 50.0)),
        "p95_completion_s": _r(_percentile(comp_times, 95.0)),
        "late_rate": _r(late_rate, 4),
        "throughput_per_hour": round(throughput_per_hour, 2),
        "mean_consolidation_wait_s": _r(_mean(consolidation_waits)),
        "mean_buffer_wait_s": _r(_mean(buffer_waits)),
        "plan_count": len(plan_decisions),
        "plans_accepted": plans_accepted,
        "total_evaluations": total_evaluations,
        "mean_decision_wall_ms": round(sum(wall_times_ms) / len(wall_times_ms), 3) if wall_times_ms else 0.0,
        "total_decision_wall_ms": round(sum(wall_times_ms), 3) if wall_times_ms else 0.0,
    }
