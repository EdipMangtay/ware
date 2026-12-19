"""Deterministic look-ahead schedule builder, timed belt reservations, and objective J(X, t)."""
from __future__ import annotations

from dataclasses import dataclass
import math
from time import perf_counter
from typing import Any

from engine import WarehouseSimulator
from policies.fifo import FifoPolicy
from policies.order_oriented import OrderOrientedPolicy, _remaining_items
from policies.sequence import SequencePolicy
from topology import ZONE_META

_NOMINAL_ROUNDTRIP_CACHE: dict[tuple[str, tuple[float, float]], float] = {}


@dataclass
class PlanResult:
    """Evaluation result of a candidate (prep_priority, release_priority) plan."""

    feasible: bool
    J: float
    predicted_completion: dict[str, float]
    completed_in_horizon: set[str]
    assignments: list[dict[str, Any]]
    reservations: list[dict[str, Any]]
    violations: list[str]
    sim_ticks: int
    wall_ms: float


def _nominal_pick_roundtrip_m(sim: WarehouseSimulator, zone_id: str, pick_pos: tuple[float, float]) -> float:
    """Cached nominal aisle round-trip distance: zone induction -> pick spot -> zone induction."""
    key = (zone_id, pick_pos)
    cached = _NOMINAL_ROUNDTRIP_CACHE.get(key)
    if cached is not None:
        return cached
    ix, iz = ZONE_META[zone_id]["induction_pt"]
    wp_out = sim.topo.build_aisle_waypoints((ix, iz), pick_pos, zone_id)
    d_out = sim._path_length((ix, iz), wp_out)
    wp_back = sim.topo.build_aisle_waypoints(pick_pos, (ix, iz), zone_id)
    d_back = sim._path_length(pick_pos, wp_back)
    total = d_out + d_back
    _NOMINAL_ROUNDTRIP_CACHE[key] = total
    return total


def est_remaining(sim: WarehouseSimulator, item_id: str) -> float:
    """Estimate remaining time (seconds) for ``item_id`` to reach CONSOLIDATION.

    Used by the common horizon-end completion rule for orders not completed within
    the look-ahead horizon:
      - In CONSOLIDATION or PACKAGE (or carrier in CONSOLIDATION/PACKING/CONSUMED): 0.0 s.
      - ON_BELT: remaining belt distance / belt_speed_mps.
      - READY in zone buffer: (belt_length_m - zone_entry_m[zone]) / belt_speed_mps.
      - Unpicked (on shelf or in robot handling): nominal robot travel from zone
        induction point to pick spot and back / robot_speed_mps + pick_s + drop_s
        + (belt_length_m - zone_entry_m[zone]) / belt_speed_mps.
    """
    item = sim.items[item_id]
    if item.location in ("CONSOLIDATION", "PACKAGE"):
        return 0.0

    carrier = sim.carriers.get(f"C:{item_id}")
    if carrier is not None:
        if carrier.state in ("CONSOLIDATION", "PACKING", "CONSUMED"):
            return 0.0
        if carrier.state == "ON_BELT":
            rem_m = max(0.0, sim.topo.belt_length_m - carrier.position_m)
            return rem_m / sim.cfg.belt_speed_mps
        if carrier.state == "READY":
            belt_m = sim.topo.belt_length_m - sim.topo.zone_entry_m[item.zone_id]
            return belt_m / sim.cfg.belt_speed_mps

    roundtrip_m = _nominal_pick_roundtrip_m(sim, item.zone_id, item.pick_pos)
    belt_m = sim.topo.belt_length_m - sim.topo.zone_entry_m[item.zone_id]
    return (
        roundtrip_m / sim.cfg.robot_speed_mps
        + sim.cfg.pick_s
        + sim.cfg.drop_s
        + belt_m / sim.cfg.belt_speed_mps
    )


def check_plan_feasibility(
    reservations: list[dict[str, Any]],
    *,
    headway_m: float,
    belt_speed_mps: float,
    tick_s: float,
    max_consolidation_reserved: int = 0,
    consolidation_capacity: int = 24,
    max_zone_claims: dict[str, int] | None = None,
    buffer_capacity: int = 6,
    packing_violations: list[str] | None = None,
) -> list[str]:
    """Independent physical feasibility check over reservations and resource peaks.

    Returns a list of human-readable violation strings (empty means feasible).
    """
    violations: list[str] = []

    min_entry_sep_s = headway_m / belt_speed_mps - tick_s
    by_entry: dict[float, list[dict[str, Any]]] = {}
    for res in reservations:
        pos = round(float(res["entry_position_m"]), 3)
        by_entry.setdefault(pos, []).append(res)

    for pos, entries in by_entry.items():
        if len(entries) < 2:
            continue
        ordered = sorted(entries, key=lambda r: float(r["entry_time_s"]))
        for prev, curr in zip(ordered, ordered[1:]):
            dt = float(curr["entry_time_s"]) - float(prev["entry_time_s"])
            if dt < min_entry_sep_s - 1e-6:
                violations.append(
                    f"Belt headway violation at {pos}m: {prev['item_id']} ({prev['entry_time_s']}s) "
                    f"and {curr['item_id']} ({curr['entry_time_s']}s), dt={dt:.3f}s < {min_entry_sep_s:.3f}s"
                )

    if max_consolidation_reserved > consolidation_capacity:
        violations.append(
            f"Consolidation capacity exceeded: {max_consolidation_reserved} > {consolidation_capacity}"
        )

    if max_zone_claims:
        for zid, claims in max_zone_claims.items():
            if claims > buffer_capacity:
                violations.append(
                    f"Zone buffer capacity exceeded in {zid}: {claims} > {buffer_capacity}"
                )

    if packing_violations:
        violations.extend(packing_violations)

    return violations


def default_sequences(sim: WarehouseSimulator, rule: str = "B1") -> tuple[list[str], list[str]]:
    """Return ``(prep_priority, release_priority)`` induced by rule ``'B1'`` or ``'B2'``."""
    if rule not in ("B1", "B2"):
        raise ValueError(f"Unsupported default sequence rule '{rule}'. Expected 'B1' or 'B2'.")

    queued_tasks = [t for t in sim.tasks.values() if t.status == "QUEUED"]
    ready_carriers = [c for c in sim.carriers.values() if c.state == "READY"]

    if rule == "B1":
        pol = FifoPolicy()
        prep = [t.id for t in pol.prioritize_tasks(sim, "", queued_tasks)]
        rel = [c.item_id for c in pol.prioritize_releases(sim, ready_carriers)]
        return prep, rel

    pol_b2 = OrderOrientedPolicy()
    prep = [t.id for t in pol_b2.prioritize_tasks(sim, "", queued_tasks)]
    # Order all items not yet on belt/consolidation/package using B2's exact release key
    not_on_belt = [
        it
        for it in sim.items.values()
        if it.location not in ("ON_BELT", "CONSOLIDATION", "PACKAGE")
    ]
    not_on_belt.sort(
        key=lambda it: (
            _remaining_items(sim, it.order_id),
            sim.orders[it.order_id].due_s,
            sim.orders[it.order_id].arrival_s,
            f"C:{it.id}",
        )
    )
    rel = [it.id for it in not_on_belt]
    return prep, rel


def build_schedule(
    sim: WarehouseSimulator,
    prep_priority: list[str],
    release_priority: list[str],
    horizon_s: float = 120.0,
    lookahead_tick_s: float = 0.4,
) -> PlanResult:
    """Roll out a candidate plan on a cloned simulator and compute objective J(X, t)."""
    t0_wall = perf_counter()

    max_safe_tick_s = sim.cfg.safe_gap_m / sim.cfg.belt_speed_mps
    assert 0.0 < lookahead_tick_s <= max_safe_tick_s + 1e-9, (
        f"lookahead_tick_s ({lookahead_tick_s}) must be in (0, safe_gap_m/belt_speed_mps={max_safe_tick_s:.4f}]"
    )

    # Known open orders O_t and their arrival times r_o from the ORIGINAL simulator at time t
    open_arrivals: dict[str, float] = {
        o.id: o.arrival_s for o in sim.orders.values() if o.status != "COMPLETED"
    }
    if not open_arrivals:
        wall_ms = (perf_counter() - t0_wall) * 1000.0
        return PlanResult(
            feasible=True,
            J=0.0,
            predicted_completion={},
            completed_in_horizon=set(),
            assignments=[],
            reservations=[],
            violations=[],
            sim_ticks=0,
            wall_ms=round(wall_ms, 3),
        )

    clone = sim.clone(record_logs=False)
    clone._skip_visuals = True
    clone.cfg.auto_orders = False
    clone.cfg.disruption_scenario = None
    clone._next_disruption_idx = len(clone.disruption_schedule)
    clone.cfg.tick_s = lookahead_tick_s
    clone.policy = SequencePolicy(prep_priority, release_priority)

    # Prune already-completed orders, DONE tasks, and CONSUMED carriers from the look-ahead
    # clone so per-tick scans stay O(|O_t|) instead of growing with total run length.
    open_id_set = set(open_arrivals.keys())
    active_robot_tasks = {r.task_id for r in clone.robots.values() if r.task_id is not None}
    clone.orders = {oid: o for oid, o in clone.orders.items() if oid in open_id_set}
    clone.items = {iid: it for iid, it in clone.items.items() if it.order_id in open_id_set}
    clone.tasks = {
        tid: t
        for tid, t in clone.tasks.items()
        if (t.order_id in open_id_set and t.status != "DONE") or tid in active_robot_tasks
    }
    clone.carriers = {
        cid: c
        for cid, c in clone.carriers.items()
        if c.order_id in open_id_set and c.state != "CONSUMED"
    }
    clone.packages = []

    assignments: list[dict[str, Any]] = []
    reservations: list[dict[str, Any]] = []
    clone._trace_assignments = assignments
    clone._trace_reservations = reservations

    max_consolidation_reserved = sum(len(v) for v in clone.consolidation_reserved.values())
    max_zone_claims: dict[str, int] = {
        zid: clone._zone_local_claims(zid) for zid in ("Z1", "Z2", "Z3", "Z4")
    }
    packing_violations: list[str] = []
    checked_packing: set[str] = {
        o.id for o in clone.orders.values() if o.status in ("PACKING", "COMPLETED")
    }

    n_ticks = max(1, int(round(horizon_s / lookahead_tick_s)))
    sim_ticks = 0
    open_ids = list(open_arrivals.keys())

    for _ in range(n_ticks):
        clone.step(1)
        sim_ticks += 1

        reserved_now = sum(len(v) for v in clone.consolidation_reserved.values())
        if reserved_now > max_consolidation_reserved:
            max_consolidation_reserved = reserved_now

        for zid in ("Z1", "Z2", "Z3", "Z4"):
            claims = clone._zone_local_claims(zid)
            if claims > max_zone_claims[zid]:
                max_zone_claims[zid] = claims

        all_done = True
        for oid in open_ids:
            o = clone.orders[oid]
            if o.status == "PACKING" and oid not in checked_packing:
                checked_packing.add(oid)
                missing = [
                    iid
                    for iid in o.item_ids
                    if clone.items[iid].location not in ("CONSOLIDATION", "PACKAGE")
                ]
                if missing:
                    packing_violations.append(
                        f"Order {oid} started packing with missing items: {missing}"
                    )
            if o.status != "COMPLETED":
                all_done = False

        if all_done:
            break

    t_h = clone.time_s
    predicted_completion: dict[str, float] = {}
    completed_in_horizon: set[str] = set()

    for oid in open_ids:
        order = clone.orders[oid]
        if order.status == "COMPLETED" and order.completed_s is not None:
            completed_in_horizon.add(oid)
            predicted_completion[oid] = order.completed_s
        else:
            max_rem = max((est_remaining(clone, iid) for iid in order.item_ids), default=0.0)
            pack_dur = clone.cfg.packing_base_s + clone.cfg.packing_per_item_s * len(order.item_ids)
            predicted_completion[oid] = round(t_h + max_rem + pack_dur, 3)

    headway_m = clone.cfg.carrier_length_m + clone.cfg.safe_gap_m
    violations = check_plan_feasibility(
        reservations,
        headway_m=headway_m,
        belt_speed_mps=clone.cfg.belt_speed_mps,
        tick_s=lookahead_tick_s,
        max_consolidation_reserved=max_consolidation_reserved,
        consolidation_capacity=clone.cfg.consolidation_slots,
        max_zone_claims=max_zone_claims,
        buffer_capacity=clone.cfg.buffer_slots_per_zone,
        packing_violations=packing_violations,
    )

    if violations:
        feasible = False
        j_val = math.inf
    else:
        feasible = True
        j_val = sum(predicted_completion[oid] - open_arrivals[oid] for oid in open_ids) / len(open_ids)

    wall_ms = (perf_counter() - t0_wall) * 1000.0
    return PlanResult(
        feasible=feasible,
        J=j_val,
        predicted_completion=predicted_completion,
        completed_in_horizon=completed_in_horizon,
        assignments=assignments,
        reservations=reservations,
        violations=violations,
        sim_ticks=sim_ticks,
        wall_ms=round(wall_ms, 3),
    )
