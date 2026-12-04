"""Pure Physical Multi-Zone Warehouse Simulator (Standalone Core).

Models only the physical warehouse mechanics — zero embedded optimization
heuristics (no GWO, no Local Search, no external benchmark policies):
  - 4 specialized zones (Z1..Z4) with heterogeneous robot fleet
  - Collision-free orthogonal aisle navigation to real rack pick spots
  - Local zone buffer capacities & whole-order consolidation admission
  - Shared 523.7m perimeter conveyor with hard safe-headway spacing
  - Complete-order packing stations (P1..P5) & outbound dock dispatch
  - Battery charging cycles & live equipment disruptions (robot/belt/packing)

Uses a fine `tick_s = 0.2s` physics step for silky-smooth real-time motion.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import random
from typing import Any

from topology import ZONE_META, WarehouseTopology


@dataclass
class SimConfig:
    tick_s: float = 0.2
    robots_per_zone: int = 4
    buffer_slots_per_zone: int = 6
    consolidation_slots: int = 24
    packing_stations: int = 5
    robot_speed_mps: float = 2.6
    pick_s: float = 4.0
    drop_s: float = 2.0
    belt_speed_mps: float = 2.4
    carrier_length_m: float = 1.2
    safe_gap_m: float = 2.0
    packing_base_s: float = 7.0
    packing_per_item_s: float = 1.8
    arrival_interval_s: float = 14.0
    battery_tasks: int = 12
    charge_s: float = 18.0
    seed: int = 2026

    def to_dict(self) -> dict[str, Any]:
        return {
            "tick_s": self.tick_s,
            "robots_per_zone": self.robots_per_zone,
            "buffer_slots_per_zone": self.buffer_slots_per_zone,
            "consolidation_slots": self.consolidation_slots,
            "packing_stations": self.packing_stations,
            "robot_speed_mps": self.robot_speed_mps,
            "belt_length_m": 0.0,  # populated by engine snapshot
            "belt_speed_mps": self.belt_speed_mps,
            "carrier_length_m": self.carrier_length_m,
            "safe_gap_m": self.safe_gap_m,
            "arrival_interval_s": self.arrival_interval_s,
            "battery_tasks": self.battery_tasks,
            "seed": self.seed,
        }


@dataclass
class SimOrder:
    id: str
    arrival_s: float
    due_s: float
    item_ids: list[str]
    status: str = "CREATED"
    admitted: bool = False
    packing_station_id: str | None = None
    completed_s: float | None = None


@dataclass
class SimItem:
    id: str
    order_id: str
    zone_id: str
    rack_id: str
    pick_pos: tuple[float, float]
    location: str = "SHELF"


@dataclass
class SimTask:
    id: str
    order_id: str
    item_id: str
    zone_id: str
    rack_id: str
    pick_pos: tuple[float, float]
    status: str = "QUEUED"  # QUEUED | ASSIGNED | PICKED | DONE
    robot_id: str | None = None


@dataclass
class SimRobot:
    id: str
    zone_id: str
    lane: int
    x: float
    z: float
    heading: float = 0.0
    state: str = "IDLE"  # IDLE | MOVING_TO_PICK | PICKING | CARRYING | DROPPING | CHARGING | FAILED
    task_id: str | None = None
    waypoints: list[tuple[float, float]] = field(default_factory=list)
    phase_timer_s: float = 0.0
    failed_until_s: float | None = None
    jobs_since_charge: int = 0
    charger_id: str | None = None


@dataclass
class SimCarrier:
    id: str
    item_id: str
    order_id: str
    zone_id: str
    task_id: str
    state: str = "READY"  # READY | ON_BELT | CONSOLIDATION | PACKING | CONSUMED
    position_m: float = 0.0
    buffer_slot_idx: int = 0
    consolidation_slot_id: str | None = None
    world_pos: tuple[float, float, float] = (0.0, 0.96, 0.0)
    world_yaw: float = 0.0


@dataclass
class SimPackingStation:
    id: str
    physical_id: str
    world_pos: tuple[float, float, float]
    order_id: str | None = None
    remaining_s: float = 0.0
    failed_until_s: float | None = None


class WarehouseSimulator:
    """Clean standalone physical warehouse simulator."""

    def __init__(self, topology: WarehouseTopology, config: SimConfig | None = None) -> None:
        self.topo = topology
        self.cfg = config or SimConfig()
        self.rng = random.Random(self.cfg.seed)

        self.tick: int = 0
        self.time_s: float = 0.0
        self.next_order_seq: int = 1
        self.next_arrival_s: float = 0.4

        self.belt_stopped_until_s: float | None = None
        self.orders: dict[str, SimOrder] = {}
        self.items: dict[str, SimItem] = {}
        self.tasks: dict[str, SimTask] = {}
        self.robots: dict[str, SimRobot] = {}
        self.carriers: dict[str, SimCarrier] = {}
        self.packages: list[dict[str, Any]] = []
        self.packing: list[SimPackingStation] = []

        # Consolidation state: order_id -> list of reserved slot_ids
        self.consolidation_reserved: dict[str, list[str]] = {}
        self.free_consolidation_slots: list[str] = [
            sid for sid, _ in self.topo.consolidation_coords[: self.cfg.consolidation_slots]
        ]
        self.slot_coords: dict[str, tuple[float, float, float]] = dict(self.topo.consolidation_coords)
        self.occupied_chargers: dict[str, str] = {}  # charger_id -> robot_id

        self._init_resources()
        # Seed initial orders so warehouse comes alive immediately
        self._spawn_order(zones=["Z1", "Z2", "Z4"])
        self._spawn_order(zones=["Z1", "Z3"])
        self._spawn_order(zones=["Z2", "Z3", "Z4"])

    def _init_resources(self) -> None:
        for zid in ("Z1", "Z2", "Z3", "Z4"):
            meta = ZONE_META[zid]
            ix, iz = meta["induction_pt"]
            side_sign = 1.0 if meta["side"] == "west" else -1.0
            for idx in range(self.cfg.robots_per_zone):
                rid = f"{zid}-R{idx + 1}"
                rx = ix + side_sign * (1.2 + (idx % 2) * 1.6)
                rz = iz + (idx - (self.cfg.robots_per_zone - 1) / 2) * 2.2
                self.robots[rid] = SimRobot(
                    id=rid,
                    zone_id=zid,
                    lane=idx,
                    x=round(rx, 2),
                    z=round(rz, 2),
                    heading=0.0 if side_sign > 0 else math.pi,
                )

        for bay in self.topo.packing_bays[: self.cfg.packing_stations]:
            self.packing.append(
                SimPackingStation(id=bay.id, physical_id=bay.physical_id, world_pos=bay.world_pos)
            )

    @property
    def belt_stopped(self) -> bool:
        return self.belt_stopped_until_s is not None and self.time_s < self.belt_stopped_until_s

    def _spawn_order(self, zones: list[str] | None = None, due_after_s: float = 360.0) -> SimOrder:
        oid = f"O{self.next_order_seq:04d}"
        self.next_order_seq += 1

        if not zones:
            k = self.rng.choices([1, 2, 3, 4], weights=[0.18, 0.36, 0.30, 0.16])[0]
            zones = self.rng.sample(["Z1", "Z2", "Z3", "Z4"], k=k)

        item_ids: list[str] = []
        for idx, zid in enumerate(zones):
            racks = self.topo.zone_racks.get(zid) or self.topo.zone_racks["Z1"]
            spot = self.rng.choice(racks)
            iid = f"{oid}:I{idx + 1}"
            tid = f"T:{iid}"
            self.items[iid] = SimItem(
                id=iid,
                order_id=oid,
                zone_id=zid,
                rack_id=spot.rack_id,
                pick_pos=(spot.pick_x, spot.pick_z),
            )
            self.tasks[tid] = SimTask(
                id=tid,
                order_id=oid,
                item_id=iid,
                zone_id=zid,
                rack_id=spot.rack_id,
                pick_pos=(spot.pick_x, spot.pick_z),
            )
            item_ids.append(iid)

        order = SimOrder(
            id=oid,
            arrival_s=round(self.time_s, 2),
            due_s=round(self.time_s + due_after_s, 2),
            item_ids=item_ids,
        )
        self.orders[oid] = order
        return order

    def _zone_local_claims(self, zone_id: str) -> int:
        ready = sum(1 for c in self.carriers.values() if c.zone_id == zone_id and c.state == "READY")
        active = sum(
            1
            for r in self.robots.values()
            if r.zone_id == zone_id and r.state in ("MOVING_TO_PICK", "PICKING", "CARRYING", "DROPPING")
        )
        return ready + active

    def _advance_robot_along_path(self, robot: SimRobot, dt: float) -> bool:
        """Advance robot smoothly along its collision-free orthogonal waypoints. Returns True on arrival."""
        dist_budget = self.cfg.robot_speed_mps * dt
        while robot.waypoints and dist_budget > 1e-6:
            tx, tz = robot.waypoints[0]
            dx = tx - robot.x
            dz = tz - robot.z
            d = math.hypot(dx, dz)
            if d < 1e-4:
                robot.waypoints.pop(0)
                continue
            robot.heading = -math.atan2(dz, dx)
            if dist_budget >= d:
                robot.x = tx
                robot.z = tz
                dist_budget -= d
                robot.waypoints.pop(0)
            else:
                robot.x += (dx / d) * dist_budget
                robot.z += (dz / d) * dist_budget
                dist_budget = 0.0
        return len(robot.waypoints) == 0

    def _step_robots(self, dt: float) -> None:
        for r in self.robots.values():
            # Recover from failure
            if r.state == "FAILED":
                if r.failed_until_s is not None and self.time_s >= r.failed_until_s:
                    r.failed_until_s = None
                    r.state = "IDLE" if r.task_id is None else "MOVING_TO_PICK"
                continue

            # Battery charging recovery
            if r.state == "CHARGING":
                r.phase_timer_s -= dt
                if r.phase_timer_s <= 0:
                    if r.charger_id:
                        self.occupied_chargers.pop(r.charger_id, None)
                        r.charger_id = None
                    r.jobs_since_charge = 0
                    r.state = "IDLE"
                continue

            if r.state == "MOVING_TO_PICK":
                if self._advance_robot_along_path(r, dt):
                    r.state = "PICKING"
                    r.phase_timer_s = self.cfg.pick_s

            elif r.state == "PICKING":
                r.phase_timer_s -= dt
                if r.phase_timer_s <= 0 and r.task_id:
                    task = self.tasks[r.task_id]
                    task.status = "PICKED"
                    self.items[task.item_id].location = r.id
                    ix, iz = ZONE_META[r.zone_id]["induction_pt"]
                    r.waypoints = self.topo.build_aisle_waypoints((r.x, r.z), (ix, iz), r.zone_id)
                    r.state = "CARRYING"

            elif r.state == "CARRYING":
                if self._advance_robot_along_path(r, dt):
                    r.state = "DROPPING"
                    r.phase_timer_s = self.cfg.drop_s

            elif r.state == "DROPPING":
                r.phase_timer_s -= dt
                if r.phase_timer_s <= 0 and r.task_id:
                    task = self.tasks[r.task_id]
                    task.status = "DONE"
                    self._create_ready_carrier(task)
                    r.task_id = None
                    r.jobs_since_charge += 1
                    # Charge if battery threshold reached & charger available
                    if r.jobs_since_charge >= self.cfg.battery_tasks:
                        free_chg = next(
                            (c for c in self.topo.chargers if c.zone_id == r.zone_id and c.id not in self.occupied_chargers),
                            None,
                        )
                        if free_chg:
                            self.occupied_chargers[free_chg.id] = r.id
                            r.charger_id = free_chg.id
                            r.x, _, r.z = free_chg.world_pos
                            r.state = "CHARGING"
                            r.phase_timer_s = self.cfg.charge_s
                            continue
                    r.state = "IDLE"

        # Assign queued tasks to idle robots per zone (simple FIFO dispatch, respecting local buffer cap)
        for zid in ("Z1", "Z2", "Z3", "Z4"):
            idle_robots = [r for r in self.robots.values() if r.zone_id == zid and r.state == "IDLE"]
            if not idle_robots:
                continue
            queued = [t for t in self.tasks.values() if t.zone_id == zid and t.status == "QUEUED"]
            for r in idle_robots:
                if not queued:
                    break
                if self._zone_local_claims(zid) >= self.cfg.buffer_slots_per_zone:
                    break
                task = queued.pop(0)
                task.status = "ASSIGNED"
                task.robot_id = r.id
                r.task_id = task.id
                r.waypoints = self.topo.build_aisle_waypoints((r.x, r.z), task.pick_pos, zid)
                r.state = "MOVING_TO_PICK"
                order = self.orders[task.order_id]
                if order.status == "CREATED":
                    order.status = "IN_PROGRESS"

    def _create_ready_carrier(self, task: SimTask) -> None:
        zid = task.zone_id
        used_idx = {c.buffer_slot_idx for c in self.carriers.values() if c.zone_id == zid and c.state == "READY"}
        slot_idx = next((i for i in range(self.cfg.buffer_slots_per_zone) if i not in used_idx), 0)
        ix, iz = ZONE_META[zid]["induction_pt"]
        dx = 3.2 if ZONE_META[zid]["side"] == "west" else -3.2
        world = (round(ix + dx, 2), 0.92, round(iz + (slot_idx - 2) * 1.15, 2))
        cid = f"C:{task.item_id}"
        self.carriers[cid] = SimCarrier(
            id=cid,
            item_id=task.item_id,
            order_id=task.order_id,
            zone_id=zid,
            task_id=task.id,
            state="READY",
            position_m=self.topo.zone_entry_m[zid],
            buffer_slot_idx=slot_idx,
            world_pos=world,
        )
        self.items[task.item_id].location = f"BUFFER:{zid}"

    def _try_admit_order_consolidation(self, order_id: str) -> bool:
        """Whole-order consolidation admission: atomically reserve slots for all items of an order."""
        if order_id in self.consolidation_reserved:
            return True
        order = self.orders[order_id]
        needed = len(order.item_ids)
        if len(self.free_consolidation_slots) < needed:
            return False
        reserved = [self.free_consolidation_slots.pop(0) for _ in range(needed)]
        self.consolidation_reserved[order_id] = reserved
        order.admitted = True
        return True

    def _step_conveyor(self, dt: float) -> None:
        if self.belt_stopped:
            return

        headway_m = self.cfg.carrier_length_m + self.cfg.safe_gap_m

        # 1. Advance active ON_BELT carriers smoothly along the 523.7m perimeter loop
        on_belt = [c for c in self.carriers.values() if c.state == "ON_BELT"]
        for c in on_belt:
            c.position_m += self.cfg.belt_speed_mps * dt
            if c.position_m >= self.topo.belt_length_m:
                c.position_m = self.topo.belt_length_m
                c.state = "CONSOLIDATION"
                # Place into next free reserved consolidation slot for this order
                order_slots = self.consolidation_reserved.get(c.order_id, [])
                used_by_order = {
                    x.consolidation_slot_id
                    for x in self.carriers.values()
                    if x.order_id == c.order_id and x.consolidation_slot_id
                }
                slot_id = next((s for s in order_slots if s not in used_by_order), order_slots[0] if order_slots else None)
                c.consolidation_slot_id = slot_id
                if slot_id and slot_id in self.slot_coords:
                    c.world_pos = self.slot_coords[slot_id]
                c.world_yaw = 0.0
                self.items[c.item_id].location = "CONSOLIDATION"
            else:
                c.world_pos, c.world_yaw = self.topo.sample_belt(c.position_m)

        # 2. Release READY buffer carriers onto conveyor respecting safe headway & whole-order admission
        ready_carriers = [c for c in self.carriers.values() if c.state == "READY"]
        active_positions = [c.position_m for c in self.carriers.values() if c.state == "ON_BELT"]
        for c in ready_carriers:
            entry_m = self.topo.zone_entry_m[c.zone_id]
            # Check hard safe headway clearance around entry merge point
            if any(abs(pos - entry_m) < headway_m for pos in active_positions):
                continue
            if not self._try_admit_order_consolidation(c.order_id):
                continue
            c.state = "ON_BELT"
            c.position_m = entry_m
            c.world_pos, c.world_yaw = self.topo.sample_belt(entry_m)
            active_positions.append(entry_m)
            self.items[c.item_id].location = "ON_BELT"

    def _step_packing(self, dt: float) -> None:
        # Advance active packing jobs & recover failed stations
        for st in self.packing:
            if st.failed_until_s is not None:
                if self.time_s >= st.failed_until_s:
                    st.failed_until_s = None
                else:
                    continue
            if st.order_id:
                st.remaining_s -= dt
                if st.remaining_s <= 0:
                    order = self.orders[st.order_id]
                    order.status = "COMPLETED"
                    order.completed_s = round(self.time_s, 2)
                    # Mark carriers consumed & place completed sealed package at outbound dock
                    for c in self.carriers.values():
                        if c.order_id == order.id:
                            c.state = "CONSUMED"
                    for iid in order.item_ids:
                        self.items[iid].location = "PACKAGE"
                    dock_id, dock_pos = self.topo.outbound_docks[len(self.packages) % max(1, len(self.topo.outbound_docks))]
                    idx = len(self.packages)
                    pkg_pos = (
                        round(dock_pos[0] + ((idx % 6) - 2.5) * 0.9, 2),
                        round(0.35 + ((idx // 18) % 3) * 0.52, 2),
                        round(dock_pos[2] + (((idx // 6) % 3) - 1) * 0.85, 2),
                    )
                    self.packages.append(
                        {
                            "id": f"PKG:{order.id}",
                            "order_id": order.id,
                            "item_ids": list(order.item_ids),
                            "completed_s": order.completed_s,
                            "dock_id": dock_id,
                            "world_position": list(pkg_pos),
                        }
                    )
                    st.order_id = None
                    st.remaining_s = 0.0

        # Start packing ONLY when 100% of an order's items have arrived at CONSOLIDATION
        ready_orders = []
        for o in self.orders.values():
            if o.status in ("PACKING", "COMPLETED"):
                continue
            arrived_count = sum(1 for iid in o.item_ids if self.items[iid].location == "CONSOLIDATION")
            if arrived_count == len(o.item_ids):
                ready_orders.append(o)
            elif arrived_count > 0:
                o.status = "CONSOLIDATING"

        for st in self.packing:
            if not ready_orders:
                break
            if st.order_id is not None or (st.failed_until_s is not None and self.time_s < st.failed_until_s):
                continue
            order = ready_orders.pop(0)
            order.status = "PACKING"
            order.packing_station_id = st.id
            st.order_id = order.id
            st.remaining_s = self.cfg.packing_base_s + self.cfg.packing_per_item_s * len(order.item_ids)
            for c in self.carriers.values():
                if c.order_id == order.id:
                    c.state = "PACKING"
                    c.consolidation_slot_id = None
            # Release whole-order consolidation slots atomically on transfer to packing
            released = self.consolidation_reserved.pop(order.id, [])
            self.free_consolidation_slots.extend(released)

    def step(self, ticks: int = 1) -> None:
        dt = self.cfg.tick_s
        for _ in range(max(1, ticks)):
            self.tick += 1
            self.time_s = round(self.tick * dt, 3)

            # Continuous synthetic order arrivals
            if self.time_s >= self.next_arrival_s and len([o for o in self.orders.values() if o.status != "COMPLETED"]) < 18:
                self._spawn_order()
                self.next_arrival_s = self.time_s + self.cfg.arrival_interval_s

            self._step_robots(dt)
            self._step_conveyor(dt)
            self._step_packing(dt)

    def inject(self, kind: str, target: str | None, duration_s: float) -> None:
        dur = max(1.0, min(600.0, float(duration_s)))
        if kind == "BELT_STOP":
            self.belt_stopped_until_s = self.time_s + dur
        elif kind == "ROBOT_FAILURE":
            rob = self.robots.get(target or "") or next(iter(self.robots.values()))
            rob.state = "FAILED"
            rob.failed_until_s = self.time_s + dur
        elif kind == "PACKING_FAILURE":
            st = next((p for p in self.packing if p.id == target), self.packing[0])
            st.failed_until_s = self.time_s + dur
        else:
            raise ValueError(f"Unknown disruption kind: {kind}")

    def add_order(self, zones: list[str], due_after_s: float = 360.0) -> SimOrder:
        valid = [z for z in zones if z in ("Z1", "Z2", "Z3", "Z4")]
        return self._spawn_order(zones=valid or ["Z1", "Z2", "Z3", "Z4"], due_after_s=due_after_s)

    def snapshot(self) -> dict[str, Any]:
        completed = [o for o in self.orders.values() if o.status == "COMPLETED" and o.completed_s is not None]
        open_orders = [o for o in self.orders.values() if o.status != "COMPLETED"]
        mean_comp = (
            round(sum(o.completed_s - o.arrival_s for o in completed if o.completed_s is not None) / len(completed), 1)
            if completed
            else None
        )
        throughput_hr = round((len(completed) / max(1.0, self.time_s)) * 3600.0, 1) if self.time_s >= 10 else 0.0

        cfg_dict = self.cfg.to_dict()
        cfg_dict["belt_length_m"] = self.topo.belt_length_m

        reserved_total = sum(len(v) for v in self.consolidation_reserved.values())

        return {
            "tick": self.tick,
            "time_s": round(self.time_s, 2),
            "tick_s": self.cfg.tick_s,
            "config": cfg_dict,
            "belt": {
                "stopped": self.belt_stopped,
                "restore_at_s": round(self.belt_stopped_until_s, 1) if self.belt_stopped and self.belt_stopped_until_s else None,
            },
            "consolidation": {
                "reserved_slots": reserved_total,
                "capacity_slots": self.cfg.consolidation_slots,
            },
            "zones": [
                {
                    "id": zid,
                    "name": ZONE_META[zid]["name"],
                    "queued": sum(1 for t in self.tasks.values() if t.zone_id == zid and t.status == "QUEUED"),
                    "local_claims": self._zone_local_claims(zid),
                    "buffer_slots": self.cfg.buffer_slots_per_zone,
                }
                for zid in ("Z1", "Z2", "Z3", "Z4")
            ],
            "robots": [
                {
                    "id": r.id,
                    "zone_id": r.zone_id,
                    "lane": r.lane,
                    "state": r.state,
                    "task_id": r.task_id,
                    "position": [round(r.x, 3), 0.0, round(r.z, 3)],
                    "heading": round(r.heading, 4),
                    "jobs_since_charge": r.jobs_since_charge,
                    "failed_until_s": round(r.failed_until_s, 1) if r.failed_until_s else None,
                    "charger_id": r.charger_id,
                }
                for r in self.robots.values()
            ],
            "carriers": [
                {
                    "id": c.id,
                    "item_id": c.item_id,
                    "order_id": c.order_id,
                    "zone_id": c.zone_id,
                    "task_id": c.task_id,
                    "state": c.state,
                    "position_m": round(c.position_m, 2),
                    "buffer_slot_idx": c.buffer_slot_idx,
                    "consolidation_slot_id": c.consolidation_slot_id,
                    "world_position": list(c.world_pos),
                    "world_yaw": c.world_yaw,
                }
                for c in self.carriers.values()
                if c.state != "CONSUMED"
            ],
            "tasks": [
                {
                    "id": t.id,
                    "order_id": t.order_id,
                    "item_id": t.item_id,
                    "zone_id": t.zone_id,
                    "rack_id": t.rack_id,
                    "pick_pos": list(t.pick_pos),
                    "status": t.status,
                    "robot_id": t.robot_id,
                }
                for t in self.tasks.values()
                if t.status != "DONE"
            ],
            "orders": [
                {
                    "id": o.id,
                    "arrival_s": o.arrival_s,
                    "due_s": o.due_s,
                    "status": o.status,
                    "item_ids": o.item_ids,
                    "missing_count": sum(1 for iid in o.item_ids if self.items[iid].location not in ("CONSOLIDATION", "PACKAGE")),
                    "packing_station_id": o.packing_station_id,
                    "completed_s": o.completed_s,
                }
                for o in list(self.orders.values())[-40:]
            ],
            "packing": [
                {
                    "id": p.id,
                    "physical_id": p.physical_id,
                    "world_position": list(p.world_pos),
                    "order_id": p.order_id,
                    "remaining_s": round(max(0.0, p.remaining_s), 1),
                    "failed_until_s": round(p.failed_until_s, 1) if p.failed_until_s and self.time_s < p.failed_until_s else None,
                }
                for p in self.packing
            ],
            "packages": self.packages[-36:],
            "charging_bays": dict(self.occupied_chargers),
            "metrics": {
                "completed_orders": len(completed),
                "open_orders": len(open_orders),
                "mean_completion_s": mean_comp,
                "throughput_per_hour": throughput_hr,
                "on_belt_carriers": sum(1 for c in self.carriers.values() if c.state == "ON_BELT"),
                "rack_count": self.topo.rack_count,
            },
        }
