"""Physical Warehouse Topology Parser & Collision-Free Aisle Router.

Reads `shared/layouts/large.json` (180x120x14m, 247 racks, 523.7m perimeter
conveyor, 5 sorting benches, 5 packing stations, 16 charging stations) and
computes clean rack pick positions, aisle waypoints, and continuous conveyor
world coordinates.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]
LAYOUT_PATH = APP_ROOT / "shared" / "layouts" / "large.json"

LAYOUT_ZONE_TO_ID = {
    "ZONE_A": "Z1",
    "ZONE_B": "Z2",
    "ZONE_C": "Z3",
    "ZONE_D": "Z4",
}

ZONE_META: dict[str, dict[str, Any]] = {
    "Z1": {
        "layout_zone": "ZONE_A",
        "name": "Zone 1 · Hassas Toplama",
        "side": "west",
        "corridor_x": 3.0,
        "induction_pt": (3.0, 20.5),
        "merge_pt": (-4.0, 0.96, 20.5),
        "bounds": (2.0, 15.0, 86.0, 57.0),
    },
    "Z2": {
        "layout_zone": "ZONE_B",
        "name": "Zone 2 · Ağır Palet & Yük",
        "side": "east",
        "corridor_x": 177.0,
        "induction_pt": (177.0, 20.5),
        "merge_pt": (184.0, 0.96, 20.5),
        "bounds": (94.0, 15.0, 178.0, 57.0),
    },
    "Z3": {
        "layout_zone": "ZONE_C",
        "name": "Zone 3 · Hızlı Akış",
        "side": "west",
        "corridor_x": 3.0,
        "induction_pt": (3.0, 92.5),
        "merge_pt": (-4.0, 0.96, 92.5),
        "bounds": (2.0, 57.0, 86.0, 99.0),
    },
    "Z4": {
        "layout_zone": "ZONE_D",
        "name": "Zone 4 · Çoklu-SKU",
        "side": "east",
        "corridor_x": 177.0,
        "induction_pt": (177.0, 92.5),
        "merge_pt": (184.0, 0.96, 92.5),
        "bounds": (94.0, 57.0, 178.0, 99.0),
    },
}

# Directed perimeter conveyor polyline running clockwise around the 180x120m hall:
# East-South (IND-D: 184,92.5) -> East-North (IND-B: 184,20.5) -> North-East (184,-4)
# -> North-West (-4,-4) -> West-North (IND-A: -4,20.5) -> West-South (IND-C: -4,92.5)
# -> South-West (-4,124) -> South Exit to Consolidation (104,124) -> (104,119)
MAIN_BELT_POLYLINE: list[tuple[float, float]] = [
    (184.0, 92.5),
    (184.0, 20.5),
    (184.0, -4.0),
    (-4.0, -4.0),
    (-4.0, 20.5),
    (-4.0, 92.5),
    (-4.0, 124.0),
    (104.0, 124.0),
    (104.0, 118.5),
]


@dataclass(frozen=True)
class RackPickSpot:
    rack_id: str
    zone_id: str
    pick_x: float
    pick_z: float
    aisle_z: float


@dataclass(frozen=True)
class PackingBay:
    id: str
    physical_id: str
    world_pos: tuple[float, float, float]


@dataclass(frozen=True)
class ChargerBay:
    id: str
    zone_id: str
    world_pos: tuple[float, float, float]


class WarehouseTopology:
    def __init__(self, layout_path: Path = LAYOUT_PATH) -> None:
        raw = json.loads(layout_path.read_text(encoding="utf-8"))
        self.layout_id: str = raw.get("id", "waretwin-large")
        self.width: float = float(raw["size"]["width"])
        self.depth: float = float(raw["size"]["depth"])
        self.height: float = float(raw["size"]["height"])
        self.rack_count: int = len(raw.get("racks", []))

        # Compute cumulative polyline segments for continuous 523.7m perimeter conveyor
        self.belt_segments: list[tuple[float, float, float, float, float, float]] = []
        cum = 0.0
        for i in range(len(MAIN_BELT_POLYLINE) - 1):
            ax, az = MAIN_BELT_POLYLINE[i]
            bx, bz = MAIN_BELT_POLYLINE[i + 1]
            length = math.hypot(bx - ax, bz - az)
            self.belt_segments.append((ax, az, bx, bz, length, cum))
            cum += length
        self.belt_length_m: float = round(cum, 1)

        # Exact entry distance along the directed loop for each zone
        self.zone_entry_m: dict[str, float] = {
            "Z4": 0.0,                                # (184, 92.5)
            "Z2": 72.0,                               # (184, 20.5)
            "Z1": 72.0 + 24.5 + 188.0 + 24.5,         # (-4, 20.5)  = 309.0m
            "Z3": 72.0 + 24.5 + 188.0 + 24.5 + 72.0,  # (-4, 92.5)  = 381.0m
        }

        # Group rack pick spots per zone strictly on open aisles adjacent to each rack
        self.zone_racks: dict[str, list[RackPickSpot]] = {"Z1": [], "Z2": [], "Z3": [], "Z4": []}
        for r in raw.get("racks", []):
            zid = LAYOUT_ZONE_TO_ID.get(r.get("zone", ""), "Z1")
            rx, _, rz = r["position"]
            sx, _, sz = r["size"]
            # Offset into the open East-West aisle just south of the rack face
            aisle_z = round(float(rz) + float(sz) * 0.5 + 1.45, 2)
            aisle_z = max(16.5, min(101.0, aisle_z))
            pick_x = max(6.0, min(174.0, float(rx)))
            self.zone_racks[zid].append(
                RackPickSpot(
                    rack_id=str(r["id"]),
                    zone_id=zid,
                    pick_x=round(pick_x, 2),
                    pick_z=aisle_z,
                    aisle_z=aisle_z,
                )
            )

        # Packing stations (P1..P5)
        self.packing_bays: list[PackingBay] = []
        pack_raw = [s for s in raw.get("stations", []) if s.get("kind") == "PACKING"]
        for idx, st in enumerate(pack_raw[:5]):
            x0, z0, x1, z1 = st["rect"]
            self.packing_bays.append(
                PackingBay(
                    id=f"P{idx + 1}",
                    physical_id=str(st["id"]),
                    world_pos=(round((x0 + x1) / 2, 2), 0.0, round((z0 + z1) / 2, 2)),
                )
            )

        # Consolidation slot coordinates across SORT-01..05
        self.consolidation_coords: list[tuple[str, tuple[float, float, float]]] = []
        sort_raw = [s for s in raw.get("stations", []) if s.get("kind") == "SORTING"]
        slot_num = 1
        for st in sort_raw:
            x0, z0, x1, z1 = st["rect"]
            cols = max(3, int((x1 - x0) / 1.4))
            for row in range(2):
                for col in range(cols):
                    sx = x0 + 0.7 + col * ((x1 - x0 - 1.4) / max(1, cols - 1))
                    sz = z0 + 0.65 + row * max(0.8, (z1 - z0 - 1.3))
                    self.consolidation_coords.append(
                        (f"CS-{slot_num:03d}", (round(sx, 2), 1.02, round(sz, 2)))
                    )
                    slot_num += 1

        # Outbound dock dispatch coordinates
        self.outbound_docks: list[tuple[str, tuple[float, float, float]]] = []
        for d in raw.get("docks", []):
            if d.get("kind") == "OUTBOUND":
                x0, z0, x1, z1 = d["rect"]
                self.outbound_docks.append((str(d["id"]), (round((x0 + x1) / 2, 2), 0.35, round((z0 + z1) / 2, 2))))

        # Charging bays
        self.chargers: list[ChargerBay] = []
        for chg in raw.get("charging_stations", []):
            zid = LAYOUT_ZONE_TO_ID.get(chg.get("zone", ""), "Z1")
            px, _, pz = chg["position"]
            self.chargers.append(ChargerBay(id=str(chg["id"]), zone_id=zid, world_pos=(float(px), 0.0, float(pz))))

    def sample_belt(self, distance_m: float) -> tuple[tuple[float, float, float], float]:
        """Return world (x, y, z) and yaw radians along the directed perimeter conveyor."""
        d = max(0.0, min(self.belt_length_m, distance_m))
        for ax, az, bx, bz, length, start in self.belt_segments:
            if d <= start + length + 1e-6:
                u = (d - start) / max(1e-6, length)
                x = ax + (bx - ax) * u
                z = az + (bz - az) * u
                yaw = -math.atan2(bz - az, bx - ax)
                return (round(x, 3), 0.96, round(z, 3)), round(yaw, 4)
        lx, lz = MAIN_BELT_POLYLINE[-1]
        return (lx, 0.96, lz), 0.0

    def build_aisle_waypoints(
        self, start: tuple[float, float], goal: tuple[float, float], zone_id: str
    ) -> list[tuple[float, float]]:
        """Build a rack-free orthogonal path via the zone's perimeter service corridor."""
        corridor_x = float(ZONE_META[zone_id]["corridor_x"])
        sx, sz = start
        gx, gz = goal
        if abs(sz - gz) < 0.8:
            return [(gx, gz)]
        pts: list[tuple[float, float]] = []
        if abs(sx - corridor_x) > 0.6:
            pts.append((corridor_x, sz))
        pts.append((corridor_x, gz))
        if abs(gx - corridor_x) > 0.6:
            pts.append((gx, gz))
        return pts
