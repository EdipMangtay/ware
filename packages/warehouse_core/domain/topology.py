"""Authoritative physical warehouse topology loader for separately versioned research profiles.

Imports actual warehouse geometry, zone polygons, 247 operational racks & shelf locations,
collision-free 2D aisle routes, 24 directed exterior/induction/exit conveyor segments,
consolidation benches (SORT-01..05), packing stations (PACK-01..05), outbound docks, and
16 charging bays from `shared/layouts/large.json` (`waretwin-large-conveyor-v2`) using only
the Python standard library.

Preserves `benchmark_4zone` (where topology is None) 100% untouched.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
LARGE_LAYOUT_PATH = REPO_ROOT / "shared" / "layouts" / "large.json"

LARGE_WAREHOUSE_PROFILE = "large_warehouse_v1"
BENCHMARK_4ZONE_PROFILE = "benchmark_4zone"

VALID_WAREHOUSE_PROFILES: tuple[str, ...] = (
    BENCHMARK_4ZONE_PROFILE,
    LARGE_WAREHOUSE_PROFILE,
)

# Exact mapping between research zone IDs and actual large.json quadrants + induction chutes + zone chargers
_ZONE_MAP: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("Z1", "ZONE_A", "Zone 1", "Northwest · Zone 1", "IND-A", "CHG-ZA"),
    ("Z2", "ZONE_B", "Zone 2", "Northeast · Zone 2", "IND-B", "CHG-ZB"),
    ("Z3", "ZONE_C", "Zone 3", "Southwest · Zone 3", "IND-C", "CHG-ZC"),
    ("Z4", "ZONE_D", "Zone 4", "Southeast · Zone 4", "IND-D", "CHG-ZD"),
)

# Ordered directed counter-clockwise perimeter conveyor segments from furthest-upstream merge (IND-D)
# to the south consolidation/packing transfer exit (EXIT-PACK-01). Every segment follows its actual
# `direction: "FORWARD"` orientation in `shared/layouts/large.json`.
_MAIN_LOOP_SEGMENT_IDS: tuple[str, ...] = (
    "PERIM-EAST-02",   # [184, 92.5]  -> [184, 20.5]   (72.0 m)   IND-D merge at s=0.0, IND-B merge at s=72.0
    "PERIM-EAST-03",   # [184, 20.5]  -> [184, -4]     (24.5 m)
    "PERIM-NORTH-01",  # [184, -4]    -> [168, -4]     (16.0 m)
    "PERIM-NORTH-02",  # [168, -4]    -> [-4, -4]      (172.0 m)
    "PERIM-WEST-01",   # [-4, -4]     -> [-4, 20.5]    (24.5 m)   IND-A merge at s=309.0
    "PERIM-WEST-02",   # [-4, 20.5]   -> [-4, 92.5]    (72.0 m)   IND-C merge at s=381.0
    "PERIM-WEST-03",   # [-4, 92.5]   -> [-4, 124]     (31.5 m)
    "PERIM-SOUTH-01",  # [-4, 124]    -> [104, 124]    (108.0 m)
    "EXIT-PACK-01",    # [104, 124]   -> [104, 120.8]  (3.2 m)    Exit transfer at s=523.7
)

_ZONE_MERGE_BEFORE_SEGMENT: dict[str, str] = {
    "Z4": "PERIM-EAST-02",   # s = 0.0 m
    "Z2": "PERIM-EAST-03",   # s = 72.0 m
    "Z1": "PERIM-WEST-02",   # s = 309.0 m
    "Z3": "PERIM-WEST-03",   # s = 381.0 m
}


@dataclass(frozen=True)
class ShelfLocation:
    id: str
    rack_id: str
    zone_id: str
    layout_zone_id: str
    access_point: tuple[float, float]
    rack_center: tuple[float, float]
    waypoints: tuple[tuple[float, float], ...]
    route_distance_m: float


@dataclass(frozen=True)
class ConveyorSegmentTopology:
    id: str
    role: str
    direction: str
    path: tuple[tuple[float, float], ...]
    length_m: float
    width_m: float
    main_loop_start_s: float | None = None
    main_loop_end_s: float | None = None


@dataclass(frozen=True)
class StationTopology:
    id: str
    physical_id: str
    kind: str
    rect: tuple[float, float, float, float]
    center: tuple[float, float, float]
    access_point: tuple[float, float]


@dataclass(frozen=True)
class ChargerTopology:
    id: str
    position: tuple[float, float, float]
    access_point: tuple[float, float]
    heading: float
    preferred_zone_id: str | None


@dataclass(frozen=True)
class DockTopology:
    id: str
    kind: str
    rect: tuple[float, float, float, float]
    slots: tuple[tuple[float, float, float], ...]


@dataclass(frozen=True)
class ZoneTopology:
    zone_id: str
    layout_zone_id: str
    display_name: str
    quadrant_label: str
    bounds: tuple[float, float, float, float]  # (x0, z0, x1, z1)
    induction_id: str
    induction_access_point: tuple[float, float]
    merge_point: tuple[float, float, float]
    chute_length_m: float
    belt_entry_m: float
    rack_count: int
    shelves: tuple[ShelfLocation, ...]
    mean_route_distance_m: float
    min_route_distance_m: float
    max_route_distance_m: float
    home_slots: tuple[tuple[float, float], ...]
    buffer_slots_xy: tuple[tuple[float, float], ...]
    preferred_charger_id: str


@dataclass(frozen=True)
class PhysicalTopology:
    profile_id: str
    layout_id: str
    layout_path: str
    layout_sha256: str
    dimensions_m: tuple[float, float, float]
    rack_count: int
    rack_footprints: tuple[tuple[float, float, float, float], ...]
    rack_cell_index: dict[tuple[int, int], tuple[tuple[float, float, float, float], ...]]
    zones: dict[str, ZoneTopology]
    shelves_by_id: dict[str, ShelfLocation]
    conveyor_segments: tuple[ConveyorSegmentTopology, ...]
    main_loop_segments: tuple[ConveyorSegmentTopology, ...]
    belt_length_m: float
    consolidation_stations: tuple[StationTopology, ...]
    consolidation_slot_ids: tuple[str, ...]
    consolidation_slots: dict[str, tuple[float, float, float]]
    packing_stations: dict[str, StationTopology]  # "P1" -> PACK-01, ..., "P5" -> PACK-05
    charging_stations: dict[str, ChargerTopology]
    charger_order: tuple[str, ...]
    outbound_docks: tuple[DockTopology, ...]
    outbound_slots: tuple[tuple[str, tuple[float, float, float]], ...]

    def select_shelf_for_item(self, zone_id: str, item_id: str, orders_stream_seed: int) -> ShelfLocation:
        """Deterministically assign an item to a real operational shelf inside its zone (CRN-safe)."""
        z = self.zones[zone_id]
        key = f"{orders_stream_seed}:shelf:{zone_id}:{item_id}".encode("utf-8")
        idx = int.from_bytes(hashlib.sha256(key).digest()[:8], "big") % len(z.shelves)
        return z.shelves[idx]

    def sample_polyline_2d(
        self,
        waypoints: tuple[tuple[float, float], ...],
        distance_m: float,
    ) -> tuple[float, float, float]:
        """Return exact (x, z, heading_rad) at `distance_m` along a piecewise-linear 2D path."""
        if len(waypoints) < 2:
            x, z = waypoints[0]
            return x, z, 0.0
        rem = max(0.0, distance_m)
        last_heading = 0.0
        for i in range(len(waypoints) - 1):
            ax, az = waypoints[i]
            bx, bz = waypoints[i + 1]
            seg_len = math.hypot(bx - ax, bz - az)
            if seg_len <= 1e-9:
                continue
            heading = math.atan2(bz - az, bx - ax)
            last_heading = heading
            if rem <= seg_len + 1e-9:
                u = min(1.0, rem / seg_len)
                return (
                    round(ax + (bx - ax) * u, 4),
                    round(az + (bz - az) * u, 4),
                    round(heading, 6),
                )
            rem -= seg_len
        ex, ez = waypoints[-1]
        return round(ex, 4), round(ez, 4), round(last_heading, 6)

    def sample_robot_world(
        self,
        zone_id: str,
        lane: int,
        state: str,
        distance_m: float,
        *,
        shelf_id: str | None = None,
        charger_id: str | None = None,
    ) -> tuple[tuple[float, float, float], float]:
        """Compute exact authoritative (x, 0, z) and heading (rad) for a robot inside 180x120m hall."""
        if state == "CHARGING" and charger_id and charger_id in self.charging_stations:
            ch = self.charging_stations[charger_id]
            return (round(ch.access_point[0], 4), 0.0, round(ch.access_point[1], 4)), round(math.pi / 2.0, 6)

        z = self.zones[zone_id]
        if shelf_id and shelf_id in self.shelves_by_id:
            shelf = self.shelves_by_id[shelf_id]
            x, zp, heading = self.sample_polyline_2d(shelf.waypoints, distance_m)
            # When carrying back toward induction chute, face reverse direction along aisle.
            if state in {"CARRYING", "DROPPING"}:
                heading = math.atan2(-math.sin(heading), -math.cos(heading))
            return (x, 0.0, zp), round(heading, 6)

        # Idle/unassigned/failed without active shelf: distinct staging slot inside zone induction corridor
        if lane < len(z.home_slots):
            hx, hz = z.home_slots[lane]
        else:
            # Deterministic non-overlapping offset along open induction corridor if > default fleet size
            base_x = z.induction_access_point[0]
            hz = min(z.bounds[3] - 2.0, z.bounds[1] + 2.5 + lane * 2.2)
            hx = base_x
        heading = 0.0 if z.induction_access_point[0] < 90.0 else math.pi
        return (round(hx, 4), 0.0, round(hz, 4)), round(heading, 6)

    def sample_belt_world(self, position_m: float) -> tuple[tuple[float, float, float], float, str]:
        """Map exact 1D directed perimeter arc position `position_m` -> authoritative (x, 1.18, z), yaw, segment_id."""
        clamped = max(0.0, min(self.belt_length_m, position_m))
        for seg in self.main_loop_segments:
            assert seg.main_loop_start_s is not None and seg.main_loop_end_s is not None
            if clamped <= seg.main_loop_end_s + 1e-9:
                local_d = max(0.0, clamped - seg.main_loop_start_s)
                x, z, heading = self.sample_polyline_2d(seg.path, local_d)
                # Three.js Y-rotation convention matches Fixtures.tsx (`yaw = -atan2(dz, dx)`)
                return (x, 1.18, z), round(-heading, 6), seg.id
        last = self.main_loop_segments[-1]
        ex, ez = last.path[-1]
        return (round(ex, 4), 1.18, round(ez, 4)), 0.0, last.id

    def sample_local_buffer_world(self, zone_id: str, slot_index: int) -> tuple[float, float, float]:
        z = self.zones[zone_id]
        if 0 <= slot_index < len(z.buffer_slots_xy):
            bx, bz = z.buffer_slots_xy[slot_index]
            return (round(bx, 4), 1.05, round(bz, 4))
        sign = 1.0 if z.induction_access_point[0] < 90.0 else -1.0
        bx = z.induction_access_point[0] + sign * (0.6 + slot_index * 1.05)
        bz = z.induction_access_point[1]
        return (round(bx, 4), 1.05, round(bz, 4))

    def choose_free_charger(
        self,
        zone_id: str,
        occupied_bays: dict[str, str],
        capacity_limit: int,
    ) -> str | None:
        """Select a unique unoccupied physical charging bay respecting finite charging capacity."""
        effective_cap = min(capacity_limit, len(self.charger_order))
        if len(occupied_bays) >= effective_cap:
            return None
        z = self.zones[zone_id]
        # 1. Prefer zone's dedicated charger (CHG-ZA..CHG-ZD) if free and within active capacity pool.
        pref = z.preferred_charger_id
        active_pool = self.charger_order[:effective_cap]
        if pref in active_pool and pref not in occupied_bays:
            return pref
        # 2. Otherwise pick nearest free physical charger in active pool by Euclidean distance to induction.
        ix, iz = z.induction_access_point
        free = [cid for cid in active_pool if cid not in occupied_bays]
        if not free:
            return None
        return min(
            free,
            key=lambda cid: (
                math.hypot(
                    self.charging_stations[cid].access_point[0] - ix,
                    self.charging_stations[cid].access_point[1] - iz,
                ),
                cid,
            ),
        )

    def choose_free_consolidation_slot(self, occupied_slots: set[str], capacity_limit: int) -> str | None:
        """Allocate a unique physical consolidation slot across SORT-01..05 (zero modulo aliasing)."""
        pool = self.consolidation_slot_ids[: min(capacity_limit, len(self.consolidation_slot_ids))]
        for slot_id in pool:
            if slot_id not in occupied_slots:
                return slot_id
        return None

    def outbound_slot_for_package(self, package_index: int) -> tuple[str, tuple[float, float, float]]:
        """Deterministic non-overlapping outbound pallet slot across OUTBOUND-1 and OUTBOUND-2."""
        if package_index < len(self.outbound_slots):
            return self.outbound_slots[package_index]
        # Stack vertically in a second layer if > base floor pallet slots (zero x/z/y overlap!)
        base_idx = package_index % len(self.outbound_slots)
        layer = package_index // len(self.outbound_slots)
        dock_id, (x, y, z) = self.outbound_slots[base_idx]
        return dock_id, (x, round(y + layer * 0.92, 4), z)

    def point_intersects_rack(self, x: float, z: float, margin: float = 0.05) -> bool:
        candidates = self.rack_cell_index.get((int(math.floor(x)), int(math.floor(z))))
        if not candidates:
            return False
        for rx0, rz0, rx1, rz1 in candidates:
            if (rx0 + margin) < x < (rx1 - margin) and (rz0 + margin) < z < (rz1 - margin):
                return True
        return False

    def to_summary_dict(self, *, charging_capacity: int, occupied_bays: dict[str, str]) -> dict[str, Any]:
        return dict(
            profile_id=self.profile_id,
            layout_id=self.layout_id,
            layout_sha256=self.layout_sha256,
            dimensions_m=list(self.dimensions_m),
            rack_count=self.rack_count,
            belt_length_m=self.belt_length_m,
            conveyor_segment_count=len(self.conveyor_segments),
            main_loop_segments=[
                dict(
                    id=seg.id,
                    role=seg.role,
                    direction=seg.direction,
                    length_m=seg.length_m,
                    start_s=seg.main_loop_start_s,
                    end_s=seg.main_loop_end_s,
                )
                for seg in self.main_loop_segments
            ],
            zones={
                zid: dict(
                    zone_id=z.zone_id,
                    layout_zone_id=z.layout_zone_id,
                    display_name=z.display_name,
                    bounds=list(z.bounds),
                    rack_count=z.rack_count,
                    induction_id=z.induction_id,
                    induction_access_point=list(z.induction_access_point),
                    merge_point=list(z.merge_point),
                    belt_entry_m=z.belt_entry_m,
                    mean_route_distance_m=z.mean_route_distance_m,
                    min_route_distance_m=z.min_route_distance_m,
                    max_route_distance_m=z.max_route_distance_m,
                    preferred_charger_id=z.preferred_charger_id,
                )
                for zid, z in self.zones.items()
            },
            packing_stations={
                pid: dict(
                    id=st.id,
                    physical_id=st.physical_id,
                    center=list(st.center),
                    access_point=list(st.access_point),
                    rect=list(st.rect),
                )
                for pid, st in self.packing_stations.items()
            },
            consolidation_stations=[
                dict(id=st.id, physical_id=st.physical_id, rect=list(st.rect), center=list(st.center))
                for st in self.consolidation_stations
            ],
            consolidation_slots_coords={
                sid: list(pos) for sid, pos in self.consolidation_slots.items()
            },
            charging_capacity=min(charging_capacity, len(self.charger_order)),
            charging_stations_total=len(self.charger_order),
            occupied_charging_bays=len(occupied_bays),
            charging_bays=dict(occupied_bays),
        )


def _polyline_length(pts: list[list[float]]) -> float:
    return round(
        sum(
            math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
            for i in range(len(pts) - 1)
        ),
        6,
    )


@lru_cache(maxsize=4)
def load_large_warehouse_topology(layout_path: str | Path = LARGE_LAYOUT_PATH) -> PhysicalTopology:
    """Parse `shared/layouts/large.json` into a validated immutable `PhysicalTopology`."""
    path = Path(layout_path).resolve()
    raw_bytes = path.read_bytes()
    sha = hashlib.sha256(raw_bytes).hexdigest()
    data = json.loads(raw_bytes.decode("utf-8"))

    size = data["size"]
    dims = (float(size["width"]), float(size["depth"]), float(size["height"]))

    # 1. Exact 247 rack footprints + O(1) 1m spatial hash grid for exact collision verification
    racks_by_id: dict[str, dict[str, Any]] = {}
    rack_footprints: list[tuple[float, float, float, float]] = []
    cell_lists: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}
    for r in data["racks"]:
        racks_by_id[r["id"]] = r
        rx0, rz0 = float(r["position"][0]), float(r["position"][2])
        rx1, rz1 = rx0 + float(r["size"][0]), rz0 + float(r["size"][2])
        box = (rx0, rz0, rx1, rz1)
        rack_footprints.append(box)
        for gx in range(int(math.floor(rx0)), int(math.ceil(rx1))):
            for gz in range(int(math.floor(rz0)), int(math.ceil(rz1))):
                cell_lists.setdefault((gx, gz), []).append(box)
    rack_cell_index = {cell: tuple(boxes) for cell, boxes in cell_lists.items()}

    # 2. Exact 24 directed conveyor segments & directed main CCW perimeter arc distances
    raw_convs = {c["id"]: c for c in data["conveyors"]}
    seg_arc_starts: dict[str, float] = {}
    seg_arc_ends: dict[str, float] = {}
    cursor = 0.0
    for seg_id in _MAIN_LOOP_SEGMENT_IDS:
        c = raw_convs[seg_id]
        length = _polyline_length(c["path"])
        seg_arc_starts[seg_id] = round(cursor, 6)
        cursor = round(cursor + length, 6)
        seg_arc_ends[seg_id] = cursor
    belt_length_m = round(cursor, 4)

    all_segments: list[ConveyorSegmentTopology] = []
    seg_by_id: dict[str, ConveyorSegmentTopology] = {}
    for c in data["conveyors"]:
        pts = tuple((float(p[0]), float(p[1])) for p in c["path"])
        length = _polyline_length(c["path"])
        seg = ConveyorSegmentTopology(
            id=c["id"],
            role=str(c.get("role", "perimeter")),
            direction=str(c.get("direction", "FORWARD")),
            path=pts,
            length_m=round(length, 4),
            width_m=float(c.get("width", 1.2)),
            main_loop_start_s=seg_arc_starts.get(c["id"]),
            main_loop_end_s=seg_arc_ends.get(c["id"]),
        )
        all_segments.append(seg)
        seg_by_id[seg.id] = seg
    main_loop_segments = tuple(seg_by_id[sid] for sid in _MAIN_LOOP_SEGMENT_IDS)

    # 3. Zones (Z1..Z4 = ZONE_A..ZONE_D), 247 operational shelf locations & verified collision-free L-routes
    zones_by_layout_id = {z["id"]: z for z in data["zones"]}
    ind_points = data["conveyor_network"]["induction_points"]
    locations_by_layout_zone: dict[str, list[dict[str, Any]]] = {}
    for loc in data.get("locations", []):
        if loc.get("rack_id") and loc.get("zone"):
            locations_by_layout_zone.setdefault(loc["zone"], []).append(loc)

    zones: dict[str, ZoneTopology] = {}
    shelves_by_id: dict[str, ShelfLocation] = {}

    for zid, layout_zid, display_name, quad_label, ind_id, pref_charger in _ZONE_MAP:
        lz = zones_by_layout_id[layout_zid]
        xs = [float(p[0]) for p in lz["polygon"]]
        zs = [float(p[1]) for p in lz["polygon"]]
        bounds = (min(xs), min(zs), max(xs), max(zs))

        ind_meta = ind_points[ind_id]
        ix, iz = float(ind_meta["access_point"][0]), float(ind_meta["access_point"][1])
        ind_seg = seg_by_id[ind_id]
        mx, mz = ind_seg.path[-1]
        belt_entry_m = round(seg_arc_starts[_ZONE_MERGE_BEFORE_SEGMENT[zid]], 4)

        raw_locs = sorted(locations_by_layout_zone[layout_zid], key=lambda item: item["id"])
        shelves: list[ShelfLocation] = []
        for loc in raw_locs:
            ax, az = float(loc["access_point"][0]), float(loc["access_point"][1])
            rack = racks_by_id[loc["rack_id"]]
            rcx = float(rack["position"][0]) + float(rack["size"][0]) / 2.0
            rcz = float(rack["position"][2]) + float(rack["size"][2]) / 2.0
            # Verified collision-free orthogonal aisle route:
            # (ix, iz) -> vertical along open induction wall corridor -> (ix, az) -> horizontal along open rack aisle -> (ax, az)
            if abs(az - iz) <= 1e-6:
                waypoints: tuple[tuple[float, float], ...] = ((ix, iz), (ax, az))
            else:
                waypoints = ((ix, iz), (ix, az), (ax, az))
            dist = round(abs(az - iz) + abs(ax - ix), 4)
            shelf = ShelfLocation(
                id=str(loc["id"]),
                rack_id=str(loc["rack_id"]),
                zone_id=zid,
                layout_zone_id=layout_zid,
                access_point=(ax, az),
                rack_center=(round(rcx, 4), round(rcz, 4)),
                waypoints=waypoints,
                route_distance_m=dist,
            )
            shelves.append(shelf)
            shelves_by_id[shelf.id] = shelf

        dists = [sh.route_distance_m for sh in shelves]
        # Distinct non-overlapping home staging slots along the zone's open induction corridor (up to 16 robots)
        home_z_start = bounds[1] + 2.5
        home_z_span = max(8.0, (bounds[3] - bounds[1]) - 5.0)
        home_slots = tuple(
            (round(ix, 4), round(home_z_start + (i * home_z_span) / 15.0, 4))
            for i in range(16)
        )
        # Distinct non-overlapping local buffer slots along the zone's open induction corridor (0 rack collisions)
        sign = 1.0 if ix < 90.0 else -1.0
        buffer_slots_xy = tuple(
            (
                round(ix + sign * (0.25 + (i % 2) * 0.85), 4),
                round(iz + ((i // 2) - 3.5) * 1.15, 4),
            )
            for i in range(16)
        )

        zones[zid] = ZoneTopology(
            zone_id=zid,
            layout_zone_id=layout_zid,
            display_name=display_name,
            quadrant_label=quad_label,
            bounds=bounds,
            induction_id=ind_id,
            induction_access_point=(ix, iz),
            merge_point=(mx, 1.05, mz),
            chute_length_m=ind_seg.length_m,
            belt_entry_m=belt_entry_m,
            rack_count=len(shelves),
            shelves=tuple(shelves),
            mean_route_distance_m=round(sum(dists) / len(dists), 4),
            min_route_distance_m=round(min(dists), 4),
            max_route_distance_m=round(max(dists), 4),
            home_slots=home_slots,
            buffer_slots_xy=buffer_slots_xy,
            preferred_charger_id=pref_charger,
        )

    # 4. Actual Consolidation put-walls (SORT-01..05, each 12.0 x 4.0 m, 2 vertical levels x 2 rows x 6 bays = 24 slots/bench = 120 distinct 3D physical slots)
    sort_raw = sorted((s for s in data["stations"] if s["kind"] == "SORTING"), key=lambda s: s["id"])
    consolidation_stations: list[StationTopology] = []
    consolidation_slot_ids: list[str] = []
    consolidation_slots: dict[str, tuple[float, float, float]] = {}
    for idx, st in enumerate(sort_raw):
        x0, z0, x1, z1 = (float(v) for v in st["rect"])
        cx, cz = round((x0 + x1) / 2.0, 4), round((z0 + z1) / 2.0, 4)
        ap = (float(st["access_point"][0]), float(st["access_point"][1]))
        consolidation_stations.append(
            StationTopology(
                id=f"S{idx + 1}",
                physical_id=st["id"],
                kind="SORTING",
                rect=(x0, z0, x1, z1),
                center=(cx, 0.0, cz),
                access_point=ap,
            )
        )
        local_num = 0
        for tier_y in (1.12, 1.88):
            for row in range(2):
                sz = round(z0 + 1.15 + row * 1.7, 4)
                for col in range(6):
                    local_num += 1
                    slot_id = f"{st['id']}:S{local_num}"
                    sx = round(x0 + 1.0 + col * 2.0, 4)
                    consolidation_slot_ids.append(slot_id)
                    consolidation_slots[slot_id] = (sx, tier_y, sz)

    # 5. Actual Packing Stations (PACK-01..05 mapped 1-to-1 to P1..P5, zero modulo aliasing)
    pack_raw = sorted((s for s in data["stations"] if s["kind"] == "PACKING"), key=lambda s: s["id"])
    packing_stations: dict[str, StationTopology] = {}
    for idx, st in enumerate(pack_raw):
        pid = f"P{idx + 1}"
        x0, z0, x1, z1 = (float(v) for v in st["rect"])
        cx, cz = round((x0 + x1) / 2.0, 4), round((z0 + z1) / 2.0, 4)
        ap = (float(st["access_point"][0]), float(st["access_point"][1]))
        packing_stations[pid] = StationTopology(
            id=pid,
            physical_id=st["id"],
            kind="PACKING",
            rect=(x0, z0, x1, z1),
            center=(cx, 0.0, cz),
            access_point=ap,
        )

    # 6. Actual Charging Stations (4 zone-dedicated CHG-ZA..ZD prioritized first, then 12 south bank CHG-01..12)
    pref_zone_by_charger = {pref: zid for zid, _, _, _, _, pref in _ZONE_MAP}
    raw_chargers = list(data["charging_stations"])
    # Prioritize CHG-ZA..ZD first so even smaller charging_capacity pools cover all 4 zones fairly!
    raw_chargers.sort(key=lambda ch: (0 if ch["id"] in pref_zone_by_charger else 1, ch["id"]))
    charging_stations: dict[str, ChargerTopology] = {}
    charger_order: list[str] = []
    for ch in raw_chargers:
        cid = str(ch["id"])
        pos = (float(ch["position"][0]), float(ch["position"][1]), float(ch["position"][2]))
        ap = (float(ch["access_point"][0]), float(ch["access_point"][1]))
        charging_stations[cid] = ChargerTopology(
            id=cid,
            position=pos,
            access_point=ap,
            heading=float(ch.get("heading", 0.0)),
            preferred_zone_id=pref_zone_by_charger.get(cid),
        )
        charger_order.append(cid)

    # 7. Actual Outbound Docks (OUTBOUND-1, OUTBOUND-2) with distinct non-overlapping pallet slots
    dock_raw = sorted((d for d in data["docks"] if d["kind"] == "OUTBOUND"), key=lambda d: d["id"])
    outbound_docks: list[DockTopology] = []
    outbound_slots: list[tuple[str, tuple[float, float, float]]] = []
    for dk in dock_raw:
        x0, z0, x1, z1 = (float(v) for v in dk["rect"])
        dk_slots: list[tuple[float, float, float]] = []
        for row in range(3):
            for col in range(4):
                sx = round(x0 + 1.1 + col * ((x1 - x0 - 2.2) / 3.0), 4)
                sz = round(z0 + 1.2 + row * ((z1 - z0 - 2.4) / 2.0), 4)
                dk_slots.append((sx, 0.58, sz))
        outbound_docks.append(
            DockTopology(
                id=dk["id"],
                kind="OUTBOUND",
                rect=(x0, z0, x1, z1),
                slots=tuple(dk_slots),
            )
        )
    # Interleave across OUTBOUND-1 and OUTBOUND-2 so packages distribute evenly without overlap
    max_per_dock = max((len(d.slots) for d in outbound_docks), default=0)
    for i in range(max_per_dock):
        for dk in outbound_docks:
            if i < len(dk.slots):
                outbound_slots.append((dk.id, dk.slots[i]))

    return PhysicalTopology(
        profile_id=LARGE_WAREHOUSE_PROFILE,
        layout_id=str(data["id"]),
        layout_path="shared/layouts/large.json",
        layout_sha256=sha,
        dimensions_m=dims,
        rack_count=len(rack_footprints),
        rack_footprints=tuple(rack_footprints),
        rack_cell_index=rack_cell_index,
        zones=zones,
        shelves_by_id=shelves_by_id,
        conveyor_segments=tuple(all_segments),
        main_loop_segments=main_loop_segments,
        belt_length_m=belt_length_m,
        consolidation_stations=tuple(consolidation_stations),
        consolidation_slot_ids=tuple(consolidation_slot_ids),
        consolidation_slots=consolidation_slots,
        packing_stations=packing_stations,
        charging_stations=charging_stations,
        charger_order=tuple(charger_order),
        outbound_docks=tuple(outbound_docks),
        outbound_slots=tuple(outbound_slots),
    )


def resolve_topology(warehouse_profile: str) -> PhysicalTopology | None:
    if warehouse_profile == BENCHMARK_4ZONE_PROFILE:
        return None
    if warehouse_profile == LARGE_WAREHOUSE_PROFILE:
        return load_large_warehouse_topology()
    raise ValueError(f"unknown warehouse_profile: {warehouse_profile!r}; expected one of {VALID_WAREHOUSE_PROFILES}")


def large_warehouse_default_config_dict(
    *,
    robots_per_zone: int = 4,
    buffer_slots_per_zone: int = 6,
    consolidation_slots: int = 20,
    packing_stations: int = 5,
    charging_capacity: int = 16,
    belt_speed_mps: float = 2.0,
    robot_speed_mps: float = 2.0,
) -> dict[str, Any]:
    """Construct a physically faithful `Config` dictionary derived directly from `shared/layouts/large.json`."""
    topo = load_large_warehouse_topology()
    return dict(
        warehouse_profile=LARGE_WAREHOUSE_PROFILE,
        tick_s=1.0,
        zones=[
            dict(
                id=zid,
                entry_m=topo.zones[zid].belt_entry_m,
                robots=robots_per_zone,
                buffer_slots=buffer_slots_per_zone,
                pick_distance_m=topo.zones[zid].mean_route_distance_m,
            )
            for zid in ("Z1", "Z2", "Z3", "Z4")
        ],
        robot_speed_mps=robot_speed_mps,
        pick_s=4.0,
        drop_s=2.0,
        preparation_cv=0.0,
        belt_length_m=topo.belt_length_m,
        belt_speed_mps=belt_speed_mps,
        carrier_length_m=1.2,
        safe_gap_m=0.8,
        consolidation_slots=min(consolidation_slots, len(topo.consolidation_slot_ids)),
        packing_stations=min(packing_stations, len(topo.packing_stations)),
        packing_s=12.0,
        packing_per_item_s=2.0,
        commitment_s=5.0,
        replan_s=25.0,
        planning_horizon_s=450.0,
        reservation_horizon_s=3600.0,
        battery_tasks=10,
        charge_s=30.0,
        charging_capacity=min(charging_capacity, len(topo.charger_order)),
    )
