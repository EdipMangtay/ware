"""Live OpenUSD Stage Synchronizer & Scientific Overlay Authoring (Phases 4, 5, 9).

Runs identically inside NVIDIA Omniverse Kit (`omni.usd.get_context().get_stage()`)
AND headlessly with Pixar `usd-core` (`pxr.Usd.Stage`) for deterministic verification
and profiling.

Rules enforced:
- Consumes ONLY authoritative `BRIDGE_SNAPSHOT` and `BRIDGE_DELTA` payloads from Python.
- Enforces monotonic sequence ordering, generation-change stage resets, and stale rejection.
- Interpolation is strictly visual (render-only) and never modifies backend timing/state.
- Every operational actor prim maps 1:1 to its authoritative `waretwin:resourceId`.
- Scientific overlays reflect ONLY real simulation/optimization records (zero fabricated data).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import time
from typing import Any

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

REPO_ROOT = Path(__file__).resolve().parents[6]
PROTO_DIR = REPO_ROOT / "assets" / "usd" / "prototypes"

_STATE_COLORS: dict[str, tuple[float, float, float]] = {
    "IDLE": (0.45, 0.56, 0.62),
    "MOVING_TO_PICK": (0.08, 0.72, 0.65),
    "PICKING": (0.95, 0.70, 0.16),
    "CARRYING": (0.12, 0.80, 0.54),
    "DROPPING": (0.22, 0.74, 0.97),
    "CHARGING": (0.22, 0.68, 0.98),
    "FAILED": (0.95, 0.22, 0.32),
}

_ZONE_COLORS: dict[str, tuple[float, float, float]] = {
    "Z1": (0.051, 0.580, 0.533),
    "Z2": (0.851, 0.467, 0.024),
    "Z3": (0.020, 0.588, 0.412),
    "Z4": (0.486, 0.227, 0.929),
}


def _safe_name(raw: str) -> str:
    out = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in raw)
    return f"N_{out}" if out and out[0].isdigit() else (out or "Prim")


def _lerp_angle_deg(a: float, b: float, alpha: float) -> float:
    diff = ((b - a + 180.0) % 360.0) - 180.0
    return a + diff * alpha


class UsdWarehouseStageSync:
    """Applies authoritative Visualization Bridge snapshots/deltas to an OpenUSD Stage."""

    def __init__(self, stage: Usd.Stage, *, prototypes_dir: Path | None = None) -> None:
        self.stage = stage
        self.prototypes_dir = prototypes_dir or PROTO_DIR
        self.session_id: str | None = None
        self.generation: int = -1
        self.last_revision: int = -1
        self.last_sequence: int = 0
        self.last_sync_ms: float = 0.0
        self.selected_entity: dict[str, str] | None = None
        self.overlay_flags: dict[str, bool] = {
            "robot_tasks": True,
            "order_highlights": True,
            "conveyor_reservations": True,
            "safe_distances": False,
            "zone_heatmaps": False,
            "buffer_saturation": True,
            "consolidation_occupancy": True,
            "packing_queues": True,
            "resource_failures": True,
            "backpressure": True,
            "gwo_plan_diff": True,
            "objective_j": True,
        }
        # Visual interpolation pose cache: prim_path -> (prev_pos, target_pos, prev_yaw_deg, target_yaw_deg)
        self._interp_targets: dict[str, tuple[list[float], list[float], float, float]] = {}
        self._robot_cache: dict[str, dict[str, Any]] = {}
        self._carrier_cache: dict[str, dict[str, Any]] = {}
        self._package_cache: dict[str, dict[str, Any]] = {}
        self._ensure_root_scopes()

    def _ensure_root_scopes(self) -> None:
        for scope_path in (
            "/World/Actors",
            "/World/Actors/Robots",
            "/World/Actors/Carriers",
            "/World/Actors/Packages",
            "/World/ScientificOverlays",
            "/World/ScientificOverlays/RobotTaskLinks",
            "/World/ScientificOverlays/OrderHighlights",
            "/World/ScientificOverlays/ConveyorReservations",
            "/World/ScientificOverlays/SafeDistanceEnvelopes",
            "/World/ScientificOverlays/ZoneHeatmaps",
            "/World/ScientificOverlays/BufferSaturation",
            "/World/ScientificOverlays/ConsolidationOccupancy",
            "/World/ScientificOverlays/FailureAlerts",
            "/World/ScientificOverlays/GwoPlanDiff",
        ):
            if not self.stage.GetPrimAtPath(scope_path):
                UsdGeom.Scope.Define(self.stage, scope_path)

    def set_cutaway(self, cutaway: bool) -> None:
        arch = self.stage.GetPrimAtPath("/World/Architecture")
        if arch and arch.GetVariantSets().HasVariantSet("cutawayMode"):
            arch.GetVariantSets().GetVariantSet("cutawayMode").SetVariantSelection(
                "cutaway" if cutaway else "enclosed"
            )

    def set_selection(self, selection: dict[str, str] | None) -> None:
        self.selected_entity = selection

    def set_overlays(self, patch: dict[str, bool]) -> None:
        for k, v in patch.items():
            if k in self.overlay_flags:
                self.overlay_flags[k] = bool(v)

    def _clear_scope_children(self, scope_path: str) -> None:
        scope = self.stage.GetPrimAtPath(scope_path)
        if not scope:
            return
        for child in list(scope.GetChildren()):
            self.stage.RemovePrim(child.GetPath())

    def _reset_dynamic_actors(self) -> None:
        for p in ("/World/Actors/Robots", "/World/Actors/Carriers", "/World/Actors/Packages"):
            self._clear_scope_children(p)
        self._interp_targets.clear()
        self._robot_cache.clear()
        self._carrier_cache.clear()
        self._package_cache.clear()

    def apply_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Apply BRIDGE_SNAPSHOT or BRIDGE_DELTA with strict sequence/generation/stale guards."""
        t0 = time.perf_counter()
        mtype = msg.get("type")
        if mtype not in ("BRIDGE_SNAPSHOT", "BRIDGE_DELTA"):
            return {"applied": False, "reason": f"Unsupported message type {mtype}"}

        sid = str(msg["session_id"])
        gen = int(msg["generation"])
        rev = int(msg["revision"])
        seq = int(msg["sequence"])

        # Reject out-of-order / stale frames for the same session & generation
        if self.session_id == sid:
            if gen < self.generation:
                return {"applied": False, "reason": "stale_generation"}
            if gen == self.generation and rev < self.last_revision:
                return {"applied": False, "reason": "stale_revision"}
            if gen == self.generation and seq <= self.last_sequence:
                return {"applied": False, "reason": "stale_sequence"}

        session_changed = (self.session_id != sid) or (self.generation != gen)
        if session_changed or mtype == "BRIDGE_SNAPSHOT":
            if mtype == "BRIDGE_DELTA":
                # Delta received after session reset/reconnect: caller must request full resync
                return {"applied": False, "reason": "resync_required"}
            self._reset_dynamic_actors()

        self.session_id = sid
        self.generation = gen
        self.last_revision = rev
        self.last_sequence = seq

        # Record authoritative simulation clock metadata on /World
        world = self.stage.GetPrimAtPath("/World")
        if world:
            world.CreateAttribute("waretwin:sessionId", Sdf.ValueTypeNames.String, custom=True).Set(sid)
            world.CreateAttribute("waretwin:generation", Sdf.ValueTypeNames.Int, custom=True).Set(gen)
            world.CreateAttribute("waretwin:revision", Sdf.ValueTypeNames.Int, custom=True).Set(rev)
            world.CreateAttribute("waretwin:tick", Sdf.ValueTypeNames.Int, custom=True).Set(int(msg["tick"]))
            world.CreateAttribute("waretwin:timeS", Sdf.ValueTypeNames.Double, custom=True).Set(float(msg["time_s"]))
            world.CreateAttribute("waretwin:policy", Sdf.ValueTypeNames.String, custom=True).Set(str(msg.get("policy", "")))
            world.CreateAttribute("waretwin:planVersion", Sdf.ValueTypeNames.Int, custom=True).Set(
                int(msg.get("plan_version") or 0)
            )

        if mtype == "BRIDGE_SNAPSHOT":
            for r in msg.get("robots", {}).values():
                self._upsert_robot(r, snap=True)
            for c in msg.get("carriers", {}).values():
                self._upsert_carrier(c, snap=True)
            for pkg in msg.get("packages", {}).values():
                self._upsert_package(pkg)
            self._update_packing(msg.get("packing", {}))
            self._update_belt_status(msg.get("belt", {}))
            self._update_scientific_overlays(msg)
        else:
            for rid in msg.get("removed_robot_ids", []):
                self._remove_actor("/World/Actors/Robots", rid, self._robot_cache)
            for r in msg.get("changed_robots", {}).values():
                self._upsert_robot(r, snap=False)
            for cid in msg.get("removed_carrier_ids", []):
                self._remove_actor("/World/Actors/Carriers", cid, self._carrier_cache)
            for c in msg.get("changed_carriers", {}).values():
                self._upsert_carrier(c, snap=False)
            for pid in msg.get("removed_package_ids", []):
                self._remove_actor("/World/Actors/Packages", pid, self._package_cache)
            for pkg in msg.get("changed_packages", {}).values():
                self._upsert_package(pkg)
            if msg.get("changed_packing"):
                self._update_packing(msg["changed_packing"])
            self._update_belt_status(msg.get("belt", {}))
            self._update_scientific_overlays(msg)

        self.last_sync_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "applied": True,
            "type": mtype,
            "revision": rev,
            "sequence": seq,
            "sync_ms": self.last_sync_ms,
            "robots": len(self._robot_cache),
            "carriers": len(self._carrier_cache),
            "packages": len(self._package_cache),
        }

    def _remove_actor(self, scope: str, resource_id: str, cache: dict[str, Any]) -> None:
        prim_path = f"{scope}/{_safe_name(resource_id)}"
        if self.stage.GetPrimAtPath(prim_path):
            self.stage.RemovePrim(prim_path)
        self._interp_targets.pop(prim_path, None)
        cache.pop(resource_id, None)

    def _upsert_robot(self, robot: dict[str, Any], *, snap: bool) -> None:
        rid = robot["id"]
        prim_path = f"/World/Actors/Robots/{_safe_name(rid)}"
        prim = self.stage.GetPrimAtPath(prim_path)
        if not prim:
            xf = UsdGeom.Xform.Define(self.stage, prim_path)
            prim = xf.GetPrim()
            proto = self.prototypes_dir / "robot.usda"
            if proto.is_file():
                prim.GetReferences().AddReference(str(proto))
            prim.CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set("operational")
            prim.CreateAttribute("waretwin:resourceId", Sdf.ValueTypeNames.String, custom=True).Set(rid)
            prim.CreateAttribute("waretwin:resourceKind", Sdf.ValueTypeNames.String, custom=True).Set("robot")
        pos = [float(v) for v in robot["position"]]
        yaw_deg = -math.degrees(float(robot.get("heading") or 0.0))
        prev = self._robot_cache.get(rid)
        prev_pos = list(prev["position"]) if (prev and not snap) else list(pos)
        prev_yaw = -math.degrees(float(prev.get("heading") or 0.0)) if (prev and not snap) else yaw_deg
        self._interp_targets[prim_path] = (prev_pos, pos, prev_yaw, yaw_deg)

        xapi = UsdGeom.XformCommonAPI(UsdGeom.Xformable(prim))
        xapi.SetTranslate(Gf.Vec3d(*pos))
        xapi.SetRotate(Gf.Vec3f(0.0, yaw_deg, 0.0))

        state_str = str(robot.get("state", "IDLE"))
        prim.CreateAttribute("waretwin:state", Sdf.ValueTypeNames.String, custom=True).Set(state_str)
        prim.CreateAttribute("waretwin:zoneId", Sdf.ValueTypeNames.String, custom=True).Set(str(robot.get("zone_id", "")))
        prim.CreateAttribute("waretwin:taskId", Sdf.ValueTypeNames.String, custom=True).Set(str(robot.get("task_id") or ""))
        prim.CreateAttribute("waretwin:orderId", Sdf.ValueTypeNames.String, custom=True).Set(str(robot.get("order_id") or ""))
        prim.CreateAttribute("waretwin:carrying", Sdf.ValueTypeNames.Bool, custom=True).Set(bool(robot.get("carrying")))

        # Toggle payload visibility and status ring color
        payload = self.stage.GetPrimAtPath(f"{prim_path}/PayloadCarton")
        if payload:
            img = UsdGeom.Imageable(payload)
            if robot.get("carrying"):
                img.MakeVisible()
            else:
                img.MakeInvisible()
        ring = self.stage.GetPrimAtPath(f"{prim_path}/StatusRing")
        if ring:
            is_sel = self.selected_entity and self.selected_entity.get("id") in (rid, robot.get("order_id"))
            col = (0.98, 0.85, 0.28) if is_sel else _STATE_COLORS.get(state_str, (0.08, 0.72, 0.65))
            UsdGeom.Gprim(ring).CreateDisplayColorAttr([Gf.Vec3f(*col)])
        self._robot_cache[rid] = robot

    def _upsert_carrier(self, carrier: dict[str, Any], *, snap: bool) -> None:
        cid = carrier["id"]
        prim_path = f"/World/Actors/Carriers/{_safe_name(cid)}"
        prim = self.stage.GetPrimAtPath(prim_path)
        if not prim:
            xf = UsdGeom.Xform.Define(self.stage, prim_path)
            prim = xf.GetPrim()
            proto = self.prototypes_dir / "carrier.usda"
            if proto.is_file():
                prim.GetReferences().AddReference(str(proto))
            prim.CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set("operational")
            prim.CreateAttribute("waretwin:resourceId", Sdf.ValueTypeNames.String, custom=True).Set(cid)
            prim.CreateAttribute("waretwin:resourceKind", Sdf.ValueTypeNames.String, custom=True).Set("carrier")
        pos = [float(v) for v in carrier["position"]]
        yaw_deg = math.degrees(float(carrier.get("yaw") or 0.0))
        prev = self._carrier_cache.get(cid)
        smooth = bool(prev and not snap and prev.get("state") == "ON_BELT" and carrier.get("state") == "ON_BELT")
        prev_pos = list(prev["position"]) if smooth else list(pos)
        prev_yaw = math.degrees(float(prev.get("yaw") or 0.0)) if smooth else yaw_deg
        self._interp_targets[prim_path] = (prev_pos, pos, prev_yaw, yaw_deg)

        xapi = UsdGeom.XformCommonAPI(UsdGeom.Xformable(prim))
        xapi.SetTranslate(Gf.Vec3d(*pos))
        xapi.SetRotate(Gf.Vec3f(0.0, yaw_deg, 0.0))

        prim.CreateAttribute("waretwin:state", Sdf.ValueTypeNames.String, custom=True).Set(str(carrier.get("state", "")))
        prim.CreateAttribute("waretwin:orderId", Sdf.ValueTypeNames.String, custom=True).Set(str(carrier.get("order_id", "")))
        prim.CreateAttribute("waretwin:itemId", Sdf.ValueTypeNames.String, custom=True).Set(str(carrier.get("item_id", "")))
        tote = self.stage.GetPrimAtPath(f"{prim_path}/Tote")
        if tote:
            is_sel = self.selected_entity and self.selected_entity.get("id") in (cid, carrier.get("order_id"))
            col = (0.98, 0.85, 0.28) if is_sel else _ZONE_COLORS.get(str(carrier.get("zone_id", "Z1")), (0.08, 0.72, 0.65))
            UsdGeom.Gprim(tote).CreateDisplayColorAttr([Gf.Vec3f(*col)])
        self._carrier_cache[cid] = carrier

    def _upsert_package(self, pkg: dict[str, Any]) -> None:
        pid = pkg["id"]
        prim_path = f"/World/Actors/Packages/{_safe_name(pid)}"
        prim = self.stage.GetPrimAtPath(prim_path)
        if not prim:
            xf = UsdGeom.Xform.Define(self.stage, prim_path)
            prim = xf.GetPrim()
            proto = self.prototypes_dir / "package.usda"
            if proto.is_file():
                prim.GetReferences().AddReference(str(proto))
            prim.CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set("operational")
            prim.CreateAttribute("waretwin:resourceId", Sdf.ValueTypeNames.String, custom=True).Set(pid)
            prim.CreateAttribute("waretwin:resourceKind", Sdf.ValueTypeNames.String, custom=True).Set("package")
        pos = [float(v) for v in pkg["position"]]
        UsdGeom.XformCommonAPI(UsdGeom.Xformable(prim)).SetTranslate(Gf.Vec3d(*pos))
        prim.CreateAttribute("waretwin:orderId", Sdf.ValueTypeNames.String, custom=True).Set(str(pkg.get("order_id", "")))
        self._package_cache[pid] = pkg

    def _update_packing(self, packing: dict[str, dict[str, Any]]) -> None:
        for pid, p in packing.items():
            beacon = self.stage.GetPrimAtPath(f"/World/Facility/Packing/{_safe_name(pid)}/StatusBeacon")
            if beacon:
                if p.get("failed_until_s") is not None:
                    col = (0.95, 0.22, 0.32)
                    mat_path = "/World/Materials/EmissiveRed"
                elif p.get("order_id") is not None:
                    col = (0.18, 0.85, 0.58)
                    mat_path = "/World/Materials/EmissiveGreen"
                else:
                    col = (0.39, 0.45, 0.55)
                    mat_path = "/World/Materials/ConveyorRailSteel"
                UsdGeom.Gprim(beacon).CreateDisplayColorAttr([Gf.Vec3f(*col)])
                mat = self.stage.GetPrimAtPath(mat_path)
                if mat:
                    UsdShade.MaterialBindingAPI.Apply(beacon).Bind(UsdShade.Material(mat))

    def _update_belt_status(self, belt: dict[str, Any]) -> None:
        stopped = bool(belt.get("stopped", False))
        conv = self.stage.GetPrimAtPath("/World/Facility/Conveyor")
        if conv:
            conv.CreateAttribute("waretwin:beltStopped", Sdf.ValueTypeNames.Bool, custom=True).Set(stopped)
            conv.CreateAttribute("waretwin:beltSpeedMps", Sdf.ValueTypeNames.Double, custom=True).Set(
                float(belt.get("speed_mps", 2.0))
            )

    def _update_scientific_overlays(self, msg: dict[str, Any]) -> None:
        """Author real Phase 9 scientific overlays strictly from backend simulation/optimization records."""
        ov = msg.get("overlays") or {}
        flags = self.overlay_flags

        # 1. Conveyor merge reservations
        res_scope = "/World/ScientificOverlays/ConveyorReservations"
        self._clear_scope_children(res_scope)
        if flags.get("conveyor_reservations", True):
            per_zone: dict[str, int] = {}
            for idx, res in enumerate(msg.get("reservations", [])[:20]):
                zid = res.get("zone_id", "Z1")
                z_i = per_zone.get(zid, 0)
                per_zone[zid] = z_i + 1
                mx, my, mz = [float(v) for v in res.get("merge_point", [-4.0, 1.05, 20.5])]
                cube = UsdGeom.Cube.Define(self.stage, f"{res_scope}/Res_{idx:02d}")
                cube.CreateSizeAttr(1.0)
                xapi = UsdGeom.XformCommonAPI(cube)
                xapi.SetTranslate(Gf.Vec3d(mx, my + 1.2 + (z_i % 3) * 0.55, mz + (z_i // 3) * 1.25))
                xapi.SetScale(Gf.Vec3f(1.15, 0.36, 1.15))
                cube.CreateDisplayColorAttr([Gf.Vec3f(*_ZONE_COLORS.get(zid, (0.20, 0.82, 0.96)))])
                cube.GetPrim().CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set("scientific_overlay")
                cube.GetPrim().CreateAttribute("waretwin:orderId", Sdf.ValueTypeNames.String, custom=True).Set(str(res.get("order_id", "")))

        # 2. Safe-distance headway envelopes around ON_BELT carriers
        sd_scope = "/World/ScientificOverlays/SafeDistanceEnvelopes"
        self._clear_scope_children(sd_scope)
        if flags.get("safe_distances", False):
            for idx, ind in enumerate(ov.get("safe_distance_indicators", [])):
                pos = ind["position"]
                headway = float(ind.get("headway_m", 2.0))
                yaw_deg = math.degrees(float(ind.get("yaw", 0.0)))
                cube = UsdGeom.Cube.Define(self.stage, f"{sd_scope}/Headway_{idx:02d}")
                cube.CreateSizeAttr(1.0)
                xapi = UsdGeom.XformCommonAPI(cube)
                xapi.SetTranslate(Gf.Vec3d(float(pos[0]), float(pos[1]) - 0.28, float(pos[2])))
                xapi.SetRotate(Gf.Vec3f(0.0, yaw_deg, 0.0))
                xapi.SetScale(Gf.Vec3f(headway, 0.04, 1.45))
                cube.CreateDisplayColorAttr([Gf.Vec3f(0.18, 0.85, 0.58)])
                cube.GetPrim().CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set("scientific_overlay")

        # 3. Zone workload heatmaps
        hm_scope = "/World/ScientificOverlays/ZoneHeatmaps"
        self._clear_scope_children(hm_scope)
        if flags.get("zone_heatmaps", False):
            for zhm in ov.get("zone_heatmaps", []):
                x0, z0, x1, z1 = [float(v) for v in zhm["bounds"]]
                intensity = max(0.0, min(1.0, float(zhm.get("intensity", 0.0))))
                cube = UsdGeom.Cube.Define(self.stage, f"{hm_scope}/Heat_{_safe_name(zhm['zone_id'])}")
                cube.CreateSizeAttr(1.0)
                xapi = UsdGeom.XformCommonAPI(cube)
                xapi.SetTranslate(Gf.Vec3d((x0 + x1) * 0.5, 0.14, (z0 + z1) * 0.5))
                xapi.SetScale(Gf.Vec3f(max(1.0, x1 - x0 - 2.0), 0.04, max(1.0, z1 - z0 - 2.0)))
                cube.CreateDisplayColorAttr([Gf.Vec3f(intensity, 1.0 - intensity * 0.72, 0.22)])
                cube.GetPrim().CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set("scientific_overlay")

        # 4. Robot task links (robot -> active target beacon)
        tl_scope = "/World/ScientificOverlays/RobotTaskLinks"
        self._clear_scope_children(tl_scope)
        if flags.get("robot_tasks", True):
            for idx, link in enumerate(ov.get("robot_task_links", [])[:48]):
                rp = link.get("robot_pos")
                sp = link.get("shelf_pos") or link.get("induction_pos")
                if not rp or not sp:
                    continue
                ax, ay, az = float(rp[0]), 2.1, float(rp[2])
                bx, by, bz = float(sp[0]), 2.1, float(sp[2])
                dist = math.hypot(bx - ax, bz - az)
                if dist < 0.25:
                    continue
                yaw_deg = -math.degrees(math.atan2(bz - az, bx - ax))
                beam = UsdGeom.Cube.Define(self.stage, f"{tl_scope}/TaskLink_{idx:02d}")
                beam.CreateSizeAttr(1.0)
                xapi = UsdGeom.XformCommonAPI(beam)
                xapi.SetTranslate(Gf.Vec3d((ax + bx) * 0.5, (ay + by) * 0.5, (az + bz) * 0.5))
                xapi.SetRotate(Gf.Vec3f(0.0, yaw_deg, 0.0))
                xapi.SetScale(Gf.Vec3f(dist, 0.06, 0.06))
                beam.CreateDisplayColorAttr([Gf.Vec3f(*_ZONE_COLORS.get(str(link.get("zone_id", "Z1")), (0.22, 0.74, 0.97)))])
                beam.GetPrim().CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set("scientific_overlay")

        # 5. Failure alerts & backpressure beacons
        fa_scope = "/World/ScientificOverlays/FailureAlerts"
        self._clear_scope_children(fa_scope)
        if flags.get("resource_failures", True):
            for rid in ov.get("failed_robots", []):
                r = self._robot_cache.get(rid)
                if not r:
                    continue
                rx, _, rz = r["position"]
                cyl = UsdGeom.Cylinder.Define(self.stage, f"{fa_scope}/Fail_{_safe_name(rid)}")
                cyl.CreateRadiusAttr(0.42)
                cyl.CreateHeightAttr(3.6)
                UsdGeom.XformCommonAPI(cyl).SetTranslate(Gf.Vec3d(float(rx), 2.8, float(rz)))
                cyl.CreateDisplayColorAttr([Gf.Vec3f(0.95, 0.22, 0.32)])
                cyl.GetPrim().CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set("scientific_overlay")

        # 6. Authoritative Equation 1 J(X,t) & GWO Plan Diff metadata on USD stage
        gwo_prim = self.stage.GetPrimAtPath("/World/ScientificOverlays/GwoPlanDiff")
        if gwo_prim:
            obj_j = msg.get("objective_j") or {}
            gwo_diff = msg.get("gwo_diff") or {}
            gwo_prim.CreateAttribute("waretwin:objectiveFormula", Sdf.ValueTypeNames.String, custom=True).Set(
                str(obj_j.get("formula", "J(X,t) = sum(C_hat_o(X) - a_o) / |O_open(t)|"))
            )
            if obj_j.get("predicted_objective_s") is not None:
                gwo_prim.CreateAttribute("waretwin:predictedObjectiveS", Sdf.ValueTypeNames.Double, custom=True).Set(
                    float(obj_j["predicted_objective_s"])
                )
            gwo_prim.CreateAttribute("waretwin:openOrderCount", Sdf.ValueTypeNames.Int, custom=True).Set(
                int(obj_j.get("open_order_count", 0))
            )
            gwo_prim.CreateAttribute("waretwin:gwoDiffJson", Sdf.ValueTypeNames.String, custom=True).Set(
                json.dumps(
                    {
                        "decision_id": gwo_diff.get("decision_id"),
                        "plan_version": gwo_diff.get("plan_version"),
                        "policy_code": gwo_diff.get("policy_code"),
                        "trigger": gwo_diff.get("trigger"),
                        "changed_priorities": gwo_diff.get("changed_priorities"),
                        "backpressure_active": ov.get("backpressure_active", False),
                    },
                    separators=(",", ":"),
                )
            )

    def interpolate_visuals(self, alpha: float) -> None:
        """Render-only visual smoothing between ticks. Never alters authoritative simulation state."""
        t = max(0.0, min(1.0, float(alpha)))
        for prim_path, (p0, p1, y0, y1) in self._interp_targets.items():
            prim = self.stage.GetPrimAtPath(prim_path)
            if not prim:
                continue
            ix = p0[0] + (p1[0] - p0[0]) * t
            iy = p0[1] + (p1[1] - p0[1]) * t
            iz = p0[2] + (p1[2] - p0[2]) * t
            iyaw = _lerp_angle_deg(y0, y1, t)
            xapi = UsdGeom.XformCommonAPI(UsdGeom.Xformable(prim))
            xapi.SetTranslate(Gf.Vec3d(ix, iy, iz))
            xapi.SetRotate(Gf.Vec3f(0.0, iyaw, 0.0))
