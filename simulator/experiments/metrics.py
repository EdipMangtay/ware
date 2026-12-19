"""Simulation-time, disruption-recovery, and wall-clock metrics for WareTwin experiments."""
from __future__ import annotations

import bisect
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


def _r(val: float | None, digits: int = 3) -> float | None:
    return round(val, digits) if val is not None else None


def _disruption_episodes(sim: WarehouseSimulator) -> list[tuple[float, float]]:
    """Group simultaneous same-kind disruption injections into unique ``(start_s, end_s)`` episodes."""
    seen: set[tuple[float, float, str]] = set()
    episodes: list[tuple[float, float]] = []
    for ev in sim.injected_disruptions:
        start_s = round(float(ev["time_s"]), 3)
        end_s = round(float(ev["end_s"]), 3)
        kind = str(ev["kind"])
        key = (start_s, end_s, kind)
        if key not in seen:
            seen.add(key)
            episodes.append((start_s, end_s))
    episodes.sort(key=lambda ep: (ep[0], ep[1]))
    return episodes


def _episode_recovery_time_s(
    comp_ts: list[float],
    start_s: float,
    end_s: float,
    sim_end_s: float,
    *,
    pre_window_s: float = 300.0,
    rolling_window_s: float = 120.0,
    threshold_ratio: float = 0.9,
) -> float:
    """Compute time from ``end_s`` until 120 s rolling completion rate >= 90% of pre-disruption rate."""
    if end_s >= sim_end_s:
        return 0.0

    pre_start = max(0.0, start_s - pre_window_s)
    pre_dur = max(1.0, start_s - pre_start)
    lo_pre = bisect.bisect_left(comp_ts, pre_start)
    hi_pre = bisect.bisect_left(comp_ts, start_s)
    pre_rate = (hi_pre - lo_pre) / pre_dur
    if pre_rate <= 0.0:
        return 0.0

    target_rate = threshold_ratio * pre_rate

    # Candidate evaluation times from end_s to sim_end_s (1 s grid + exact completion times)
    candidates: set[float] = {end_s, sim_end_s}
    t_grid = math.ceil(end_s)
    while t_grid <= sim_end_s:
        candidates.add(float(t_grid))
        t_grid += 1
    for c_t in comp_ts:
        if end_s <= c_t <= sim_end_s:
            candidates.add(c_t)

    for t in sorted(candidates):
        lo = bisect.bisect_left(comp_ts, t - rolling_window_s)
        hi = bisect.bisect_right(comp_ts, t)
        rolling_rate = (hi - lo) / rolling_window_s
        if rolling_rate >= target_rate - 1e-12:
            return max(0.0, t - end_s)

    return max(0.0, sim_end_s - end_s)


def compute_disruption_metrics(
    sim: WarehouseSimulator,
    warmup_s: float = 120.0,
) -> dict[str, Any]:
    """Compute H3 disruption-impact and recovery metrics separately from standard KPIs.

    - ``affected_mean_completion_s`` / ``affected_late_rate``: over post-warmup orders arriving
      within ``[start_s - 30 s, end_s + 300 s]`` of any disruption episode.
    - ``recovery_time_s``: mean over disruption episodes of time from disruption end until the
      120 s rolling completion rate returns to >= 90% of its mean over the 300 s before the
      disruption (capped at ``sim.time_s``).
    - ``accumulated_delay_s``: sum over affected orders of ``max(0, completed_s - due_s)``;
      open affected orders are evaluated at their end-of-run age (``completed_s = sim.time_s``),
      contributing ``max(0, sim.time_s - due_s)``.
    - ``plan_changes``: total changed positions across ``"plan"`` and ``"repair"`` decisions.
    """
    episodes = _disruption_episodes(sim)
    eligible = [
        o
        for o in sim.orders.values()
        if (o.arrival_s > warmup_s if warmup_s > 0.0 else True)
    ]

    plan_changes = 0
    repair_count = 0
    for d in sim.decision_log:
        kind = d.get("kind")
        det = d.get("details", {})
        if kind == "plan":
            plan_changes += int(det.get("changed_task_positions", 0)) + int(
                det.get("changed_release_positions", 0)
            )
        elif kind == "repair":
            repair_count += 1
            if "changed_task_positions" in det or "changed_release_positions" in det:
                plan_changes += int(det.get("changed_task_positions", 0)) + int(
                    det.get("changed_release_positions", 0)
                )
            else:
                plan_changes += int(det.get("moved_tasks", 0)) + int(
                    det.get("moved_releases", 0)
                )

    if not episodes:
        return {
            "affected_orders": 0,
            "affected_mean_completion_s": None,
            "affected_late_rate": None,
            "recovery_time_s": None,
            "accumulated_delay_s": 0.0,
            "plan_changes": plan_changes,
            "repair_count": repair_count,
        }

    affected = [
        o
        for o in eligible
        if any((s - 30.0 - 1e-9) <= o.arrival_s <= (e + 300.0 + 1e-9) for s, e in episodes)
    ]
    affected_completed = [
        o for o in affected if o.status == "COMPLETED" and o.completed_s is not None
    ]
    affected_comp_times = [
        (o.completed_s - o.arrival_s)
        for o in affected_completed
        if o.completed_s is not None
    ]
    affected_late_count = sum(
        1
        for o in affected_completed
        if o.completed_s is not None and o.completed_s > o.due_s
    )
    affected_late_rate = (
        (affected_late_count / len(affected_completed)) if affected_completed else None
    )

    accumulated_delay = 0.0
    for o in affected:
        eff_end = o.completed_s if (o.status == "COMPLETED" and o.completed_s is not None) else sim.time_s
        accumulated_delay += max(0.0, eff_end - o.due_s)

    comp_ts = sorted(
        o.completed_s
        for o in sim.orders.values()
        if o.status == "COMPLETED" and o.completed_s is not None
    )
    recoveries = [
        _episode_recovery_time_s(comp_ts, start_s, end_s, sim.time_s)
        for start_s, end_s in episodes
    ]

    return {
        "affected_orders": len(affected),
        "affected_mean_completion_s": _r(_mean(affected_comp_times)),
        "affected_late_rate": _r(affected_late_rate, 4),
        "recovery_time_s": _r(_mean(recoveries)),
        "accumulated_delay_s": round(accumulated_delay, 3),
        "plan_changes": plan_changes,
        "repair_count": repair_count,
    }


def compute_metrics(sim: WarehouseSimulator, warmup_s: float = 120.0) -> dict[str, Any]:
    """Compute post-warmup operational (sim-time), disruption, and planning (wall-time) metrics.

    Only orders that ARRIVED strictly after ``warmup_s`` are included (when
    ``warmup_s <= 0``, all orders are included). Open orders at the end of the run
    are reported explicitly (count and mean age) and never hidden in completion averages;
    ``all_orders_mean_s`` reports the censored mean over all eligible orders (counting open
    orders at their age ``sim.time_s - arrival_s``).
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
    all_order_durations = [
        (o.completed_s - o.arrival_s)
        if (o.status == "COMPLETED" and o.completed_s is not None)
        else max(0.0, sim.time_s - o.arrival_s)
        for o in eligible
    ]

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

    disruption_metrics = compute_disruption_metrics(sim, warmup_s=warmup_s)

    return {
        "warmup_s": round(warmup_s, 2),
        "sim_time_s": round(sim.time_s, 2),
        "generated": len(eligible),
        "completed": len(completed_orders),
        "open_at_end": len(open_orders),
        "open_at_end_mean_age_s": round(open_mean_age, 3),
        "mean_completion_s": _r(_mean(comp_times)),
        "all_orders_mean_s": _r(_mean(all_order_durations)),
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
        **disruption_metrics,
    }
