"""Authoritative ResearchSnapshot -> Visualization Bridge Snapshot & Delta Mapper.

Consumes `SessionFrame` dicts emitted by `apps/api/app/research/sessions.py` (which come
directly from `packages/warehouse_core/telemetry/snapshot.py`) and produces:
1. Canonical 1-to-1 `BRIDGE_SNAPSHOT` payloads for OpenUSD / Omniverse Kit RTX and
   browser rendering adapters.
2. Compact `BRIDGE_DELTA` payloads containing only changed entities while preserving
   monotonic sequence numbering, session/generation identity, stale-state detection,
   and exact scientific metadata (Equation 1 J(X,t), GWO plan diffs, constraints).

Never mutates simulation state, never invents synthetic telemetry, and never modifies
operational timestamps or RNG streams.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from typing import Any

from .protocol import BRIDGE_SCHEMA_VERSION

# Exact fallback geometry for benchmark_4zone projection matching researchWarehouseAdapter.ts
_ZONE_FALLBACK: dict[str, dict[str, Any]] = {
    "Z1": {
        "display_name": "Zone 1",
        "layout_zone_id": "ZONE_A",
        "color": "#0d9488",
        "bounds": (2.0, 15.0, 90.0, 57.0),
        "induction_id": "IND-A",
        "induction_pt": (2.5, 20.5),
        "merge_pt": (-4.0, 1.05, 20.5),
        "side": "west",
        "aisles_z": (22.0, 34.0, 46.0, 28.0, 40.0, 53.5),
        "start_x": 3.2,
        "pick_x": 74.0,
        "belt_poly": ((-0.8, 20.5), (-4.0, 20.5), (-4.0, 92.5), (-4.0, 124.0), (104.0, 124.0), (104.0, 120.8)),
    },
    "Z2": {
        "display_name": "Zone 2",
        "layout_zone_id": "ZONE_B",
        "color": "#d97706",
        "bounds": (90.0, 15.0, 178.0, 57.0),
        "induction_id": "IND-B",
        "induction_pt": (177.5, 20.5),
        "merge_pt": (184.0, 1.05, 20.5),
        "side": "east",
        "aisles_z": (22.0, 34.0, 46.0, 28.0, 40.0, 53.5),
        "start_x": 175.0,
        "pick_x": 104.0,
        "belt_poly": ((180.8, 20.5), (184.0, 20.5), (184.0, -4.0), (-4.0, -4.0), (-4.0, 124.0), (104.0, 124.0), (104.0, 120.8)),
    },
    "Z3": {
        "display_name": "Zone 3",
        "layout_zone_id": "ZONE_C",
        "color": "#059669",
        "bounds": (2.0, 57.0, 90.0, 99.0),
        "induction_id": "IND-C",
        "induction_pt": (2.5, 92.5),
        "merge_pt": (-4.0, 1.05, 92.5),
        "side": "west",
        "aisles_z": (88.0, 76.0, 64.0, 82.0, 70.0, 94.0),
        "start_x": 3.2,
        "pick_x": 74.0,
        "belt_poly": ((-0.8, 92.5), (-4.0, 92.5), (-4.0, 124.0), (104.0, 124.0), (104.0, 120.8)),
    },
    "Z4": {
        "display_name": "Zone 4",
        "layout_zone_id": "ZONE_D",
        "color": "#7c3aed",
        "bounds": (90.0, 57.0, 178.0, 99.0),
        "induction_id": "IND-D",
        "induction_pt": (177.5, 92.5),
        "merge_pt": (184.0, 1.05, 92.5),
        "side": "east",
        "aisles_z": (88.0, 76.0, 64.0, 82.0, 70.0, 94.0),
        "start_x": 175.0,
        "pick_x": 104.0,
        "belt_poly": ((180.8, 92.5), (184.0, 92.5), (184.0, -4.0), (-4.0, -4.0), (-4.0, 124.0), (104.0, 124.0), (104.0, 120.8)),
    },
}


def _sample_polyline(pts: tuple[tuple[float, float], ...], u_raw: float) -> tuple[float, float, float]:
    u = max(0.0, min(1.0, u_raw))
    segs = []
    total = 0.0
    for i in range(len(pts) - 1):
        ax, az = pts[i]
        bx, bz = pts[i + 1]
        length = math.hypot(bx - ax, bz - az)
        segs.append((ax, az, bx, bz, length, total))
        total += length
    target = u * total
    chosen = segs[-1]
    for seg in segs:
        if target <= seg[5] + seg[4]:
            chosen = seg
            break
    ax, az, bx, bz, length, start = chosen
    t = (target - start) / length if length > 1e-6 else 0.0
    x = ax + (bx - ax) * t
    z = az + (bz - az) * t
    yaw = -math.atan2(bz - az, bx - ax)
    return round(x, 4), round(z, 4), round(yaw, 5)


def _is_large_physical(state: dict[str, Any]) -> bool:
    topo = state.get("topology") or {}
    cfg = state.get("config") or {}
    return topo.get("profile_id") == "large_warehouse_v1" or cfg.get("warehouse_profile") == "large_warehouse_v1"


def _resolve_robot_world(robot: dict[str, Any], state: dict[str, Any], large_auth: bool) -> tuple[list[float], float]:
    if large_auth:
        pos = robot.get("position") or [0.0, 0.0, 0.0]
        return [round(float(pos[0]), 4), round(float(pos[1]), 4), round(float(pos[2]), 4)], round(
            float(robot.get("heading") or 0.0), 5
        )
    zid = robot.get("zone_id", "Z1")
    zmeta = _ZONE_FALLBACK.get(zid, _ZONE_FALLBACK["Z1"])
    cfg_zones = {z["id"]: z for z in state.get("config", {}).get("zones", [])}
    pick_dist = max(0.5, float(cfg_zones.get(zid, {}).get("pick_distance_m", 6.0)))
    progress = max(0.0, min(1.0, float(robot.get("distance_m", 0.0)) / pick_dist))
    lane = min(int(robot.get("lane", 0)), len(zmeta["aisles_z"]) - 1)
    aisle_z = zmeta["aisles_z"][lane]
    x = zmeta["start_x"] + (zmeta["pick_x"] - zmeta["start_x"]) * progress
    moving_in = robot.get("state") in ("MOVING_TO_PICK", "PICKING")
    going_east = moving_in if zmeta["side"] == "west" else not moving_in
    heading = 0.0 if going_east else math.pi
    return [round(x, 4), 0.0, round(aisle_z, 4)], round(heading, 5)


def _resolve_carrier_world(
    carrier: dict[str, Any],
    state: dict[str, Any],
    large_auth: bool,
    local_buf_index: dict[str, int],
) -> tuple[list[float], float]:
    if large_auth and carrier.get("world_position"):
        wp = carrier["world_position"]
        return [round(float(wp[0]), 4), round(float(wp[1]), 4), round(float(wp[2]), 4)], round(
            float(carrier.get("world_yaw") or 0.0), 5
        )
    zid = carrier.get("zone_id", "Z1")
    zmeta = _ZONE_FALLBACK.get(zid, _ZONE_FALLBACK["Z1"])
    cstate = carrier.get("state", "LOCAL_BUFFER")
    if cstate == "LOCAL_BUFFER":
        idx = local_buf_index.get(carrier["id"], 0)
        sign = 1.0 if zmeta["side"] == "west" else -1.0
        ix, iz = zmeta["induction_pt"]
        return [round(ix + sign * (0.4 + idx * 1.15), 4), 1.05, round(iz, 4)], 0.0
    if cstate == "ON_BELT":
        cfg_zones = {z["id"]: z for z in state.get("config", {}).get("zones", [])}
        entry_m = float(cfg_zones.get(zid, {}).get("entry_m", 0.0))
        belt_len = max(1.0, float(state.get("config", {}).get("belt_length_m", 48.0)) - entry_m)
        u = max(0.0, min(1.0, (float(carrier.get("position_m", 0.0)) - entry_m) / belt_len))
        x, z, yaw = _sample_polyline(zmeta["belt_poly"], u)
        return [x, 1.18, z], yaw
    if cstate == "PACKING":
        packing = state.get("packing", [])
        p_idx = next((i for i, p in enumerate(packing) if p.get("order_id") == carrier.get("order_id")), 0)
        px = 104.0 + p_idx * 16.0
        return [round(px, 4), 1.32, 104.0], 0.0
    if cstate == "CONSUMED":
        return [136.0, 0.58, 7.0], 0.0
    # CONSOLIDATION fallback
    slot_coords = (state.get("topology") or {}).get("consolidation_slots_coords") or {}
    slot_id = carrier.get("consolidation_slot_id")
    if slot_id and slot_id in slot_coords:
        pos = slot_coords[slot_id]
        return [round(float(pos[0]), 4), round(float(pos[1]), 4), round(float(pos[2]), 4)], 0.0
    return [44.0, 1.12, 104.0], 0.0


def _compute_objective_j_breakdown(state: dict[str, Any]) -> dict[str, Any]:
    """Compute exact Equation 1 J(X,t) breakdown from authoritative snapshot & decision records."""
    decisions = state.get("decisions") or []
    latest = decisions[-1] if decisions else None
    open_orders = [o for o in state.get("orders", []) if o.get("status") != "COMPLETED"]
    terms = []
    for o in open_orders:
        est = o.get("estimated_completion_s")
        arr = float(o.get("arrival_s", 0.0))
        lead = round(float(est) - arr, 4) if est is not None else None
        terms.append(
            {
                "order_id": o["id"],
                "status": o.get("status"),
                "arrival_s": round(arr, 3),
                "estimated_completion_s": round(float(est), 3) if est is not None else None,
                "predicted_lead_time_s": lead,
                "wait_reason": o.get("wait_reason"),
            }
        )
    valid_leads = [t["predicted_lead_time_s"] for t in terms if t["predicted_lead_time_s"] is not None]
    computed_open_mean = round(sum(valid_leads) / len(valid_leads), 4) if valid_leads else None
    decision_j = latest.get("predicted_objective_s") if latest else None
    if decision_j is None and latest is not None:
        decision_j = latest.get("score")
    return {
        "formula": "J(X,t) = sum(C_hat_o(X) - a_o) / |O_open(t)|",
        "time_s": float(state.get("time_s", 0.0)),
        "open_order_count": len(open_orders),
        "decision_id": latest.get("id") if latest else None,
        "plan_version": latest.get("plan_version") if latest else None,
        "policy": state.get("policy"),
        "policy_code": state.get("policy_code"),
        "predicted_objective_s": round(float(decision_j), 4) if isinstance(decision_j, (int, float)) else None,
        "open_orders_estimated_mean_s": computed_open_mean,
        "objective_classification": latest.get("objective_classification") if latest else None,
        "order_terms": terms[:32],
    }


def _extract_gwo_plan_diff(state: dict[str, Any]) -> dict[str, Any]:
    """Extract real previous-vs-current plan comparison & GWO convergence from latest decision."""
    decisions = state.get("decisions") or []
    latest = decisions[-1] if decisions else None
    if not latest:
        return {
            "available": False,
            "decision_id": None,
            "plan_version": None,
            "policy_code": state.get("policy_code"),
            "trigger": None,
            "response_type": None,
            "original_plan": {"preparation": [], "conveyor": []},
            "revised_plan": {"preparation": [], "conveyor": []},
            "changed_priorities": None,
            "preserved_commitments_count": 0,
            "invalidated_reservations_count": 0,
            "convergence": [],
            "explanation": None,
        }
    return {
        "available": True,
        "decision_id": latest.get("id"),
        "time_s": latest.get("time_s"),
        "plan_version": latest.get("plan_version"),
        "policy": latest.get("policy"),
        "policy_code": latest.get("policy_code") or state.get("policy_code"),
        "trigger": latest.get("trigger"),
        "triggers": latest.get("triggers") or ([latest["trigger"]] if latest.get("trigger") else []),
        "response_type": latest.get("response_type"),
        "evaluations": latest.get("evaluations"),
        "compute_ms": latest.get("compute_ms"),
        "original_plan": latest.get("original_plan") or {"preparation": [], "conveyor": []},
        "revised_plan": latest.get("revised_plan") or {
            "preparation": latest.get("preparation", []),
            "conveyor": latest.get("conveyor", []),
        },
        "changed_priorities": latest.get("changed_priorities"),
        "preserved_commitments_count": len(latest.get("preserved_commitments") or []),
        "invalidated_reservations_count": len(latest.get("invalidated_reservations") or []),
        "convergence": (latest.get("convergence") or [])[-16:],
        "explanation": latest.get("explanation"),
    }


def build_bridge_snapshot(frame: dict[str, Any], sequence: int) -> dict[str, Any]:
    """Map an authoritative SessionFrame to a canonical BRIDGE_SNAPSHOT message."""
    state = frame["state"]
    large_auth = _is_large_physical(state)
    topo = state.get("topology") or {}
    cfg = state.get("config") or {}
    now = float(state.get("time_s", 0.0))

    items_by_id = {item["id"]: item for item in state.get("items", [])}
    tasks_by_id = {task["id"]: task for task in state.get("tasks", [])}
    carrying_by_robot: dict[str, str] = {}
    for item in state.get("items", []):
        loc = item.get("location", "")
        if loc not in ("SHELF", "CONSOLIDATION", "PACKAGE") and not str(loc).startswith("PACKING:"):
            carrying_by_robot[str(loc)] = item["id"]

    # Local buffer ordering index for benchmark_4zone projection
    buf_per_zone: dict[str, int] = {}
    local_buf_index: dict[str, int] = {}
    for c in state.get("carriers", []):
        if c.get("state") == "LOCAL_BUFFER":
            z = c.get("zone_id", "Z1")
            local_buf_index[c["id"]] = buf_per_zone.get(z, 0)
            buf_per_zone[z] = buf_per_zone.get(z, 0) + 1

    robots: dict[str, dict[str, Any]] = {}
    task_links: list[dict[str, Any]] = []
    failed_robots: list[str] = []
    for r in state.get("robots", []):
        pos, heading = _resolve_robot_world(r, state, large_auth)
        rid = r["id"]
        tid = r.get("task_id")
        task = tasks_by_id.get(tid) if tid else None
        carried_item_id = carrying_by_robot.get(rid)
        if r.get("state") == "FAILED":
            failed_robots.append(rid)
        robots[rid] = {
            "id": rid,
            "usd_prim": f"/World/Actors/Robots/{rid.replace(':', '_')}",
            "zone_id": r.get("zone_id"),
            "lane": r.get("lane"),
            "state": r.get("state"),
            "position": pos,
            "heading": heading,
            "task_id": tid,
            "order_id": task.get("order_id") if task else None,
            "item_id": carried_item_id or (task.get("item_id") if task else None),
            "carrying": carried_item_id is not None,
            "charger_id": r.get("charger_id"),
            "waiting_for_charger": bool(r.get("waiting_for_charger", False)),
            "failed_until_s": r.get("failed_until_s"),
            "jobs_since_charge": r.get("jobs_since_charge", 0),
        }
        if task is not None:
            item = items_by_id.get(task["item_id"])
            shelf_pt = item.get("shelf_position") if item else None
            zinfo = (topo.get("zones") or {}).get(r.get("zone_id"))
            ind_pt = zinfo.get("induction_access_point") if zinfo else _ZONE_FALLBACK.get(r.get("zone_id", "Z1"), _ZONE_FALLBACK["Z1"])["induction_pt"]
            task_links.append(
                {
                    "robot_id": rid,
                    "task_id": tid,
                    "order_id": task.get("order_id"),
                    "zone_id": r.get("zone_id"),
                    "robot_pos": pos,
                    "shelf_pos": [float(shelf_pt[0]), 1.2, float(shelf_pt[1])] if shelf_pt else None,
                    "induction_pos": [float(ind_pt[0]), 1.05, float(ind_pt[1])] if ind_pt else None,
                    "rack_id": task.get("rack_id"),
                }
            )

    carriers: dict[str, dict[str, Any]] = {}
    safe_headway_m = float(cfg.get("carrier_length_m", 1.2)) + float(cfg.get("safe_gap_m", 0.8))
    safe_distance_indicators: list[dict[str, Any]] = []
    for c in state.get("carriers", []):
        if c.get("state") == "CONSUMED":
            continue
        pos, yaw = _resolve_carrier_world(c, state, large_auth, local_buf_index)
        cid = c["id"]
        carriers[cid] = {
            "id": cid,
            "usd_prim": f"/World/Actors/Carriers/{cid.replace(':', '_')}",
            "item_id": c.get("item_id"),
            "order_id": c.get("order_id"),
            "zone_id": c.get("zone_id"),
            "task_id": c.get("task_id"),
            "state": c.get("state"),
            "position_m": round(float(c.get("position_m", 0.0)), 4),
            "position": pos,
            "yaw": yaw,
            "segment_id": c.get("segment_id"),
            "buffer_slot_idx": c.get("buffer_slot_idx"),
            "consolidation_slot_id": c.get("consolidation_slot_id"),
        }
        if c.get("state") == "ON_BELT":
            safe_distance_indicators.append(
                {
                    "carrier_id": cid,
                    "order_id": c.get("order_id"),
                    "position": pos,
                    "yaw": yaw,
                    "headway_m": round(safe_headway_m, 3),
                }
            )

    packages: dict[str, dict[str, Any]] = {}
    for idx, pkg in enumerate(state.get("packages", [])):
        pid = pkg["id"]
        wp = pkg.get("world_position")
        if wp:
            pos = [round(float(wp[0]), 4), round(float(wp[1]), 4), round(float(wp[2]), 4)]
        else:
            pos = [round(104.0 + (idx % 8) * 3.0, 4), round(0.58 + (idx // 8) * 0.92, 4), 7.0]
        packages[pid] = {
            "id": pid,
            "usd_prim": f"/World/Actors/Packages/{pid.replace(':', '_')}",
            "order_id": pkg.get("order_id"),
            "item_ids": pkg.get("item_ids", []),
            "completed_s": pkg.get("completed_s"),
            "dock_id": pkg.get("dock_id"),
            "position": pos,
        }

    packing: dict[str, dict[str, Any]] = {}
    failed_packing: list[str] = []
    for idx, p in enumerate(state.get("packing", [])):
        pid = p["id"]
        wp = p.get("world_position")
        pos = [round(float(wp[0]), 4), round(float(wp[1]), 4), round(float(wp[2]), 4)] if wp else [104.0 + idx * 16.0, 0.0, 104.0]
        if p.get("failed_until_s") is not None:
            failed_packing.append(pid)
        packing[pid] = {
            "id": pid,
            "physical_id": p.get("physical_id") or f"PACK-{idx + 1:02d}",
            "usd_prim": f"/World/Facility/Packing/{pid}",
            "position": pos,
            "order_id": p.get("order_id"),
            "item_ids": p.get("item_ids", []),
            "remaining_s": round(float(p.get("remaining_s", 0.0)), 3),
            "failed_until_s": p.get("failed_until_s"),
            "busy": p.get("order_id") is not None,
        }

    zones: dict[str, dict[str, Any]] = {}
    zone_heatmaps: list[dict[str, Any]] = []
    saturated_buffers: list[str] = []
    for z in state.get("zones", []):
        zid = z["id"]
        zmeta = _ZONE_FALLBACK.get(zid, _ZONE_FALLBACK["Z1"])
        bounds = z.get("bounds") or list(zmeta["bounds"])
        z_robots = [r for r in robots.values() if r["zone_id"] == zid]
        active_r = sum(1 for r in z_robots if r["state"] not in ("IDLE", "FAILED", "CHARGING"))
        failed_r = sum(1 for r in z_robots if r["state"] == "FAILED")
        buf_slots = max(1, int(z.get("buffer_slots", 1)))
        claims = int(z.get("local_claims", 0))
        buf_ratio = round(claims / buf_slots, 4)
        rob_ratio = round(active_r / max(1, len(z_robots)), 4)
        intensity = round(min(1.0, max(buf_ratio, rob_ratio, 0.95 if failed_r > 0 else 0.0)), 4)
        saturated = claims >= buf_slots
        if saturated:
            saturated_buffers.append(zid)
        zones[zid] = {
            "id": zid,
            "display_name": z.get("display_name") or zmeta["display_name"],
            "layout_zone_id": z.get("layout_zone_id") or zmeta["layout_zone_id"],
            "bounds": bounds,
            "queued": int(z.get("queued", 0)),
            "local_claims": claims,
            "buffer_occupancy": int(z.get("buffer_occupancy", 0)),
            "buffer_slots": buf_slots,
            "buffer_saturation": buf_ratio,
            "active_robots": active_r,
            "total_robots": len(z_robots),
            "failed_robots": failed_r,
            "workload_intensity": intensity,
            "saturated": saturated,
        }
        zone_heatmaps.append(
            {
                "zone_id": zid,
                "bounds": bounds,
                "intensity": intensity,
                "buffer_saturation": buf_ratio,
                "robot_utilization": rob_ratio,
                "failed_robots": failed_r,
            }
        )

    consolidation = state.get("consolidation") or {}
    cons_cap = max(1, int(consolidation.get("capacity_slots", 1)))
    cons_res = int(consolidation.get("reserved_slots", 0))
    cons_ratio = round(cons_res / cons_cap, 4)

    belt = state.get("belt") or {"stopped": False, "restore_at_s": None}
    future_reservations = [
        {
            "task_id": res["task_id"],
            "order_id": res["order_id"],
            "zone_id": res["zone_id"],
            "entry_s": res["entry_s"],
            "exit_s": res["exit_s"],
            "committed": bool(res.get("committed", False)),
            "status": res.get("status", "PLANNED"),
            "merge_point": list(
                ((topo.get("zones") or {}).get(res["zone_id"]) or {}).get("merge_point")
                or _ZONE_FALLBACK.get(res["zone_id"], _ZONE_FALLBACK["Z1"])["merge_pt"]
            ),
        }
        for res in state.get("reservations", [])
        if float(res.get("entry_s", -1.0)) >= now
    ][:24]

    packing_queue_orders = [o["id"] for o in state.get("orders", []) if o.get("status") == "WAITING_PACKING"]
    waiting_admission_orders = [o["id"] for o in state.get("orders", []) if o.get("status") == "WAITING_ADMISSION"]
    backpressure_active = bool(
        belt.get("stopped")
        or saturated_buffers
        or cons_res >= cons_cap
        or len(waiting_admission_orders) > 0
        or len(packing_queue_orders) > 0
    )

    objective_j = _compute_objective_j_breakdown(state)
    gwo_diff = _extract_gwo_plan_diff(state)
    schedule = state.get("schedule") or {}
    metrics = state.get("metrics") or {}

    return {
        "type": "BRIDGE_SNAPSHOT",
        "bridge_version": BRIDGE_SCHEMA_VERSION,
        "session_id": frame["session_id"],
        "sequence": sequence,
        "revision": int(frame["revision"]),
        "generation": int(frame["generation"]),
        "tick": int(state["tick"]),
        "time_s": now,
        "tick_s": float(state.get("tick_s", 1.0)),
        "paused": bool(frame.get("paused", True)),
        "speed": float(frame.get("speed", 1.0)),
        "policy": state.get("policy"),
        "policy_code": state.get("policy_code"),
        "scenario": state.get("scenario"),
        "scenario_seed": state.get("scenario_seed"),
        "algorithm_seed": state.get("algorithm_seed"),
        "warehouse_profile": "large_warehouse_v1" if large_auth else "benchmark_4zone",
        "coordinate_source": "authoritative_python_physical" if large_auth else "projected_benchmark_4zone",
        "plan_version": schedule.get("plan_version") or gwo_diff.get("plan_version"),
        "belt": {
            "stopped": bool(belt.get("stopped", False)),
            "restore_at_s": belt.get("restore_at_s"),
            "speed_mps": float(cfg.get("belt_speed_mps", 2.0)),
            "length_m": float(cfg.get("belt_length_m", 523.7)),
            "safe_headway_m": round(safe_headway_m, 3),
        },
        "consolidation": {
            "reserved_slots": cons_res,
            "capacity_slots": cons_cap,
            "occupancy_ratio": cons_ratio,
            "orders": consolidation.get("orders", {}),
            "slot_map": consolidation.get("slot_map", {}),
        },
        "charging_bays": topo.get("charging_bays", {}),
        "zones": zones,
        "robots": robots,
        "carriers": carriers,
        "packages": packages,
        "packing": packing,
        "orders": [
            {
                "id": o["id"],
                "status": o.get("status"),
                "arrival_s": o.get("arrival_s"),
                "due_s": o.get("due_s"),
                "item_ids": o.get("item_ids", []),
                "missing_item_ids": o.get("missing_item_ids", []),
                "wait_reason": o.get("wait_reason"),
                "estimated_completion_s": o.get("estimated_completion_s"),
                "assigned_robot_ids": o.get("assigned_robot_ids", []),
                "packing_station_id": o.get("packing_station_id"),
            }
            for o in state.get("orders", [])
        ],
        "reservations": future_reservations,
        "overlays": {
            "robot_task_links": task_links,
            "safe_distance_indicators": safe_distance_indicators,
            "zone_heatmaps": zone_heatmaps,
            "saturated_buffers": saturated_buffers,
            "consolidation_occupancy": cons_ratio,
            "packing_queue_orders": packing_queue_orders,
            "waiting_admission_orders": waiting_admission_orders,
            "failed_robots": failed_robots,
            "failed_packing_stations": failed_packing,
            "belt_stopped": bool(belt.get("stopped", False)),
            "backpressure_active": backpressure_active,
        },
        "objective_j": objective_j,
        "gwo_diff": gwo_diff,
        "metrics_summary": {
            "completed_orders": metrics.get("completed_orders", 0),
            "open_orders": metrics.get("open_orders", 0),
            "arrived_orders": metrics.get("arrived_orders", 0),
            "mean_completion_s": metrics.get("mean_completion_s"),
            "p95_completion_s": metrics.get("p95_completion_s"),
            "decisions": metrics.get("decisions", 0),
            "mean_decision_ms": metrics.get("mean_decision_ms"),
            "plan_changes": metrics.get("plan_changes", 0),
            "reservation_revisions": metrics.get("reservation_revisions", 0),
        },
        "finished": bool(state.get("finished", False)),
    }


def _diff_entity_map(
    prev: dict[str, dict[str, Any]],
    curr: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    changed: dict[str, dict[str, Any]] = {}
    for k, v in curr.items():
        if k not in prev or prev[k] != v:
            changed[k] = v
    removed = [k for k in prev if k not in curr]
    return changed, removed


def build_bridge_delta(prev_snapshot: dict[str, Any], curr_snapshot: dict[str, Any]) -> dict[str, Any]:
    """Compute a compact BRIDGE_DELTA frame between two consecutive snapshots of the same generation."""
    changed_robots, removed_robots = _diff_entity_map(prev_snapshot["robots"], curr_snapshot["robots"])
    changed_carriers, removed_carriers = _diff_entity_map(prev_snapshot["carriers"], curr_snapshot["carriers"])
    changed_packages, removed_packages = _diff_entity_map(prev_snapshot["packages"], curr_snapshot["packages"])
    changed_packing, _ = _diff_entity_map(prev_snapshot["packing"], curr_snapshot["packing"])
    changed_zones, _ = _diff_entity_map(prev_snapshot["zones"], curr_snapshot["zones"])

    return {
        "type": "BRIDGE_DELTA",
        "bridge_version": BRIDGE_SCHEMA_VERSION,
        "session_id": curr_snapshot["session_id"],
        "sequence": curr_snapshot["sequence"],
        "base_revision": prev_snapshot["revision"],
        "revision": curr_snapshot["revision"],
        "generation": curr_snapshot["generation"],
        "tick": curr_snapshot["tick"],
        "time_s": curr_snapshot["time_s"],
        "paused": curr_snapshot["paused"],
        "speed": curr_snapshot["speed"],
        "policy": curr_snapshot["policy"],
        "policy_code": curr_snapshot["policy_code"],
        "plan_version": curr_snapshot["plan_version"],
        "changed_robots": changed_robots,
        "removed_robot_ids": removed_robots,
        "changed_carriers": changed_carriers,
        "removed_carrier_ids": removed_carriers,
        "changed_packages": changed_packages,
        "removed_package_ids": removed_packages,
        "changed_packing": changed_packing,
        "changed_zones": changed_zones,
        "belt": curr_snapshot["belt"],
        "consolidation": curr_snapshot["consolidation"],
        "charging_bays": curr_snapshot["charging_bays"],
        "reservations": curr_snapshot["reservations"],
        "overlays": curr_snapshot["overlays"],
        "objective_j": curr_snapshot["objective_j"],
        "gwo_diff": curr_snapshot["gwo_diff"],
        "metrics_summary": curr_snapshot["metrics_summary"],
        "finished": curr_snapshot["finished"],
    }


@dataclass
class BridgeSyncTracker:
    """Enforces ordering, stale-state rejection, session reset detection, and snapshot-vs-delta emission."""

    session_id: str | None = None
    generation: int = -1
    last_revision: int = -1
    sequence: int = 0
    _last_snapshot: dict[str, Any] | None = field(default=None, repr=False)

    def reset(self) -> None:
        self.session_id = None
        self.generation = -1
        self.last_revision = -1
        self._last_snapshot = None

    def is_stale(self, session_id: str, generation: int, revision: int) -> bool:
        if self.session_id is None or self.session_id != session_id:
            return False
        if generation < self.generation:
            return True
        if generation == self.generation and revision <= self.last_revision:
            return True
        return False

    def next_message(self, frame: dict[str, Any], *, force_snapshot: bool = False) -> dict[str, Any] | None:
        sid = str(frame["session_id"])
        gen = int(frame["generation"])
        rev = int(frame["revision"])
        if not force_snapshot and self.is_stale(sid, gen, rev):
            return None

        need_full = (
            force_snapshot
            or self._last_snapshot is None
            or self.session_id != sid
            or self.generation != gen
        )
        self.sequence += 1
        snap = build_bridge_snapshot(frame, self.sequence)
        prev = self._last_snapshot
        self.session_id = sid
        self.generation = gen
        self.last_revision = rev
        self._last_snapshot = snap

        if need_full or prev is None:
            return snap
        return build_bridge_delta(prev, snap)

    def current_snapshot_json_size(self) -> int:
        if self._last_snapshot is None:
            return 0
        return len(json.dumps(self._last_snapshot, separators=(",", ":")))
