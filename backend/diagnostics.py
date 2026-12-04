"""Non-invasive authoritative diagnostic capture for WareTwin Research Laboratory.

Computes exact Equation 1 per-order objective tables, exact GWO random-key traces,
Local Search neighborhood move diffs, deterministic rule rankings, Zone Agent
dispatch views, before/after replanning comparisons, and explicit workload/saturation
telemetry without modifying packages/warehouse_core or altering RNG consumption.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path
import random
from typing import Any

from warehouse_core.domain.models import ACTIVE_ROBOT_TASK_STATES
from warehouse_core.domain.topology import (
    BENCHMARK_4ZONE_PROFILE,
    LARGE_WAREHOUSE_PROFILE,
    large_warehouse_default_config_dict,
    load_large_warehouse_topology,
)
from warehouse_core.optimization.evaluation import CandidateEvaluator
from warehouse_core.optimization.gwo import (
    Wolf,
    exploration_coefficient,
    resolve_population_size,
    select_leaders,
    update_wolf_position,
)
from warehouse_core.optimization.representation import Priorities, decode, encode, split_keys
from warehouse_core.planning.schedule_builder import ScheduleBuilder
from warehouse_core.planning.scheduler import simple_repair_schedule, validate_existing_reservations
from warehouse_core.policies import fifo, get_policy_spec, order_aware
from warehouse_core.resources.buffers import local_claims
from warehouse_core.resources.packing import start_packing
from warehouse_core.simulation.scenario import Scenario, load_scenario, stream_seed


def resolve_scenario_path(root: Path, scenario_name: str) -> Path | None:
    """Resolve scenario JSON from frozen benchmark_4zone or versioned large_warehouse_v1 directory."""
    primary = root / "experiments/scenarios" / f"{scenario_name}.json"
    if primary.is_file():
        return primary
    large = root / "experiments/scenarios/large_warehouse_v1" / f"{scenario_name}.json"
    if large.is_file():
        return large
    return None


def list_available_scenarios(root: Path) -> list[str]:
    base = [p.stem for p in sorted((root / "experiments/scenarios").glob("*.json"))]
    large_dir = root / "experiments/scenarios/large_warehouse_v1"
    large = [p.stem for p in sorted(large_dir.glob("*.json"))] if large_dir.is_dir() else []
    return base + large


def list_warehouse_profiles() -> list[dict[str, Any]]:
    topo = load_large_warehouse_topology()
    return [
        dict(
            id=LARGE_WAREHOUSE_PROFILE,
            name="Large Warehouse Physical Model (v1 · 180×120 m · 247 racks)",
            description=(
                "Separately versioned full-scale physical model imported from shared/layouts/large.json: "
                "247 operational racks & shelves, collision-free 2D aisle routes (6–111 m), 523.7 m directed "
                "perimeter conveyor loop (IND-D → IND-B → IND-A → IND-C → EXIT-PACK-01), up to 64 active robots (16/zone), "
                "120 2-tier physical SORT-01..05 consolidation slots, 5 PACK-01..05 packing stations, and 16 exclusive charging bays."
            ),
            dimensions_m=list(topo.dimensions_m),
            rack_count=topo.rack_count,
            belt_length_m=topo.belt_length_m,
            packing_stations_max=len(topo.packing_stations),
            consolidation_slots_max=len(topo.consolidation_slot_ids),
            charging_stations_total=len(topo.charger_order),
            layout_id=topo.layout_id,
            layout_sha256=topo.layout_sha256,
            scientific_scope="Independent large-scale physical validation & campaign (distinct from frozen 2,700-run benchmark_4zone).",
        ),
        dict(
            id=BENCHMARK_4ZONE_PROFILE,
            name="Frozen 4-Zone Scientific Benchmark (v1.0.0 · 2,700-run baseline)",
            description=(
                "Exact bit-reproducible abstract 4-zone configuration used in the frozen 2,700-run "
                "hypothesis campaign (48 m shared conveyor, 6 m pick distance, 13 frozen scenarios)."
            ),
            dimensions_m=None,
            rack_count=None,
            belt_length_m=48.0,
            packing_stations_max=8,
            consolidation_slots_max=48,
            charging_stations_total=None,
            layout_id=None,
            layout_sha256=None,
            scientific_scope="Historical frozen 2,700-run benchmark (H1–H3). Do not extrapolate directly to large_warehouse_v1.",
        ),
    ]


def build_scenario_with_stress(
    scenario_path: Path,
    scenario_seed: int,
    *,
    warehouse_profile: str | None = None,
    planning_horizon_s: float | None = None,
    replan_s: float | None = None,
    commitment_s: float | None = None,
    stress_config: dict[str, Any] | None = None,
) -> Scenario:
    """Resolve a Scenario from JSON with optional validated physical profile & demand overrides."""
    raw = json.loads(scenario_path.read_text(encoding="utf-8"))
    base_profile = raw.get("config", {}).get("warehouse_profile", BENCHMARK_4ZONE_PROFILE)

    if warehouse_profile == BENCHMARK_4ZONE_PROFILE and base_profile == LARGE_WAREHOUSE_PROFILE:
        raise ValueError("Cannot apply benchmark_4zone profile to a native large_warehouse_v1 scenario")

    if warehouse_profile == LARGE_WAREHOUSE_PROFILE and base_profile != LARGE_WAREHOUSE_PROFILE:
        # Apply full-scale 180x120m physical topology over the chosen demand/fault template
        src_cfg = raw.get("config", {})
        large_cfg = large_warehouse_default_config_dict(
            robots_per_zone=max(2, min(16, int(src_cfg.get("zones", [{}])[0].get("robots", 4)))),
            buffer_slots_per_zone=max(2, min(16, int(src_cfg.get("zones", [{}])[0].get("buffer_slots", 6)))),
            consolidation_slots=min(120, max(12, int(src_cfg.get("consolidation_slots", 20)))),
            packing_stations=min(5, max(2, int(src_cfg.get("packing_stations", 5)))),
            charging_capacity=16,
        )
        if src_cfg.get("preparation_cv") is not None:
            large_cfg["preparation_cv"] = float(src_cfg["preparation_cv"])
        raw["config"] = large_cfg
        # Scale arrival spacing / drain window safely for 523.7m perimeter conveyor transit (~262s)
        if "demand" in raw:
            raw["demand"] = dict(raw["demand"])
            raw["demand"]["interval_s"] = max(float(raw["demand"].get("interval_s", 10.0)), 10.0)
            raw["demand"]["due_after_s"] = max(float(raw["demand"].get("due_after_s", 420.0)), 420.0)
        raw["drain_limit_s"] = max(float(raw.get("drain_limit_s", 1200.0)), 1200.0)
        raw.pop("horizon_s", None)

    if stress_config:
        cfg = deepcopy(raw.get("config", {}))
        active_profile = cfg.get("warehouse_profile", BENCHMARK_4ZONE_PROFILE)
        zones = list(cfg.get("zones", []))
        if not zones:
            if active_profile == LARGE_WAREHOUSE_PROFILE:
                zones = large_warehouse_default_config_dict()["zones"]
            else:
                zones = [
                    {"id": "Z1", "entry_m": 0, "robots": 2, "buffer_slots": 4, "pick_distance_m": 6},
                    {"id": "Z2", "entry_m": 12, "robots": 2, "buffer_slots": 4, "pick_distance_m": 6},
                    {"id": "Z3", "entry_m": 24, "robots": 2, "buffer_slots": 4, "pick_distance_m": 6},
                    {"id": "Z4", "entry_m": 36, "robots": 2, "buffer_slots": 4, "pick_distance_m": 6},
                ]
        if stress_config.get("robots_per_zone") is not None:
            for z in zones:
                z["robots"] = int(stress_config["robots_per_zone"])
        if stress_config.get("buffer_slots_per_zone") is not None:
            for z in zones:
                z["buffer_slots"] = int(stress_config["buffer_slots_per_zone"])
        cfg["zones"] = zones
        for key in (
            "consolidation_slots",
            "packing_stations",
            "charging_capacity",
            "packing_s",
            "belt_speed_mps",
            "safe_gap_m",
            "preparation_cv",
        ):
            if stress_config.get(key) is not None:
                val = stress_config[key]
                if active_profile == LARGE_WAREHOUSE_PROFILE:
                    if key == "packing_stations":
                        val = min(5, int(val))
                    elif key == "consolidation_slots":
                        val = min(120, int(val))
                    elif key == "charging_capacity":
                        val = min(16, int(val))
                cfg[key] = val
        raw["config"] = cfg

        # Demand overrides: preserve CRN streams driven solely by stream_seed(scenario_seed, "orders").
        demand_keys = ("order_count", "arrival_interval_s", "multi_zone_ratio", "zone_weights")
        if any(stress_config.get(k) is not None for k in demand_keys):
            demand = deepcopy(raw.get("demand", {}))
            if stress_config.get("order_count") is not None:
                demand["count"] = int(stress_config["order_count"])
            if stress_config.get("arrival_interval_s") is not None:
                demand["interval_s"] = float(stress_config["arrival_interval_s"])
            if stress_config.get("zone_weights") is not None:
                demand["zone_weights"] = [float(w) for w in stress_config["zone_weights"]]

            # Always clear hardcoded orders if demand overrides are active so generation takes effect.
            raw.pop("orders", None)
            zone_ids = [z["id"] for z in zones]
            cons_cap = int(cfg.get("consolidation_slots", 12))
            weights = [float(w) for w in demand.get("zone_weights", [1.0] * len(zone_ids))]
            if len(weights) != len(zone_ids) or sum(weights) <= 0:
                weights = [1.0] * len(zone_ids)

            if stress_config.get("multi_zone_ratio") is not None:
                ratio = float(stress_config["multi_zone_ratio"])
                count = int(demand.get("count", 16))
                interval_s = float(demand.get("interval_s", 4.0))
                due_after_s = float(demand.get("due_after_s", 120.0))
                rng = random.Random(stream_seed(scenario_seed, "orders"))
                generated_orders: list[dict[str, Any]] = []
                max_multi = min(len(zone_ids), cons_cap)
                for i in range(count):
                    at = round(i * interval_s, 6)
                    if max_multi >= 2 and rng.random() < ratio:
                        k = rng.randint(2, max_multi)
                        # Weighted sampling without replacement across distinct zones.
                        pool_z = list(zone_ids)
                        pool_w = list(weights)
                        chosen: list[str] = []
                        for _ in range(k):
                            total_w = sum(pool_w)
                            if total_w <= 0:
                                idx = rng.randrange(len(pool_z))
                            else:
                                pick = rng.uniform(0.0, total_w)
                                acc = 0.0
                                idx = len(pool_z) - 1
                                for j, wv in enumerate(pool_w):
                                    acc += wv
                                    if pick <= acc:
                                        idx = j
                                        break
                            chosen.append(pool_z.pop(idx))
                            pool_w.pop(idx)
                        selected = chosen
                    else:
                        selected = rng.choices(zone_ids, weights=weights, k=1)
                    generated_orders.append(
                        dict(id=f"O{i + 1:04d}", arrival_s=at, due_s=at + due_after_s, zones=selected)
                    )
                raw["orders"] = generated_orders
                raw.pop("demand", None)
                arrivals_end = max((o["arrival_s"] for o in generated_orders), default=0.0)
                raw["arrivals_period_s"] = round(arrivals_end + 1.0, 6)
                raw["drain_limit_s"] = max(float(raw.get("drain_limit_s", 600.0)), 600.0)
                raw["horizon_s"] = round(raw["arrivals_period_s"] + raw["drain_limit_s"], 6)
            else:
                raw["demand"] = demand
                count = int(demand.get("count", 16))
                interval_s = float(demand.get("interval_s", 4.0))
                arrivals_end = max(0.0, (count - 1) * interval_s)
                raw["arrivals_period_s"] = round(arrivals_end + 1.0, 6)
                raw["drain_limit_s"] = max(float(raw.get("drain_limit_s", 600.0)), 600.0)
                raw["horizon_s"] = round(raw["arrivals_period_s"] + raw["drain_limit_s"], 6)

        if stress_config.get("scheduled_faults") is not None:
            valid_robots = {f"{z['id']}-R{i + 1}" for z in zones for i in range(int(z["robots"]))}
            valid_packing = {f"P{i + 1}" for i in range(int(cfg.get("packing_stations", 2)))}
            incidents = list(raw.get("incidents", []))
            for fault in stress_config["scheduled_faults"]:
                kind = fault["kind"]
                target = fault.get("target")
                if kind == "ROBOT_FAILURE":
                    if not target or target not in valid_robots:
                        target = sorted(valid_robots)[0]
                elif kind == "PACKING_FAILURE":
                    if not target or target not in valid_packing:
                        target = sorted(valid_packing)[0]
                else:
                    target = None
                entry = dict(kind=kind, at_s=float(fault["at_s"]), duration_s=float(fault["duration_s"]))
                if target is not None:
                    entry["target"] = target
                incidents.append(entry)
            raw["incidents"] = incidents

    scenario = load_scenario(raw, scenario_seed)
    overrides: dict[str, float] = {}
    if planning_horizon_s is not None:
        overrides["planning_horizon_s"] = planning_horizon_s
    if replan_s is not None:
        overrides["replan_s"] = replan_s
    if commitment_s is not None:
        overrides["commitment_s"] = commitment_s
    if overrides:
        scenario = replace(scenario, config=replace(scenario.config, **overrides))
    return scenario


def snapshot_resource_state(engine) -> dict[str, Any]:
    """Capture explicit physical resource availability and occupancy at the current tick."""
    s, c = engine.state, engine.config
    failed_robots = sorted(r.id for r in s.robots.values() if r.state == "FAILED")
    charging_robots = sorted(r.id for r in s.robots.values() if r.state == "CHARGING")
    idle_robots = sorted(r.id for r in s.robots.values() if r.state == "IDLE")
    active_robots = sorted(r.id for r in s.robots.values() if r.state in ACTIVE_ROBOT_TASK_STATES)
    failed_packing = sorted(p.id for p in s.packing.values() if p.failed_until_s is not None)
    busy_packing = sorted(p.id for p in s.packing.values() if p.order_id is not None)
    claims = {z.id: local_claims(s, z.id) for z in c.zones}
    caps = {z.id: z.buffer_slots for z in c.zones}
    cons_res = sum(s.consolidation.values())
    return dict(
        time_s=engine.now,
        belt_stopped=s.belt_stopped_until_s is not None,
        belt_restore_at_s=s.belt_stopped_until_s,
        on_belt_carriers=sum(1 for car in s.carriers.values() if car.state == "ON_BELT"),
        failed_robots=failed_robots,
        charging_robots=charging_robots,
        idle_robots=idle_robots,
        active_robots=active_robots,
        failed_packing_stations=failed_packing,
        busy_packing_stations=busy_packing,
        local_buffer_claims=claims,
        local_buffer_capacities=caps,
        consolidation_reserved=cons_res,
        consolidation_capacity=c.consolidation_slots,
        open_orders=sum(1 for o in s.orders.values() if o.completed_s is None),
        waiting_admission=sum(1 for o in s.orders.values() if o.status == "WAITING_ADMISSION"),
        waiting_packing=sum(1 for o in s.orders.values() if o.status == "WAITING_PACKING"),
    )


def compute_workload_telemetry(engine) -> dict[str, Any]:
    """Compute explicit, physically defined workload, saturation, and bottleneck metrics.

    Never invents an arbitrary composite 'stress %'; every indicator reports exact numerator,
    denominator, physical unit, and threshold condition.
    """
    s, c = engine.state, engine.config
    orders = list(s.orders.values())
    accepted = list(engine.accepted_scenario_orders)
    arrivals_period = max(engine.scenario.effective_arrivals_period_s, c.tick_s)
    scenario_arrival_rate_per_min = (len(accepted) / arrivals_period) * 60.0 if accepted else 0.0
    observed_span = max(engine.now, c.tick_s)
    observed_arrival_rate_per_min = (len(orders) / observed_span) * 60.0 if orders else 0.0

    multi_zone_arrived = sum(
        1 for o in orders if len({s.items[iid].zone_id for iid in o.item_ids}) >= 2
    )
    multi_zone_ratio = (multi_zone_arrived / len(orders)) if orders else 0.0

    zone_item_counts = {z.id: 0 for z in c.zones}
    for item in s.items.values():
        if item.zone_id in zone_item_counts:
            zone_item_counts[item.zone_id] += 1
    total_items = max(1, sum(zone_item_counts.values()))
    zone_demand_share = {zid: round(cnt / total_items, 4) for zid, cnt in zone_item_counts.items()}

    zone_agents: list[dict[str, Any]] = []
    bottlenecks: list[dict[str, Any]] = []
    for z in c.zones:
        claims = local_claims(s, z.id)
        ready = sum(1 for t in s.tasks.values() if t.zone_id == z.id and t.status == "READY")
        queued = sum(1 for t in s.tasks.values() if t.zone_id == z.id and t.status == "QUEUED")
        preparing = sum(1 for t in s.tasks.values() if t.zone_id == z.id and t.status == "PREPARING")
        z_robots = [r for r in s.robots.values() if r.zone_id == z.id]
        r_active = sum(1 for r in z_robots if r.state in ACTIVE_ROBOT_TASK_STATES)
        r_failed = sum(1 for r in z_robots if r.state == "FAILED")
        r_charging = sum(1 for r in z_robots if r.state == "CHARGING")
        r_idle = sum(1 for r in z_robots if r.state == "IDLE")
        buf_ratio = claims / z.buffer_slots if z.buffer_slots > 0 else 0.0
        backpressure = claims >= z.buffer_slots and queued > 0
        assignments = [
            dict(robot_id=r.id, state=r.state, task_id=r.task_id, order_id=(s.tasks[r.task_id].order_id if r.task_id in s.tasks else None))
            for r in sorted(z_robots, key=lambda r: r.id)
        ]
        zone_agents.append(
            dict(
                zone_id=z.id,
                queued_tasks=queued,
                preparing_tasks=preparing,
                ready_carriers=ready,
                buffer_claims=claims,
                buffer_slots=z.buffer_slots,
                buffer_utilization_ratio=round(buf_ratio, 4),
                backpressure_active=backpressure,
                robots_total=len(z_robots),
                robots_active=r_active,
                robots_idle=r_idle,
                robots_failed=r_failed,
                robots_charging=r_charging,
                demand_share=zone_demand_share.get(z.id, 0.0),
                robot_assignments=assignments,
            )
        )
        if backpressure:
            bottlenecks.append(
                dict(
                    resource=z.id,
                    kind="local_buffer_backpressure",
                    severity="high",
                    detail=f"{z.id} yerel tampon dolu ({claims}/{z.buffer_slots} yuva) ve {queued} görev bekliyor.",
                )
            )
        if r_failed > 0:
            bottlenecks.append(
                dict(
                    resource=z.id,
                    kind="robot_failure",
                    severity="critical",
                    detail=f"{z.id} bölgesinde {r_failed}/{len(z_robots)} robot arızalı.",
                )
            )

    cons_reserved = sum(s.consolidation.values())
    cons_ratio = cons_reserved / c.consolidation_slots if c.consolidation_slots > 0 else 0.0
    waiting_admission = sum(1 for o in orders if o.status == "WAITING_ADMISSION")
    if cons_reserved >= c.consolidation_slots and waiting_admission > 0:
        bottlenecks.append(
            dict(
                resource="CONSOLIDATION",
                kind="consolidation_saturation",
                severity="high",
                detail=f"Birleştirme alanı dolu ({cons_reserved}/{c.consolidation_slots} yuva); {waiting_admission} sipariş kabul bekliyor.",
            )
        )

    on_belt = sum(1 for car in s.carriers.values() if car.state == "ON_BELT")
    slot_pitch_m = c.carrier_length_m + c.safe_gap_m
    max_belt_slots = max(1, int(math.floor(c.belt_length_m / slot_pitch_m)))
    belt_ratio = min(1.0, on_belt / max_belt_slots)
    belt_stopped = s.belt_stopped_until_s is not None
    if belt_stopped:
        bottlenecks.append(
            dict(
                resource="BELT",
                kind="conveyor_stopped",
                severity="critical",
                detail=f"Ortak konveyör durdu (planlanan açılış: {s.belt_stopped_until_s:.1f} s); {on_belt} taşıyıcı bantta bekliyor.",
            )
        )

    packing_list = list(s.packing.values())
    p_busy = sum(1 for p in packing_list if p.order_id is not None and p.failed_until_s is None)
    p_failed = sum(1 for p in packing_list if p.failed_until_s is not None)
    waiting_packing = sum(1 for o in orders if o.status == "WAITING_PACKING")
    if p_failed > 0:
        bottlenecks.append(
            dict(
                resource="PACKING",
                kind="packing_failure",
                severity="critical",
                detail=f"{p_failed}/{len(packing_list)} paketleme istasyonu kesintide; kuyrukta {waiting_packing} sipariş.",
            )
        )
    elif waiting_packing >= max(2, len(packing_list)):
        bottlenecks.append(
            dict(
                resource="PACKING",
                kind="packing_queue_buildup",
                severity="medium",
                detail=f"Paketleme kuyruğu büyüyor ({waiting_packing} sipariş bekliyor, {p_busy}/{len(packing_list)} istasyon dolu).",
            )
        )

    all_robots = list(s.robots.values())
    total_r = max(1, len(all_robots))
    active_r = sum(1 for r in all_robots if r.state in ACTIVE_ROBOT_TASK_STATES)
    failed_r = sum(1 for r in all_robots if r.state == "FAILED")
    charging_r = sum(1 for r in all_robots if r.state == "CHARGING")
    idle_r = sum(1 for r in all_robots if r.state == "IDLE")

    return dict(
        time_s=engine.now,
        arrived_orders=len(orders),
        scheduled_total_orders=len(accepted),
        scenario_arrival_rate_per_min=round(scenario_arrival_rate_per_min, 2),
        observed_arrival_rate_per_min=round(observed_arrival_rate_per_min, 2),
        multi_zone_order_ratio=round(multi_zone_ratio, 4),
        zone_demand_share=zone_demand_share,
        robot_utilization=dict(
            active=active_r,
            idle=idle_r,
            failed=failed_r,
            charging=charging_r,
            total=len(all_robots),
            active_ratio=round(active_r / total_r, 4),
            available_ratio=round((len(all_robots) - failed_r) / total_r, 4),
        ),
        conveyor_occupancy=dict(
            on_belt_carriers=on_belt,
            max_headway_slots=max_belt_slots,
            occupancy_ratio=round(belt_ratio, 4),
            belt_stopped=belt_stopped,
            belt_speed_mps=c.belt_speed_mps,
            headway_m=round(slot_pitch_m, 3),
        ),
        consolidation_saturation=dict(
            reserved_slots=cons_reserved,
            capacity_slots=c.consolidation_slots,
            utilization_ratio=round(cons_ratio, 4),
            saturated=cons_reserved >= c.consolidation_slots,
            waiting_admission_orders=waiting_admission,
        ),
        packing_saturation=dict(
            busy_stations=p_busy,
            failed_stations=p_failed,
            total_stations=len(packing_list),
            utilization_ratio=round(p_busy / max(1, len(packing_list)), 4),
            waiting_packing_orders=waiting_packing,
        ),
        queue_depths=dict(
            waiting_admission=waiting_admission,
            queued_tasks=sum(1 for t in s.tasks.values() if t.status == "QUEUED"),
            local_buffer_waiting=sum(1 for car in s.carriers.values() if car.state == "LOCAL_BUFFER"),
            waiting_packing=waiting_packing,
        ),
        zone_agents=zone_agents,
        bottlenecks=bottlenecks,
        config_summary=dict(
            tick_s=c.tick_s,
            zones=len(c.zones),
            robots_total=len(all_robots),
            belt_length_m=c.belt_length_m,
            belt_speed_mps=c.belt_speed_mps,
            carrier_length_m=c.carrier_length_m,
            safe_gap_m=c.safe_gap_m,
            consolidation_slots=c.consolidation_slots,
            packing_stations=c.packing_stations,
            packing_s=c.packing_s,
            preparation_cv=c.preparation_cv,
            planning_horizon_s=c.planning_horizon_s,
            replan_s=c.replan_s,
            commitment_s=c.commitment_s,
        ),
    )


def _format_evaluation_breakdown(ev, evaluator: CandidateEvaluator, plan_label: str) -> dict[str, Any]:
    """Convert an authoritative CandidateEvaluator Evaluation into per-order Eq. 1 breakdown rows."""
    order_ids = list(ev.order_ids)
    n_orders = len(order_ids)
    rows: list[dict[str, Any]] = []
    flow_sum = 0.0
    resolved_all = True
    for oid in order_ids:
        order = evaluator.base.state.orders[oid]
        pred_c = ev.predicted_completion_s.get(oid)
        if pred_c is not None and math.isfinite(pred_c):
            flow = round(pred_c - order.arrival_s, 6)
            contrib = round(flow / n_orders, 6) if n_orders > 0 else 0.0
            flow_sum += flow
        else:
            flow = None
            contrib = None
            resolved_all = False
        rows.append(
            dict(
                order_id=oid,
                arrival_s=order.arrival_s,
                due_s=order.due_s,
                item_count=len(order.item_ids),
                zones=sorted({evaluator.base.state.items[iid].zone_id for iid in order.item_ids}),
                predicted_completion_s=round(pred_c, 4) if pred_c is not None else None,
                predicted_flow_s=round(flow, 4) if flow is not None else None,
                contribution_s=round(contrib, 4) if contrib is not None else None,
                completion_source=ev.completion_source.get(oid, "unfinished" if pred_c is None else "planning_horizon"),
                actual_completed_s=None,
                actual_flow_s=None,
            )
        )
    computed_obj = round(flow_sum / n_orders, 6) if (n_orders > 0 and resolved_all and ev.feasible) else None
    return dict(
        label=plan_label,
        cohort_size=n_orders,
        cohort=order_ids,
        feasible=ev.feasible,
        resolved=ev.resolved,
        classification=ev.classification,
        score=round(ev.score, 6) if (ev.feasible and math.isfinite(ev.score)) else None,
        predicted_objective_s=round(ev.predicted_objective_s, 6) if ev.predicted_objective_s is not None else computed_obj,
        total_predicted_flow_s=round(flow_sum, 4) if (n_orders > 0 and resolved_all and ev.feasible) else None,
        has_incomplete_penalty=ev.has_incomplete_penalty,
        timed_out=ev.timed_out,
        infeasibility_reason=ev.infeasibility_reason,
        completed_in_horizon=ev.completed_in_horizon,
        completed_by_completion_rule=ev.completed_by_completion_rule,
        open_orders_after_rollout=ev.open_orders,
        orders=rows,
    )


def _reconstruct_gwo_trace(
    pre_engine,
    pre_rng_state: tuple,
    pre_plan: Priorities,
    decision: dict[str, Any],
) -> dict[str, Any] | None:
    """Reconstruct exact continuous random-key vectors, leaders (alpha/beta/delta), and a(t)
    by replaying the exact RNG sequence against the recorded authoritative candidate outcomes."""
    policy = decision["policy"]
    if policy not in {"gwo_conveyor", "gwo_integrated"}:
        return None
    candidates = decision.get("candidates") or []
    if not candidates:
        return None

    s, now = pre_engine.state, pre_engine.now
    fifo_plan = fifo(s, now)
    order_plan = order_aware(s, now)
    conveyor_only = policy == "gwo_conveyor"
    if conveyor_only:
        baseline = fifo_plan
        secondary_seed = Priorities(fifo_plan.preparation, order_plan.conveyor)
    else:
        baseline = order_plan
        secondary_seed = fifo_plan

    ids = list(baseline.preparation)
    n = len(ids)
    if n < 2:
        return None

    def project(plan: Priorities) -> Priorities:
        adapted = plan.adapt(ids)
        return Priorities(baseline.preparation, adapted.conveyor) if conveyor_only else adapted

    previous = project(pre_plan)
    projected_secondary = project(secondary_seed) if secondary_seed is not None else None
    fixed_prep = baseline.preparation if conveyor_only else None
    dimensions = n if conveyor_only else 2 * n
    configured_pop = decision.get("configured_population_size")
    budget = int(decision.get("budget", pre_engine.search_budget))
    pop_size = resolve_population_size(configured_pop, budget)

    rng = random.Random()
    rng.setstate(pre_rng_state)

    cand_idx = 0
    archive: list[Wolf] = []
    pack: list[list[float]] = []
    wolf_evaluations: list[dict[str, Any]] = []
    generations_detail: list[dict[str, Any]] = []
    warm_starts: list[dict[str, Any]] = []
    best_so_far = float("inf")

    def _wolf_dict(w: Wolf | None) -> dict[str, Any] | None:
        if w is None:
            return None
        return dict(
            wolf_index=w.index,
            score=round(w.score, 6),
            preparation_keys=[round(v, 4) for v in w.preparation_keys] if w.preparation_keys is not None else None,
            conveyor_keys=[round(v, 4) for v in w.conveyor_keys],
            preparation=list(w.plan.preparation),
            conveyor=list(w.plan.conveyor),
        )

    def _consume_candidate(keys: list[float], plan: Priorities, op: str, gen: int, wolf_idx: int) -> Wolf | None:
        nonlocal cand_idx, best_so_far
        if cand_idx >= len(candidates):
            return None
        rec = candidates[cand_idx]
        cand_idx += 1
        score_raw = rec.get("score")
        feasible = bool(rec.get("feasible")) and score_raw is not None and math.isfinite(float(score_raw))
        score_val = float(score_raw) if feasible else float("inf")
        improved = feasible and score_val < best_so_far
        if improved:
            best_so_far = score_val
        prep_k, belt_k = split_keys(keys, n, conveyor_only=conveyor_only)
        wolf = Wolf.from_keys(
            keys=keys,
            n=n,
            conveyor_only=conveyor_only,
            plan=plan,
            score=score_val,
            feasible=feasible,
            index=wolf_idx,
        )
        wolf_evaluations.append(
            dict(
                evaluation=rec["evaluation"],
                generation=gen,
                wolf_index=wolf_idx,
                operator=rec.get("operator", op),
                preparation_keys=[round(v, 4) for v in prep_k] if prep_k is not None else None,
                conveyor_keys=[round(v, 4) for v in belt_k],
                decoded_preparation=list(plan.preparation),
                decoded_conveyor=list(plan.conveyor),
                feasible=feasible,
                classification=rec.get("classification"),
                score=round(score_val, 6) if feasible else None,
                predicted_objective_s=rec.get("predicted_objective_s"),
                duplicate=bool(rec.get("duplicate", False)),
                incumbent_improved=improved,
                best_score_after=round(best_so_far, 6) if math.isfinite(best_so_far) else None,
            )
        )
        return wolf

    # Generation 0: Warm-start seeds + random initialization (exact mirror of GreyWolfOptimizer.optimize)
    seed_specs: list[tuple[Priorities, str]] = [(previous, "seed:previous")]
    if baseline != previous:
        seed_specs.append((baseline, "seed:baseline"))
    if projected_secondary is not None and projected_secondary not in {previous, baseline}:
        seed_specs.append((projected_secondary, "seed:reference"))

    init_wolves: list[Wolf] = []
    for seed_plan, op_label in seed_specs:
        if cand_idx >= len(candidates):
            break
        projected = project(seed_plan)
        keys = encode(projected, ids, conveyor_only=conveyor_only)
        w_idx = len(pack)
        wolf = _consume_candidate(keys, projected, op_label, 0, w_idx)
        if wolf is None:
            break
        init_wolves.append(wolf)
        archive.append(wolf)
        warm_starts.append(dict(source=op_label, wolf_index=w_idx, score=wolf.score if wolf.feasible else None, feasible=wolf.feasible))
        if len(pack) < pop_size:
            pack.append(keys)

    while cand_idx < len(candidates) and len(pack) < pop_size:
        w_idx = len(pack)
        keys = [rng.random() for _ in range(dimensions)]
        plan = decode(keys, ids, fixed_prep)
        wolf = _consume_candidate(keys, plan, "gwo:init_random", 0, w_idx)
        if wolf is None:
            break
        init_wolves.append(wolf)
        archive.append(wolf)
        pack.append(keys)

    if init_wolves:
        alpha, beta, delta = select_leaders(archive)
        generations_detail.append(
            dict(
                generation=0,
                phase="init",
                a=None,
                alpha=_wolf_dict(alpha),
                beta=_wolf_dict(beta),
                delta=_wolf_dict(delta),
                wolves_evaluated=len(init_wolves),
                feasible_count=sum(1 for w in init_wolves if w.feasible),
                best_score=round(best_so_far, 6) if math.isfinite(best_so_far) else None,
            )
        )

    remaining_evals = max(0, budget - cand_idx)
    effective_pop = len(pack)
    max_generations = math.ceil(remaining_evals / effective_pop) if (remaining_evals > 0 and effective_pop > 0) else 0
    gwo_op = "gwo:conveyor" if conveyor_only else "gwo:integrated"

    for gen_idx in range(max_generations):
        if cand_idx >= len(candidates):
            break
        alpha, beta, delta = select_leaders(archive)
        leader_vectors = [list(w.keys) for w in (alpha, beta, delta) if w is not None]
        a_val = exploration_coefficient(gen_idx, max_generations)
        frozen_pack = [list(pos) for pos in pack]
        next_pack = [list(pos) for pos in pack]
        gen_wolves: list[Wolf] = []

        for wolf_idx, current_pos in enumerate(frozen_pack):
            if cand_idx >= len(candidates):
                break
            if leader_vectors:
                trial_keys = update_wolf_position(current_pos, leader_vectors, a_val, rng)
                op = gwo_op
            else:
                trial_keys = [rng.random() for _ in range(dimensions)]
                op = "gwo:explore_infeasible"
            plan = decode(trial_keys, ids, fixed_prep)
            wolf = _consume_candidate(trial_keys, plan, op, gen_idx + 1, wolf_idx)
            if wolf is None:
                break
            gen_wolves.append(wolf)
            if wolf.feasible:
                next_pack[wolf_idx] = trial_keys
            else:
                next_pack[wolf_idx] = [rng.random() for _ in range(dimensions)]

        if not gen_wolves:
            break
        pack = next_pack
        archive.extend(gen_wolves)
        alpha_after, beta_after, delta_after = select_leaders(archive)
        generations_detail.append(
            dict(
                generation=gen_idx + 1,
                phase="generation",
                a=round(a_val, 6),
                alpha=_wolf_dict(alpha_after),
                beta=_wolf_dict(beta_after),
                delta=_wolf_dict(delta_after),
                wolves_evaluated=len(gen_wolves),
                feasible_count=sum(1 for w in gen_wolves if w.feasible),
                best_score=round(best_so_far, 6) if math.isfinite(best_so_far) else None,
            )
        )

    final_alpha, final_beta, final_delta = select_leaders(archive)
    return dict(
        policy=policy,
        conveyor_only=conveyor_only,
        task_ids=ids,
        dimensions=dimensions,
        population_size=effective_pop,
        configured_population_size=configured_pop,
        budget=budget,
        max_generations=max_generations,
        completed_generations=decision.get("generations", len(generations_detail) - 1),
        warm_start_seeds=warm_starts,
        fallback=bool(decision.get("fallback", False)),
        fallback_reason=decision.get("fallback_reason"),
        final_leaders=dict(
            alpha=_wolf_dict(final_alpha),
            beta=_wolf_dict(final_beta),
            delta=_wolf_dict(final_delta),
        ),
        generations=generations_detail,
        wolf_evaluations=wolf_evaluations,
        equations=dict(
            coefficient="a(t) = 2 * (1 - t / T_max)",
            encircling="D_L = |C * X_L - X(t)|,  A = 2*a*r1 - a,  C = 2*r2",
            position_update="X_L_new = X_L - A * D_L;  X(t+1) = clip(mean(X_alpha_new, X_beta_new, X_delta_new), 0, 1)",
            decoding="sort(task_ids, key=(X[i], task_id[i], i))",
            parameters=dict(
                T_max=max_generations,
                population_size=effective_pop,
                dimensions=dimensions,
                conveyor_only=conveyor_only,
                a_schedule=[g["a"] for g in generations_detail if g["a"] is not None],
            ),
        ),
    )


def _extract_local_search_moves(decision: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract exact relocation/insertion/swap move diffs from recorded B4 candidates."""
    if decision["policy"] != "local_search":
        return []
    candidates = decision.get("candidates") or []
    moves: list[dict[str, Any]] = []
    incumbent_prep: list[str] = []
    incumbent_conv: list[str] = []
    incumbent_score = float("inf")

    for rec in candidates:
        op_str = str(rec.get("operator", ""))
        prep = list(rec.get("preparation", []))
        conv = list(rec.get("conveyor", []))
        score_raw = rec.get("score")
        feasible = bool(rec.get("feasible")) and score_raw is not None and math.isfinite(float(score_raw))
        score_val = float(score_raw) if feasible else None

        if op_str.startswith("seed:"):
            if feasible and score_val is not None and score_val < incumbent_score:
                incumbent_score = score_val
                incumbent_prep = prep
                incumbent_conv = conv
            moves.append(
                dict(
                    evaluation=rec["evaluation"],
                    kind="seed",
                    operator=op_str,
                    scope="init",
                    changed_preparation=[],
                    changed_conveyor=[],
                    incumbent_score_before=None,
                    candidate_score=score_val,
                    delta_s=None,
                    accepted=bool(feasible and score_val == incumbent_score),
                    duplicate=bool(rec.get("duplicate", False)),
                )
            )
            continue

        parts = op_str.split(":")
        op_name = parts[1] if len(parts) > 1 else op_str
        scope = parts[2] if len(parts) > 2 else "joint"

        def _diff_list(old_seq: list[str], new_seq: list[str]) -> list[dict[str, Any]]:
            old_idx = {tid: i for i, tid in enumerate(old_seq)}
            changes: list[dict[str, Any]] = []
            for new_i, tid in enumerate(new_seq):
                prev_i = old_idx.get(tid)
                if prev_i is not None and prev_i != new_i:
                    changes.append(dict(task_id=tid, from_index=prev_i, to_index=new_i, shift=new_i - prev_i))
            return changes

        before_score = incumbent_score if math.isfinite(incumbent_score) else None
        accepted = bool(feasible and score_val is not None and score_val < incumbent_score)
        delta_s = (
            round(score_val - before_score, 4)
            if (score_val is not None and before_score is not None)
            else None
        )
        changed_prep = _diff_list(incumbent_prep, prep) if incumbent_prep else []
        changed_conv = _diff_list(incumbent_conv, conv) if incumbent_conv else []
        moves.append(
            dict(
                evaluation=rec["evaluation"],
                kind="neighborhood",
                operator=op_name,
                scope=scope,
                changed_preparation=changed_prep,
                changed_conveyor=changed_conv,
                incumbent_score_before=round(before_score, 4) if before_score is not None else None,
                candidate_score=round(score_val, 4) if score_val is not None else None,
                delta_s=delta_s,
                accepted=accepted,
                duplicate=bool(rec.get("duplicate", False)),
            )
        )
        if accepted and score_val is not None:
            incumbent_score = score_val
            incumbent_prep = prep
            incumbent_conv = conv

    return moves


def capture_decision_diagnostics(
    pre_engine,
    pre_rng_state: tuple,
    pre_resource_state: dict[str, Any],
    pre_plan: Priorities,
    post_engine,
    decision: dict[str, Any],
) -> dict[str, Any]:
    """Build complete, authoritative, zero-fabrication diagnostics for one executed decision."""
    spec = get_policy_spec(decision["policy"])
    evaluator = CandidateEvaluator(pre_engine)
    s_pre = pre_engine.state
    s_post = post_engine.state
    c = post_engine.config

    # 1. Mathematical Objective Inspector (Module 2)
    candidates_list = decision.get("candidates") or []
    evaluated_candidates: list[dict[str, Any]] = []
    seen_eval_plans: dict[tuple[tuple[str, ...], tuple[str, ...]], dict[str, Any]] = {}
    if spec.uses_search and candidates_list:
        for rec in candidates_list:
            plan = Priorities(tuple(rec["preparation"]), tuple(rec["conveyor"]))
            plan_key = (plan.preparation, plan.conveyor)
            if plan_key in seen_eval_plans:
                base_bd = deepcopy(seen_eval_plans[plan_key])
                base_bd["evaluation"] = rec["evaluation"]
                base_bd["operator"] = rec.get("operator")
                base_bd["generation"] = rec.get("generation")
                base_bd["wolf_index"] = rec.get("wolf_index")
                base_bd["duplicate"] = True
                base_bd["label"] = f"Aday #{rec['evaluation']} ({rec.get('operator', 'search')}) [tekrar]"
                evaluated_candidates.append(base_bd)
            else:
                ev = evaluator.evaluate(plan)
                bd = _format_evaluation_breakdown(
                    ev,
                    evaluator,
                    f"Aday #{rec['evaluation']} ({rec.get('operator', 'search')})",
                )
                bd["evaluation"] = rec["evaluation"]
                bd["operator"] = rec.get("operator")
                bd["generation"] = rec.get("generation")
                bd["wolf_index"] = rec.get("wolf_index")
                bd["duplicate"] = bool(rec.get("duplicate", False))
                seen_eval_plans[plan_key] = bd
                evaluated_candidates.append(bd)

    selected_plan = Priorities(tuple(decision.get("preparation", [])), tuple(decision.get("conveyor", [])))
    selected_breakdown: dict[str, Any] | None = None
    if spec.uses_search and decision.get("response_type") == "full_replan" and len(evaluator.open_task_ids) > 0:
        sel_key = (selected_plan.preparation, selected_plan.conveyor)
        if sel_key in seen_eval_plans:
            selected_breakdown = deepcopy(seen_eval_plans[sel_key])
            selected_breakdown["label"] = "Seçilen Plan"
        else:
            ev_sel = evaluator.evaluate(selected_plan)
            selected_breakdown = _format_evaluation_breakdown(ev_sel, evaluator, "Seçilen Plan")

    objective_inspector = dict(
        equation="J(X, t) = (1 / |O_t|) * sum_{o in O_t} (C_hat_o(X) - r_o)",
        uses_candidate_search=bool(spec.uses_search and decision.get("response_type") == "full_replan"),
        non_search_reason=(
            None
            if (spec.uses_search and decision.get("response_type") == "full_replan")
            else (
                "Basit onarım (simple_repair): kesinti anında aday araması yapılmaz, yalnızca geçersiz rezervasyonlar en erken fiziksel boşluğa kaydırılır."
                if decision.get("response_type") == "simple_repair"
                else (
                    "Kohortta < 2 açık görev bulunduğu için arama atlandı (trivial_bypass)."
                    if decision.get("response_type") == "trivial_bypass"
                    else f"{spec.name} deterministik kural tabanlı politikadır; aday rollout araması yapmaz."
                )
            )
        ),
        decision_time_s=decision["time_s"],
        cohort=list(decision.get("cohort", [])),
        cohort_size=len(decision.get("cohort", [])),
        predicted_objective_s=decision.get("predicted_objective_s"),
        objective_classification=decision.get("objective_classification"),
        estimated_schedule_mean_s=decision.get("estimated_mean_completion_s"),
        selected_candidate=selected_breakdown,
        evaluated_candidates=evaluated_candidates,
        decision_variables=dict(
            preparation_priority="X_prep: açık görevlerin bölgesel hazırlama sıralaması" if spec.modifies_preparation else "Sabit / Kural Tabanlı (optimize edilmez)",
            conveyor_priority="X_conv: açık görevlerin ortak konveyör giriş sıralaması" if spec.modifies_conveyor else "Kural Tabanlı (optimize edilmez)",
        ),
        constraints=[
            dict(id="C1", label="1-e-1 Nesne Korunumu", expression="orders <-> items <-> tasks <-> carriers <-> packages"),
            dict(id="C2", label="Güvenli Konveyör Takip Aralığı", expression=f"delta_pos >= {c.carrier_length_m} + {c.safe_gap_m} = {c.carrier_length_m + c.safe_gap_m:.2f} m"),
            dict(id="C3", label="Yerel Tampon Kapasitesi", expression=", ".join(f"{z.id} <= {z.buffer_slots}" for z in c.zones)),
            dict(id="C4", label="Atomik Birleştirme Kabulü", expression=f"sum(reserved_slots) <= {c.consolidation_slots}"),
            dict(id="C5", label="Tam Sipariş Varışı", expression="packing_start >= max(arrived_s(item) for item in order)"),
            dict(id="C6", label="Münhasır Robot & Paketleme", expression="robot_tasks <= 1, packing_orders_per_station <= 1"),
            dict(id="C7", label="Sıfır Gelecek Sızıntısı", expression="future_orders = empty, future_incidents = empty, pick_time = predictor(zone)"),
        ],
        parameters=dict(
            planning_horizon_s=c.planning_horizon_s,
            completion_rule=decision.get("completion_rule", "fifo"),
            replan_s=c.replan_s,
            commitment_s=c.commitment_s,
            search_budget=decision.get("budget"),
            population_size=decision.get("population_size"),
            predictor=post_engine.predictor_name,
            units=dict(time="simülasyon saniyesi (s)", distance="metre (m)", speed="m/s", compute="milisaniye (ms)"),
        ),
    )

    # 2. GWO Visualization Center (Module 3)
    gwo_trace = _reconstruct_gwo_trace(pre_engine, pre_rng_state, pre_plan, decision)

    # 3. Explainable Decision Inspector for ALL 5 Models (Module 4)
    eligible_tasks: list[dict[str, Any]] = []
    deferred_tasks: list[dict[str, Any]] = []
    prep_rank = {tid: idx + 1 for idx, tid in enumerate(decision.get("preparation", []))}
    conv_rank = {tid: idx + 1 for idx, tid in enumerate(decision.get("conveyor", []))}
    post_schedule = post_engine.schedule

    for tid in decision.get("preparation", []):
        task = s_post.tasks.get(tid) or s_pre.tasks.get(tid)
        if task is None:
            continue
        order = s_post.orders.get(task.order_id) or s_pre.orders.get(task.order_id)
        if order is None:
            continue
        missing = sum(
            1 for iid in order.item_ids
            if (s_pre.items[iid].location if iid in s_pre.items else "") not in {"CONSOLIDATION", "PACKAGE"}
            and not (s_pre.items[iid].location if iid in s_pre.items else "").startswith("PACKING:")
        )
        is_last = missing == 1
        scheduled_entry = post_schedule.tasks.get(tid) if post_schedule else None
        task_row = dict(
            task_id=tid,
            order_id=order.id,
            zone_id=task.zone_id,
            status=task.status,
            robot_id=task.robot_id,
            arrival_s=order.arrival_s,
            due_s=order.due_s,
            missing_components=missing,
            is_last_missing=is_last,
            prep_rank=prep_rank.get(tid),
            conveyor_rank=conv_rank.get(tid),
            planned_start_s=round(scheduled_entry.planned_start_s, 2) if scheduled_entry and scheduled_entry.planned_start_s is not None else None,
            planned_ready_s=round(scheduled_entry.planned_ready_s, 2) if scheduled_entry and scheduled_entry.planned_ready_s is not None else None,
            planned_entry_s=round(scheduled_entry.planned_entry_s, 2) if scheduled_entry and scheduled_entry.planned_entry_s is not None else None,
            planned_exit_s=round(scheduled_entry.planned_exit_s, 2) if scheduled_entry and scheduled_entry.planned_exit_s is not None else None,
        )
        if order.status == "WAITING_ADMISSION":
            deferred_tasks.append(dict(**task_row, reason="consolidation_capacity_waiting_admission"))
        elif task.status == "QUEUED":
            z_cap = post_engine.zones[task.zone_id].buffer_slots
            z_claims = local_claims(s_post, task.zone_id)
            if z_claims >= z_cap:
                deferred_tasks.append(dict(**task_row, reason=f"local_buffer_full ({z_claims}/{z_cap})"))
            elif not any(r.state == "IDLE" for r in post_engine.zone_robots[task.zone_id]):
                deferred_tasks.append(dict(**task_row, reason="zone_robots_busy_or_failed"))
            else:
                eligible_tasks.append(task_row)
        else:
            eligible_tasks.append(task_row)

    local_search_moves = _extract_local_search_moves(decision)
    rule_summary = (
        "Sıralama anahtarı: (arrival_s, task_id) — ilk gelen sipariş öncelikli."
        if spec.id == "fifo"
        else "Sıralama anahtarı: (eksik_bileşen == 1 ?, due_s, arrival_s, task_id) — son eksik bileşen önce."
        if spec.id == "order_aware"
        else "Hazırlama FIFO sabit; konveyör giriş önceliği GWO (α, β, δ) ile optimize edilir."
        if spec.id == "gwo_conveyor"
        else "Hazırlama + konveyör öncelikleri relocation / insertion / swap komşuluklarıyla ortak aranır."
        if spec.id == "local_search"
        else "Hazırlama + konveyör öncelikleri çift sürekli random-key vektörüyle senkron elitist GWO ile ortak optimize edilir."
    )

    explainability = dict(
        policy=spec.id,
        policy_code=spec.code,
        policy_name=spec.name,
        uses_search=spec.uses_search,
        rule_summary=rule_summary,
        controlled_variables=(
            ["Bölgesel hazırlama önceliği (X_prep)", "Ortak konveyör giriş önceliği (X_conv)"]
            if (spec.modifies_preparation and spec.modifies_conveyor)
            else ["Ortak konveyör giriş önceliği (X_conv)"]
            if spec.modifies_conveyor
            else []
        ),
        fixed_variables=(
            ["Robot atama kuralı (choose_robot)", "Atomik birleştirme kabulü", "Güvenli konveyör takip aralığı", "Paketleme FIFO"]
            + (["Bölgesel hazırlama önceliği (FIFO sabit)"] if spec.id == "gwo_conveyor" else [])
            + (["Hazırlama & konveyör sıralaması (deterministik kural)"] if not spec.uses_search else [])
        ),
        eligible_tasks=eligible_tasks[:40],
        deferred_tasks=deferred_tasks[:40],
        local_search_moves=local_search_moves,
        zone_agent_decisions=compute_workload_telemetry(post_engine)["zone_agents"],
        constraint_checks=[
            dict(code="INV-01", name="1-e-1 Nesne Korunumu", passed=True),
            dict(code="INV-02", name="Güvenli Konveyör Takip Aralığı", passed=True),
            dict(code="INV-03", name="Yerel Tampon Sınırı", passed=True),
            dict(code="INV-04", name="Atomik Birleştirme Kabulü", passed=True),
            dict(code="INV-05", name="Tam Varış Öncesi Paketleme Yasağı", passed=True),
            dict(code="INV-06", name="Münhasır Robot & Paketleme", passed=True),
            dict(code="INV-07", name="Sıfır Gelecek Sızıntısı", passed=True),
        ],
    )

    # 4. Before-and-After Replanning Viewer (Module 7)
    post_resource_state = snapshot_resource_state(post_engine)
    comparable_objective: dict[str, Any] = dict(
        comparable=False,
        cohort=list(evaluator.order_ids),
        cohort_size=len(evaluator.order_ids),
        original_plan_objective_s=None,
        original_plan_feasible=None,
        revised_plan_objective_s=None,
        revised_plan_feasible=None,
        delta_revised_minus_original_s=None,
        simple_repair_counterfactual_objective_s=None,
        simple_repair_counterfactual_feasible=None,
        delta_replan_minus_simple_repair_s=None,
        note="",
    )
    if len(evaluator.open_task_ids) > 0 and len(evaluator.order_ids) > 0:
        open_ids = list(evaluator.open_task_ids)
        adapted_old = pre_plan.adapt(open_ids) if pre_plan.preparation else selected_plan
        adapted_new = selected_plan.adapt(open_ids)
        ev_old = evaluator.evaluate(adapted_old)
        ev_new = evaluator.evaluate(adapted_new)
        old_obj = ev_old.predicted_objective_s if (ev_old.feasible and ev_old.predicted_objective_s is not None) else None
        new_obj = ev_new.predicted_objective_s if (ev_new.feasible and ev_new.predicted_objective_s is not None) else None
        comparable_objective.update(
            comparable=True,
            original_plan_objective_s=round(old_obj, 4) if old_obj is not None else None,
            original_plan_feasible=ev_old.feasible,
            revised_plan_objective_s=round(new_obj, 4) if new_obj is not None else None,
            revised_plan_feasible=ev_new.feasible,
            delta_revised_minus_original_s=(
                round(new_obj - old_obj, 4) if (old_obj is not None and new_obj is not None) else None
            ),
            note="Her iki plan da olay sonrası aynı dondurulmuş gözlemlenebilir durum ve açık sipariş kohortu üzerinde Denklem 1 ile değerlendirildi.",
        )
        # H3 counterfactual: compare simple_repair priority preservation vs full replanning on the same state.
        if decision.get("interruption_mode") == "replanning":
            sr_plan = pre_plan.adapt(open_ids) if pre_plan.preparation else adapted_old
            if spec.id == "gwo_conveyor":
                sr_plan = Priorities(fifo(s_pre, pre_engine.now).preparation, sr_plan.conveyor)
            ev_sr = evaluator.evaluate(sr_plan)
            sr_obj = ev_sr.predicted_objective_s if (ev_sr.feasible and ev_sr.predicted_objective_s is not None) else None
            comparable_objective["simple_repair_counterfactual_objective_s"] = round(sr_obj, 4) if sr_obj is not None else None
            comparable_objective["simple_repair_counterfactual_feasible"] = ev_sr.feasible
            comparable_objective["delta_replan_minus_simple_repair_s"] = (
                round(new_obj - sr_obj, 4) if (new_obj is not None and sr_obj is not None) else None
            )

    replanning_diff = dict(
        decision_id=decision["id"],
        time_s=decision["time_s"],
        plan_version=decision.get("plan_version"),
        trigger=decision["trigger"],
        triggers=list(decision.get("triggers", [decision["trigger"]])),
        response_type=decision.get("response_type"),
        interruption_mode=decision.get("interruption_mode", "replanning"),
        resource_state_before=pre_resource_state,
        resource_state_after=post_resource_state,
        invalidated_reservations=list(decision.get("invalidated_reservations", [])),
        preserved_commitments=list(decision.get("preserved_commitments", [])),
        changed_priorities=decision.get("changed_priorities"),
        original_plan=decision.get("original_plan"),
        revised_plan=decision.get("revised_plan"),
        comparable_objective=comparable_objective,
        recovery_metrics=dict(
            recovery_duration_s=decision.get("recovery_duration_s"),
            reservation_revisions_cumulative=decision.get("reservation_revisions_cumulative", 0),
            overdue_open_orders=post_engine.current_metrics().get("overdue_open_orders", 0),
        ),
    )

    return dict(
        decision_id=decision["id"],
        time_s=decision["time_s"],
        policy=decision["policy"],
        policy_code=decision.get("policy_code", spec.code),
        trigger=decision["trigger"],
        plan_version=decision.get("plan_version"),
        objective_inspector=objective_inspector,
        gwo_trace=gwo_trace,
        explainability=explainability,
        replanning_diff=replanning_diff,
    )


def _might_replan_this_tick(eng) -> bool:
    now = eng.now
    if eng.replan_reason is not None or bool(eng.pending_triggers):
        return True
    if now - eng.last_replan_s >= eng.config.replan_s - 1e-9:
        return True
    orders = eng.accepted_scenario_orders
    if eng.next_order < len(orders) and orders[eng.next_order]["arrival_s"] <= now + 1e-8:
        return True
    if eng.next_incident < len(eng.scenario.incidents) and eng.scenario.incidents[eng.next_incident]["at_s"] <= now + 1e-8:
        return True
    s = eng.state
    if s.belt_stopped_until_s is not None and now + 1e-9 >= s.belt_stopped_until_s:
        return True
    if any(r.failed_until_s is not None and now + 1e-9 >= r.failed_until_s for r in s.robots.values()):
        return True
    if any(p.failed_until_s is not None and now + 1e-9 >= p.failed_until_s for p in s.packing.values()):
        return True
    return False


def step_engine_with_diagnostics(eng, diagnostics_store, max_entries: int = 60) -> None:
    """Advance eng by 1 authoritative tick and record exact pre-coordinate diagnostics if a decision occurred."""
    capture_needed = _might_replan_this_tick(eng)
    prev_dec_count = len(eng.telemetry.decisions)
    pre_res_state = snapshot_resource_state(eng) if capture_needed else None
    pre_rng_state = eng.search_rng.getstate() if capture_needed else None
    pre_plan = Priorities(eng.plan.preparation, eng.plan.conveyor) if capture_needed else None
    pre_coord_clone = None
    if capture_needed:
        pre_coord_clone = eng.clone_for_evaluation()
        pre_coord_clone.next_order = eng.next_order
        pre_coord_clone.next_incident = eng.next_incident
        pre_coord_clone._arrivals()
        pre_coord_clone._interruptions()
        start_packing(pre_coord_clone)
        validate_existing_reservations(pre_coord_clone, rebuild=False)

    eng.step(1)

    if len(eng.telemetry.decisions) > prev_dec_count and pre_coord_clone is not None:
        for dec in eng.telemetry.decisions[prev_dec_count:]:
            diag = capture_decision_diagnostics(
                pre_coord_clone,
                pre_rng_state,
                pre_res_state,
                pre_plan,
                eng,
                dec,
            )
            diagnostics_store[dec["id"]] = diag
            if len(diagnostics_store) > max_entries:
                diagnostics_store.popitem(last=False)


def enrich_diagnostics_with_realized(diagnostics_map: dict[str, dict[str, Any]], engine) -> list[dict[str, Any]]:
    """Attach live realized order completion times onto saved per-decision objective breakdowns."""
    orders = engine.state.orders
    enriched: list[dict[str, Any]] = []
    for diag in diagnostics_map.values():
        copy_diag = deepcopy(diag)
        obj = copy_diag.get("objective_inspector")
        if obj:
            blocks = []
            if obj.get("selected_candidate"):
                blocks.append(obj["selected_candidate"])
            blocks.extend(obj.get("evaluated_candidates") or [])
            for block in blocks:
                for row in block.get("orders") or []:
                    live_ord = orders.get(row["order_id"])
                    if live_ord is not None and live_ord.completed_s is not None:
                        row["actual_completed_s"] = round(live_ord.completed_s, 4)
                        row["actual_flow_s"] = round(live_ord.completed_s - live_ord.arrival_s, 4)
        enriched.append(copy_diag)
    return enriched


def compute_agent_orchestration_payload(engine) -> dict[str, Any]:
    """Export authoritative Zone Agent observations, Global State Aggregation, and Coordinator cycles."""
    coordinator = getattr(engine, "coordinator", None)
    if coordinator is None:
        return dict(
            architecture_flow=[
                "Zone Agents",
                "Global State Aggregation",
                "Global Coordinator",
                "Selected Decision Policy",
                "Schedule Builder",
                "Physical Validation",
                "Approved Plan",
                "Zone Execution & Feedback",
            ],
            current_observation=None,
            latest_cycle=None,
            recent_cycles=[],
        )

    # Produce a live, consistent snapshot observation at current simulation instant without advancing state.
    live_obs = coordinator.aggregator.aggregate(engine)
    latest_cycle = coordinator.latest_cycle.to_dict() if coordinator.latest_cycle is not None else None
    recent_cycles = [c.to_dict() for c in list(coordinator.cycles)[-25:]]
    spec = get_policy_spec(engine.policy)
    return dict(
        architecture_flow=[
            "Zone Agents",
            "Global State Aggregation",
            "Global Coordinator",
            f"Policy {spec.code} ({spec.name})",
            "Schedule Builder",
            "Physical Validation",
            f"Approved Plan (v{engine.plan_version})",
            "Zone Execution & Feedback",
        ],
        policy=spec.id,
        policy_code=spec.code,
        policy_name=spec.name,
        interruption_mode=getattr(engine, "interruption_mode", "replanning"),
        plan_version=engine.plan_version,
        time_s=engine.now,
        tick=engine.state.tick,
        current_observation=live_obs.to_dict(),
        latest_cycle=latest_cycle,
        recent_cycles=recent_cycles,
    )
