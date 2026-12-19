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

from collections import deque
import copy
from dataclasses import dataclass, field, replace
from itertools import islice
import math
import random
from typing import Any

from policies import DecisionPolicy, make_policy
from topology import ZONE_META, WarehouseTopology

ALLOWED_ROBOT_RULES = ("earliest_finish", "first_idle")
ALLOWED_GWO_BUDGET_MODES = ("wall", "iterations")
ALLOWED_DISRUPTION_SCENARIOS = (None, "standard")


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
    policy: str = "B1"
    robot_rule: str = "earliest_finish"
    event_log_limit: int = 20000
    decision_log_limit: int = 5000
    auto_orders: bool = True
    initial_orders: bool = True
    max_open_orders: int = 18
    gwo_population: int = 10
    gwo_iterations: int = 12
    gwo_time_budget_s: float = 1.5
    gwo_budget_mode: str = "wall"
    gwo_max_evaluations: int | None = None
    gwo_max_orders_in_plan: int = 40
    gwo_horizon_s: float = 120.0
    replan_interval_s: float = 30.0
    starvation_guard_s: float | None = None
    disruption_scenario: str | None = None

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
            "policy": self.policy,
            "robot_rule": self.robot_rule,
            "event_log_limit": self.event_log_limit,
            "decision_log_limit": self.decision_log_limit,
            "auto_orders": self.auto_orders,
            "initial_orders": self.initial_orders,
            "max_open_orders": self.max_open_orders,
            "gwo_population": self.gwo_population,
            "gwo_iterations": self.gwo_iterations,
            "gwo_time_budget_s": self.gwo_time_budget_s,
            "gwo_budget_mode": self.gwo_budget_mode,
            "gwo_max_evaluations": self.gwo_max_evaluations,
            "gwo_max_orders_in_plan": self.gwo_max_orders_in_plan,
            "gwo_horizon_s": self.gwo_horizon_s,
            "replan_interval_s": self.replan_interval_s,
            "starvation_guard_s": self.starvation_guard_s,
            "disruption_scenario": self.disruption_scenario,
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
        if self.cfg.robot_rule not in ALLOWED_ROBOT_RULES:
            allowed = ", ".join(ALLOWED_ROBOT_RULES)
            raise ValueError(f"Unknown robot_rule '{self.cfg.robot_rule}'. Allowed: {allowed}")
        if self.cfg.max_open_orders < 1 or self.cfg.max_open_orders > 500:
            raise ValueError(f"max_open_orders must be between 1 and 500, got {self.cfg.max_open_orders}")
        if self.cfg.gwo_budget_mode not in ALLOWED_GWO_BUDGET_MODES:
            allowed_modes = ", ".join(ALLOWED_GWO_BUDGET_MODES)
            raise ValueError(
                f"Unknown gwo_budget_mode '{self.cfg.gwo_budget_mode}'. Allowed: {allowed_modes}"
            )
        if self.cfg.disruption_scenario not in ALLOWED_DISRUPTION_SCENARIOS:
            raise ValueError(
                f"Unknown disruption_scenario '{self.cfg.disruption_scenario}'. Allowed: None, 'standard'"
            )
        if self.cfg.policy in ("B3", "P1", "P1g", "P1r"):
            self.policy: DecisionPolicy = make_policy(
                self.cfg.policy,
                replan_interval_s=self.cfg.replan_interval_s,
                population=self.cfg.gwo_population,
                iterations=self.cfg.gwo_iterations,
                time_budget_s=self.cfg.gwo_time_budget_s,
                budget_mode=self.cfg.gwo_budget_mode,
                max_evaluations=self.cfg.gwo_max_evaluations,
                max_orders_in_plan=self.cfg.gwo_max_orders_in_plan,
                horizon_s=self.cfg.gwo_horizon_s,
            )
        else:
            self.policy = make_policy(self.cfg.policy)
        # Propagate policy default starvation guard (e.g. 300 s for B2g/P1g) onto config
        # so clones and SequencePolicy inside build_schedule match live execution identically.
        if self.cfg.starvation_guard_s is None and self.policy.default_starvation_guard_s is not None:
            self.cfg = replace(self.cfg, starvation_guard_s=self.policy.default_starvation_guard_s)
        self.order_rng: random.Random = random.Random(self.cfg.seed)
        self.rng: random.Random = self.order_rng
        self.planner_rng: random.Random = random.Random(self.cfg.seed * 7919 + 1)
        self.disruption_rng: random.Random = random.Random(self.cfg.seed * 104729 + 7)

        self.tick: int = 0
        self.time_s: float = 0.0
        self.next_order_seq: int = 1
        self.next_arrival_s: float = 0.4

        self.record_logs: bool = True
        self._skip_visuals: bool = False
        self.event_log: deque[dict[str, Any]] = deque(maxlen=self.cfg.event_log_limit)
        self.decision_log: deque[dict[str, Any]] = deque(maxlen=self.cfg.decision_log_limit)
        self._trace_assignments: list[dict[str, Any]] | None = None
        self._trace_reservations: list[dict[str, Any]] | None = None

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
        self.disruption_schedule: list[dict[str, Any]] = self._build_disruption_schedule()
        self._next_disruption_idx: int = 0
        self.injected_disruptions: list[dict[str, Any]] = []
        # Seed initial orders so warehouse comes alive immediately (when enabled)
        if self.cfg.initial_orders:
            self._spawn_order(zones=["Z1", "Z2", "Z4"])
            self._spawn_order(zones=["Z1", "Z3"])
            self._spawn_order(zones=["Z2", "Z3", "Z4"])

    def _build_disruption_schedule(self) -> list[dict[str, Any]]:
        """Generate a deterministic, policy-independent disruption schedule from ``disruption_rng``."""
        if self.cfg.disruption_scenario != "standard":
            return []
        schedule: list[dict[str, Any]] = [
            {"time_s": 600.0, "kind": "BELT_STOP", "target": None, "duration_s": 90.0},
        ]
        # t = 900 s: ROBOT_FAILURE of 2 random robots of one random zone for 120 s
        zone_id = self.disruption_rng.choice(["Z1", "Z2", "Z3", "Z4"])
        zone_robots = [r.id for r in self.robots.values() if r.zone_id == zone_id]
        chosen_robots = self.disruption_rng.sample(zone_robots, k=min(2, len(zone_robots)))
        for rid in chosen_robots:
            schedule.append(
                {"time_s": 900.0, "kind": "ROBOT_FAILURE", "target": rid, "duration_s": 120.0}
            )
        # t = 1200 s: PACKING_FAILURE of 1 random station for 120 s
        if self.packing:
            station = self.disruption_rng.choice([p.id for p in self.packing])
            schedule.append(
                {"time_s": 1200.0, "kind": "PACKING_FAILURE", "target": station, "duration_s": 120.0}
            )
        return schedule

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

    @staticmethod
    def _path_length(start: tuple[float, float], waypoints: list[tuple[float, float]]) -> float:
        total = 0.0
        cx, cz = start
        for wx, wz in waypoints:
            total += math.hypot(wx - cx, wz - cz)
            cx, cz = wx, wz
        return total

    @staticmethod
    def _tail(dq: deque[dict[str, Any]], limit: int = 50) -> list[dict[str, Any]]:
        return list(islice(reversed(dq), limit))[::-1]

    def estimate_task_finish_s(self, robot: SimRobot, task: SimTask) -> float:
        """Expected finish timestamp if ``robot`` is assigned ``task`` right now."""
        wp_pick = self.topo.build_aisle_waypoints((robot.x, robot.z), task.pick_pos, robot.zone_id)
        d_pick = self._path_length((robot.x, robot.z), wp_pick)
        ix, iz = ZONE_META[robot.zone_id]["induction_pt"]
        wp_drop = self.topo.build_aisle_waypoints(task.pick_pos, (ix, iz), robot.zone_id)
        d_drop = self._path_length(task.pick_pos, wp_drop)
        return (
            self.time_s
            + (d_pick + d_drop) / self.cfg.robot_speed_mps
            + self.cfg.pick_s
            + self.cfg.drop_s
        )

    def _log_event(
        self,
        event_type: str,
        *,
        order_id: str | None = None,
        item_id: str | None = None,
        task_id: str | None = None,
        carrier_id: str | None = None,
        resource_id: str | None = None,
        from_state: str | None = None,
        to_state: str | None = None,
    ) -> None:
        if not self.record_logs:
            return
        self.event_log.append(
            {
                "time_s": round(self.time_s, 3),
                "type": event_type,
                "order_id": order_id,
                "item_id": item_id,
                "task_id": task_id,
                "carrier_id": carrier_id,
                "resource_id": resource_id,
                "from_state": from_state,
                "to_state": to_state,
            }
        )

    def log_decision(self, kind: str, details: dict[str, Any]) -> None:
        """Record a policy decision entry (assign, release, or plan)."""
        if not self.record_logs:
            return
        self.decision_log.append(
            {
                "time_s": round(self.time_s, 3),
                "policy": self.policy.name,
                "kind": kind,
                "details": details,
            }
        )

    def clone(self, record_logs: bool = False) -> WarehouseSimulator:
        """Return a fully independent copy sharing only the immutable topology."""
        cloned = WarehouseSimulator.__new__(WarehouseSimulator)
        cloned.topo = self.topo
        cloned.cfg = replace(self.cfg)
        cloned.policy = copy.deepcopy(self.policy)

        cloned.order_rng = random.Random()
        cloned.order_rng.setstate(self.order_rng.getstate())
        cloned.rng = cloned.order_rng
        cloned.planner_rng = random.Random()
        cloned.planner_rng.setstate(self.planner_rng.getstate())
        cloned.disruption_rng = random.Random()
        cloned.disruption_rng.setstate(self.disruption_rng.getstate())
        cloned.disruption_schedule = [dict(ev) for ev in self.disruption_schedule]
        cloned._next_disruption_idx = self._next_disruption_idx
        cloned.injected_disruptions = [dict(ev) for ev in self.injected_disruptions]

        cloned.tick = self.tick
        cloned.time_s = self.time_s
        cloned.next_order_seq = self.next_order_seq
        cloned.next_arrival_s = self.next_arrival_s

        cloned.record_logs = record_logs
        cloned._skip_visuals = False
        cloned._trace_assignments = None
        cloned._trace_reservations = None
        if record_logs:
            cloned.event_log = deque((dict(e) for e in self.event_log), maxlen=self.cfg.event_log_limit)
            cloned.decision_log = deque(
                (
                    {
                        "time_s": d["time_s"],
                        "policy": d["policy"],
                        "kind": d["kind"],
                        "details": copy.deepcopy(d["details"]),
                    }
                    for d in self.decision_log
                ),
                maxlen=self.cfg.decision_log_limit,
            )
        else:
            cloned.event_log = deque(maxlen=self.cfg.event_log_limit)
            cloned.decision_log = deque(maxlen=self.cfg.decision_log_limit)

        cloned.belt_stopped_until_s = self.belt_stopped_until_s
        cloned.orders = {
            k: SimOrder(
                id=o.id,
                arrival_s=o.arrival_s,
                due_s=o.due_s,
                item_ids=list(o.item_ids),
                status=o.status,
                admitted=o.admitted,
                packing_station_id=o.packing_station_id,
                completed_s=o.completed_s,
            )
            for k, o in self.orders.items()
        }
        cloned.items = {
            k: SimItem(
                id=it.id,
                order_id=it.order_id,
                zone_id=it.zone_id,
                rack_id=it.rack_id,
                pick_pos=it.pick_pos,
                location=it.location,
            )
            for k, it in self.items.items()
        }
        cloned.tasks = {
            k: SimTask(
                id=t.id,
                order_id=t.order_id,
                item_id=t.item_id,
                zone_id=t.zone_id,
                rack_id=t.rack_id,
                pick_pos=t.pick_pos,
                status=t.status,
                robot_id=t.robot_id,
            )
            for k, t in self.tasks.items()
        }
        cloned.robots = {
            k: SimRobot(
                id=r.id,
                zone_id=r.zone_id,
                lane=r.lane,
                x=r.x,
                z=r.z,
                heading=r.heading,
                state=r.state,
                task_id=r.task_id,
                waypoints=list(r.waypoints),
                phase_timer_s=r.phase_timer_s,
                failed_until_s=r.failed_until_s,
                jobs_since_charge=r.jobs_since_charge,
                charger_id=r.charger_id,
            )
            for k, r in self.robots.items()
        }
        cloned.carriers = {
            k: SimCarrier(
                id=c.id,
                item_id=c.item_id,
                order_id=c.order_id,
                zone_id=c.zone_id,
                task_id=c.task_id,
                state=c.state,
                position_m=c.position_m,
                buffer_slot_idx=c.buffer_slot_idx,
                consolidation_slot_id=c.consolidation_slot_id,
                world_pos=c.world_pos,
                world_yaw=c.world_yaw,
            )
            for k, c in self.carriers.items()
        }
        cloned.packages = [
            {
                **p,
                "item_ids": list(p["item_ids"]),
                "world_position": list(p["world_position"]),
            }
            for p in self.packages
        ]
        cloned.packing = [
            SimPackingStation(
                id=p.id,
                physical_id=p.physical_id,
                world_pos=p.world_pos,
                order_id=p.order_id,
                remaining_s=p.remaining_s,
                failed_until_s=p.failed_until_s,
            )
            for p in self.packing
        ]
        cloned.consolidation_reserved = {k: list(v) for k, v in self.consolidation_reserved.items()}
        cloned.free_consolidation_slots = list(self.free_consolidation_slots)
        cloned.slot_coords = dict(self.slot_coords)
        cloned.occupied_chargers = dict(self.occupied_chargers)
        return cloned

    @property
    def belt_stopped(self) -> bool:
        return self.belt_stopped_until_s is not None and self.time_s < self.belt_stopped_until_s

    def _spawn_order(self, zones: list[str] | None = None, due_after_s: float = 360.0) -> SimOrder:
        oid = f"O{self.next_order_seq:04d}"
        self.next_order_seq += 1

        if not zones:
            k = self.order_rng.choices([1, 2, 3, 4], weights=[0.18, 0.36, 0.30, 0.16])[0]
            zones = self.order_rng.sample(["Z1", "Z2", "Z3", "Z4"], k=k)

        item_ids: list[str] = []
        for idx, zid in enumerate(zones):
            racks = self.topo.zone_racks.get(zid) or self.topo.zone_racks["Z1"]
            spot = self.order_rng.choice(racks)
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
        self._log_event(
            "ORDER_ARRIVED",
            order_id=oid,
            from_state=None,
            to_state=order.status,
        )
        return order

    def _zone_local_claims(self, zone_id: str) -> int:
        ready = sum(1 for c in self.carriers.values() if c.zone_id == zone_id and c.state == "READY")
        active = sum(
            1
            for r in self.robots.values()
            if r.zone_id == zone_id
            and (
                r.state in ("MOVING_TO_PICK", "PICKING", "CARRYING", "DROPPING")
                or (r.state == "FAILED" and r.task_id is not None)
            )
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
                    t_rec = self.tasks.get(r.task_id) if r.task_id else None
                    self._log_event(
                        "DISRUPTION_END",
                        order_id=t_rec.order_id if t_rec else None,
                        item_id=t_rec.item_id if t_rec else None,
                        task_id=r.task_id,
                        resource_id=r.id,
                        from_state="FAILED",
                        to_state=r.state,
                    )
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
                    self._log_event(
                        "ROBOT_CHARGE_END",
                        resource_id=r.id,
                        from_state="CHARGING",
                        to_state="IDLE",
                    )
                continue

            if r.state == "MOVING_TO_PICK":
                if self._advance_robot_along_path(r, dt):
                    r.state = "PICKING"
                    r.phase_timer_s = self.cfg.pick_s
                    if r.task_id:
                        task = self.tasks[r.task_id]
                        self._log_event(
                            "PICK_START",
                            order_id=task.order_id,
                            item_id=task.item_id,
                            task_id=task.id,
                            resource_id=r.id,
                            from_state="MOVING_TO_PICK",
                            to_state="PICKING",
                        )

            elif r.state == "PICKING":
                r.phase_timer_s -= dt
                if r.phase_timer_s <= 0 and r.task_id:
                    task = self.tasks[r.task_id]
                    task.status = "PICKED"
                    self.items[task.item_id].location = r.id
                    ix, iz = ZONE_META[r.zone_id]["induction_pt"]
                    r.waypoints = self.topo.build_aisle_waypoints((r.x, r.z), (ix, iz), r.zone_id)
                    r.state = "CARRYING"
                    self._log_event(
                        "PICK_END",
                        order_id=task.order_id,
                        item_id=task.item_id,
                        task_id=task.id,
                        resource_id=r.id,
                        from_state="PICKING",
                        to_state="CARRYING",
                    )

            elif r.state == "CARRYING":
                if self._advance_robot_along_path(r, dt):
                    r.state = "DROPPING"
                    r.phase_timer_s = self.cfg.drop_s

            elif r.state == "DROPPING":
                r.phase_timer_s -= dt
                if r.phase_timer_s <= 0 and r.task_id:
                    task = self.tasks[r.task_id]
                    task.status = "DONE"
                    carrier = self._create_ready_carrier(task)
                    self._log_event(
                        "DROP_END",
                        order_id=task.order_id,
                        item_id=task.item_id,
                        task_id=task.id,
                        carrier_id=carrier.id,
                        resource_id=r.id,
                        from_state="DROPPING",
                        to_state="READY",
                    )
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
                            self._log_event(
                                "ROBOT_CHARGE_START",
                                resource_id=r.id,
                                from_state="DROPPING",
                                to_state="CHARGING",
                            )
                            continue
                    r.state = "IDLE"

        # Assign queued tasks to idle robots per zone via active policy & robot rule, respecting local buffer cap
        for zid in ("Z1", "Z2", "Z3", "Z4"):
            idle_robots = [r for r in self.robots.values() if r.zone_id == zid and r.state == "IDLE"]
            if not idle_robots:
                continue
            queued = [t for t in self.tasks.values() if t.zone_id == zid and t.status == "QUEUED"]
            if not queued:
                continue
            ordered_tasks = self.policy.prioritize_tasks(self, zid, queued)
            available_robots = list(idle_robots)
            for task in ordered_tasks:
                if not available_robots:
                    break
                if self._zone_local_claims(zid) >= self.cfg.buffer_slots_per_zone:
                    break
                if task.status != "QUEUED" or task.zone_id != zid:
                    continue
                if self.cfg.robot_rule == "first_idle":
                    r = available_robots.pop(0)
                else:
                    r = min(
                        available_robots,
                        key=lambda rob: (self.estimate_task_finish_s(rob, task), rob.id),
                    )
                    available_robots.remove(r)
                expected_finish_s = self.estimate_task_finish_s(r, task)
                task.status = "ASSIGNED"
                task.robot_id = r.id
                r.task_id = task.id
                r.waypoints = self.topo.build_aisle_waypoints((r.x, r.z), task.pick_pos, zid)
                r.state = "MOVING_TO_PICK"
                order = self.orders[task.order_id]
                if order.status == "CREATED":
                    order.status = "IN_PROGRESS"
                self._log_event(
                    "TASK_ASSIGNED",
                    order_id=task.order_id,
                    item_id=task.item_id,
                    task_id=task.id,
                    resource_id=r.id,
                    from_state="QUEUED",
                    to_state="ASSIGNED",
                )
                self.log_decision(
                    "assign",
                    {
                        "task_id": task.id,
                        "order_id": task.order_id,
                        "item_id": task.item_id,
                        "zone_id": zid,
                        "robot_id": r.id,
                        "robot_rule": self.cfg.robot_rule,
                        "expected_finish_s": round(expected_finish_s, 3),
                    },
                )
                if self._trace_assignments is not None:
                    self._trace_assignments.append(
                        {
                            "task_id": task.id,
                            "robot_id": r.id,
                            "time_s": round(self.time_s, 3),
                        }
                    )

    def _create_ready_carrier(self, task: SimTask) -> SimCarrier:
        zid = task.zone_id
        used_idx = {c.buffer_slot_idx for c in self.carriers.values() if c.zone_id == zid and c.state == "READY"}
        slot_idx = next((i for i in range(self.cfg.buffer_slots_per_zone) if i not in used_idx), 0)
        ix, iz = ZONE_META[zid]["induction_pt"]
        dx = 3.2 if ZONE_META[zid]["side"] == "west" else -3.2
        world = (round(ix + dx, 2), 0.92, round(iz + (slot_idx - 2) * 1.15, 2))
        cid = f"C:{task.item_id}"
        carrier = SimCarrier(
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
        self.carriers[cid] = carrier
        self.items[task.item_id].location = f"BUFFER:{zid}"
        return carrier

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
        self._log_event(
            "ORDER_ADMITTED",
            order_id=order_id,
            resource_id="CONSOLIDATION",
            from_state=order.status,
            to_state="ADMITTED",
        )
        return True

    def _step_conveyor(self, dt: float) -> None:
        if self.belt_stopped_until_s is not None and self.time_s >= self.belt_stopped_until_s:
            self.belt_stopped_until_s = None
            self._log_event(
                "DISRUPTION_END",
                resource_id="BELT",
                from_state="STOPPED",
                to_state="RUNNING",
            )
        if self.belt_stopped:
            return

        headway_m = self.cfg.carrier_length_m + self.cfg.safe_gap_m

        # 1. Advance active ON_BELT carriers smoothly along the perimeter loop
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
                self._log_event(
                    "BELT_EXIT",
                    order_id=c.order_id,
                    item_id=c.item_id,
                    task_id=c.task_id,
                    carrier_id=c.id,
                    resource_id=slot_id or "CONSOLIDATION",
                    from_state="ON_BELT",
                    to_state="CONSOLIDATION",
                )
            else:
                if not self._skip_visuals:
                    c.world_pos, c.world_yaw = self.topo.sample_belt(c.position_m)

        # 2. Release READY buffer carriers onto conveyor via active policy, respecting safe headway & admission
        ready_carriers = [c for c in self.carriers.values() if c.state == "READY"]
        if not ready_carriers:
            return
        ordered_carriers = self.policy.prioritize_releases(self, ready_carriers)
        active_positions = [c.position_m for c in self.carriers.values() if c.state == "ON_BELT"]
        for c in ordered_carriers:
            if c.state != "READY":
                continue
            entry_m = self.topo.zone_entry_m[c.zone_id]
            # Check hard safe headway clearance around entry merge point
            blocked = False
            for pos in active_positions:
                if -headway_m < (pos - entry_m) < headway_m:
                    blocked = True
                    break
            if blocked:
                continue
            if not self._try_admit_order_consolidation(c.order_id):
                continue
            c.state = "ON_BELT"
            c.position_m = entry_m
            if not self._skip_visuals:
                c.world_pos, c.world_yaw = self.topo.sample_belt(entry_m)
            active_positions.append(entry_m)
            self.items[c.item_id].location = "ON_BELT"
            self._log_event(
                "BELT_ENTER",
                order_id=c.order_id,
                item_id=c.item_id,
                task_id=c.task_id,
                carrier_id=c.id,
                resource_id="BELT",
                from_state="READY",
                to_state="ON_BELT",
            )
            self.log_decision(
                "release",
                {
                    "carrier_id": c.id,
                    "order_id": c.order_id,
                    "item_id": c.item_id,
                    "zone_id": c.zone_id,
                    "entry_m": entry_m,
                },
            )
            if self._trace_reservations is not None:
                self._trace_reservations.append(
                    {
                        "item_id": c.item_id,
                        "zone_id": c.zone_id,
                        "entry_time_s": round(self.time_s, 3),
                        "entry_position_m": entry_m,
                    }
                )

    def _step_packing(self, dt: float) -> None:
        # Advance active packing jobs & recover failed stations
        for st in self.packing:
            if st.failed_until_s is not None:
                if self.time_s >= st.failed_until_s:
                    st.failed_until_s = None
                    self._log_event(
                        "DISRUPTION_END",
                        order_id=st.order_id,
                        resource_id=st.id,
                        from_state="FAILED",
                        to_state="PACKING" if st.order_id else "IDLE",
                    )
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
                    self._log_event(
                        "PACK_END",
                        order_id=order.id,
                        resource_id=st.id,
                        from_state="PACKING",
                        to_state="COMPLETED",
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
            prev_status = order.status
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
            self._log_event(
                "PACK_START",
                order_id=order.id,
                resource_id=st.id,
                from_state=prev_status,
                to_state="PACKING",
            )

    def step(self, ticks: int = 1) -> None:
        dt = self.cfg.tick_s
        for _ in range(max(1, ticks)):
            self.tick += 1
            self.time_s = round(self.time_s + dt, 3)

            # Continuous synthetic order arrivals
            if (
                self.cfg.auto_orders
                and self.time_s >= self.next_arrival_s
                and len([o for o in self.orders.values() if o.status != "COMPLETED"]) < self.cfg.max_open_orders
            ):
                self._spawn_order()
                self.next_arrival_s = self.time_s + self.cfg.arrival_interval_s

            # Inject scheduled scenario disruptions before policy tick so planners/repair react immediately
            while (
                self._next_disruption_idx < len(self.disruption_schedule)
                and self.time_s >= self.disruption_schedule[self._next_disruption_idx]["time_s"] - 1e-9
            ):
                ev = self.disruption_schedule[self._next_disruption_idx]
                self._next_disruption_idx += 1
                self.inject(ev["kind"], ev["target"], ev["duration_s"])

            self.policy.on_tick(self, self.time_s)
            self._step_robots(dt)
            self._step_conveyor(dt)
            self._step_packing(dt)

    def inject(self, kind: str, target: str | None, duration_s: float) -> None:
        dur = max(1.0, min(600.0, float(duration_s)))
        resolved_target: str | None = target
        if kind == "BELT_STOP":
            resolved_target = "BELT"
            self.belt_stopped_until_s = self.time_s + dur
            self._log_event(
                "DISRUPTION_START",
                resource_id="BELT",
                from_state="RUNNING",
                to_state="STOPPED",
            )
        elif kind == "ROBOT_FAILURE":
            rob = self.robots.get(target or "") or next(iter(self.robots.values()))
            resolved_target = rob.id
            prev_state = rob.state
            rob.state = "FAILED"
            rob.failed_until_s = self.time_s + dur
            t_fail = self.tasks.get(rob.task_id) if rob.task_id else None
            self._log_event(
                "DISRUPTION_START",
                order_id=t_fail.order_id if t_fail else None,
                item_id=t_fail.item_id if t_fail else None,
                task_id=rob.task_id,
                resource_id=rob.id,
                from_state=prev_state,
                to_state="FAILED",
            )
        elif kind == "PACKING_FAILURE":
            st = next((p for p in self.packing if p.id == target), self.packing[0])
            resolved_target = st.id
            prev_state = "PACKING" if st.order_id else "IDLE"
            st.failed_until_s = self.time_s + dur
            self._log_event(
                "DISRUPTION_START",
                order_id=st.order_id,
                resource_id=st.id,
                from_state=prev_state,
                to_state="FAILED",
            )
        else:
            raise ValueError(f"Unknown disruption kind: {kind}")
        self.injected_disruptions.append(
            {
                "time_s": round(self.time_s, 3),
                "kind": kind,
                "target": resolved_target,
                "duration_s": dur,
                "end_s": round(self.time_s + dur, 3),
            }
        )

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
            "policy": self.cfg.policy,
            "robot_rule": self.cfg.robot_rule,
            "planner": getattr(self.policy, "last_plan_summary", None),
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
            "recent_events": self._tail(self.event_log, 50),
            "recent_decisions": self._tail(self.decision_log, 50),
            "metrics": {
                "completed_orders": len(completed),
                "open_orders": len(open_orders),
                "mean_completion_s": mean_comp,
                "throughput_per_hour": throughput_hr,
                "on_belt_carriers": sum(1 for c in self.carriers.values() if c.state == "ON_BELT"),
                "rack_count": self.topo.rack_count,
            },
        }

    def _enriched_planned_reservations(self) -> list[dict[str, Any]]:
        """Return active planner timed belt reservations enriched with order ID and exit estimate."""
        raw_res = getattr(self.policy, "current_reservations", None) or []
        enriched: list[dict[str, Any]] = []
        belt_len = self.topo.belt_length_m
        belt_speed = max(0.01, self.cfg.belt_speed_mps)
        for r in raw_res:
            iid = str(r["item_id"])
            item = self.items.get(iid)
            if item is None:
                continue
            entry_pos = float(r["entry_position_m"])
            entry_t = float(r["entry_time_s"])
            exit_t = round(entry_t + max(0.0, belt_len - entry_pos) / belt_speed, 2)
            realized = item.location in ("ON_BELT", "CONSOLIDATION", "PACKAGE")
            enriched.append(
                {
                    "item_id": iid,
                    "order_id": item.order_id,
                    "zone_id": str(r["zone_id"]),
                    "entry_position_m": round(entry_pos, 2),
                    "entry_time_s": round(entry_t, 2),
                    "exit_time_s": exit_t,
                    "realized": realized,
                    "item_location": item.location,
                }
            )
        return enriched

    def order_tracking_view(self, order_id: str | None = None) -> dict[str, Any]:
        """Build complete order-tracking payload from real simulator state and event records."""
        drop_end_t: dict[str, float] = {}
        belt_enter_t: dict[str, float] = {}
        belt_exit_t: dict[str, float] = {}
        pack_start_t: dict[str, float] = {}
        admitted_t: dict[str, float] = {}
        events_by_order: dict[str, list[dict[str, Any]]] = {}

        for ev in self.event_log:
            oid = ev.get("order_id")
            etype = ev.get("type")
            iid = ev.get("item_id")
            t = float(ev["time_s"])
            if oid:
                events_by_order.setdefault(oid, []).append(ev)
            if etype == "DROP_END" and iid:
                drop_end_t[iid] = t
            elif etype == "BELT_ENTER" and iid:
                belt_enter_t[iid] = t
            elif etype == "BELT_EXIT" and iid:
                belt_exit_t[iid] = t
            elif etype == "PACK_START" and oid:
                pack_start_t[oid] = t
            elif etype == "ORDER_ADMITTED" and oid:
                admitted_t[oid] = t

        planned_by_item: dict[str, dict[str, Any]] = {
            r["item_id"]: r for r in self._enriched_planned_reservations()
        }
        task_by_item: dict[str, SimTask] = {t.item_id: t for t in self.tasks.values()}

        def item_waits(iid: str, oid: str) -> tuple[float | None, float | None]:
            item = self.items[iid]
            carrier = self.carriers.get(f"C:{iid}")
            buf_wait: float | None = None
            if iid in drop_end_t:
                if iid in belt_enter_t:
                    buf_wait = max(0.0, belt_enter_t[iid] - drop_end_t[iid])
                elif carrier is not None and carrier.state == "READY":
                    buf_wait = max(0.0, self.time_s - drop_end_t[iid])
            cons_wait: float | None = None
            if iid in belt_exit_t:
                if oid in pack_start_t:
                    cons_wait = max(0.0, pack_start_t[oid] - belt_exit_t[iid])
                elif item.location == "CONSOLIDATION":
                    cons_wait = max(0.0, self.time_s - belt_exit_t[iid])
            return (
                round(buf_wait, 2) if buf_wait is not None else None,
                round(cons_wait, 2) if cons_wait is not None else None,
            )

        order_rows: list[dict[str, Any]] = []
        all_buf_waits: list[float] = []
        all_cons_waits: list[float] = []
        late_count = 0
        open_count = 0
        completed_count = 0

        for o in self.orders.values():
            missing = sum(
                1 for iid in o.item_ids if self.items[iid].location not in ("CONSOLIDATION", "PACKAGE")
            )
            ready_cons = len(o.item_ids) - missing
            zones = sorted({self.items[iid].zone_id for iid in o.item_ids})
            eff_end = o.completed_s if (o.status == "COMPLETED" and o.completed_s is not None) else self.time_s
            age_s = round(max(0.0, eff_end - o.arrival_s), 2)
            is_late = eff_end > o.due_s
            if is_late:
                late_count += 1
            if o.status == "COMPLETED":
                completed_count += 1
            else:
                open_count += 1

            buf_list: list[float] = []
            cons_list: list[float] = []
            planned_cnt = 0
            realized_cnt = 0
            for iid in o.item_ids:
                bw, cw = item_waits(iid, o.id)
                if bw is not None:
                    buf_list.append(bw)
                    all_buf_waits.append(bw)
                if cw is not None:
                    cons_list.append(cw)
                    all_cons_waits.append(cw)
                if iid in planned_by_item and not planned_by_item[iid]["realized"]:
                    planned_cnt += 1
                if iid in belt_enter_t:
                    realized_cnt += 1

            order_rows.append(
                {
                    "id": o.id,
                    "arrival_s": round(o.arrival_s, 2),
                    "due_s": round(o.due_s, 2),
                    "status": o.status,
                    "admitted": o.admitted,
                    "admitted_s": round(admitted_t[o.id], 2) if o.id in admitted_t else None,
                    "packing_station_id": o.packing_station_id,
                    "completed_s": round(o.completed_s, 2) if o.completed_s is not None else None,
                    "item_count": len(o.item_ids),
                    "missing_count": missing,
                    "ready_count": ready_cons,
                    "zones": zones,
                    "age_s": age_s,
                    "is_late": is_late,
                    "mean_buffer_wait_s": round(sum(buf_list) / len(buf_list), 2) if buf_list else None,
                    "mean_consolidation_wait_s": round(sum(cons_list) / len(cons_list), 2) if cons_list else None,
                    "planned_reservation_count": planned_cnt,
                    "realized_belt_count": realized_cnt,
                }
            )

        # Open orders first (oldest arrival first), then completed orders (most recent first)
        order_rows.sort(
            key=lambda row: (
                1 if row["status"] == "COMPLETED" else 0,
                -row["arrival_s"] if row["status"] == "COMPLETED" else row["arrival_s"],
            )
        )

        chosen_id: str | None = None
        if order_id and order_id in self.orders:
            chosen_id = order_id
        elif order_rows:
            chosen_id = order_rows[0]["id"]

        selected_detail: dict[str, Any] | None = None
        if chosen_id is not None:
            o = self.orders[chosen_id]
            row_summary = next(r for r in order_rows if r["id"] == chosen_id)
            belt_len = self.topo.belt_length_m
            belt_speed = max(0.01, self.cfg.belt_speed_mps)

            items_detail: list[dict[str, Any]] = []
            reservations_detail: list[dict[str, Any]] = []

            for iid in o.item_ids:
                it = self.items[iid]
                task = task_by_item.get(iid)
                carrier = self.carriers.get(f"C:{iid}")
                bw, cw = item_waits(iid, o.id)
                planned_res = planned_by_item.get(iid)
                is_missing = it.location not in ("CONSOLIDATION", "PACKAGE")

                items_detail.append(
                    {
                        "id": iid,
                        "zone_id": it.zone_id,
                        "rack_id": it.rack_id,
                        "location": it.location,
                        "is_missing": is_missing,
                        "task_id": task.id if task else None,
                        "task_status": task.status if task else None,
                        "robot_id": task.robot_id if task else None,
                        "carrier_id": carrier.id if carrier else None,
                        "carrier_state": carrier.state if carrier else None,
                        "carrier_position_m": round(carrier.position_m, 2) if carrier else None,
                        "consolidation_slot_id": carrier.consolidation_slot_id if carrier else None,
                        "drop_end_s": round(drop_end_t[iid], 2) if iid in drop_end_t else None,
                        "belt_enter_s": round(belt_enter_t[iid], 2) if iid in belt_enter_t else None,
                        "belt_exit_s": round(belt_exit_t[iid], 2) if iid in belt_exit_t else None,
                        "buffer_wait_s": bw,
                        "consolidation_wait_s": cw,
                        "planned_reservation": (
                            {
                                "entry_time_s": planned_res["entry_time_s"],
                                "exit_time_s": planned_res["exit_time_s"],
                                "entry_position_m": planned_res["entry_position_m"],
                            }
                            if planned_res and not planned_res["realized"]
                            else None
                        ),
                    }
                )

                if iid in belt_enter_t:
                    entry_pos = self.topo.zone_entry_m[it.zone_id]
                    est_exit = round(belt_enter_t[iid] + max(0.0, belt_len - entry_pos) / belt_speed, 2)
                    reservations_detail.append(
                        {
                            "source": "realized",
                            "item_id": iid,
                            "carrier_id": carrier.id if carrier else f"C:{iid}",
                            "zone_id": it.zone_id,
                            "entry_position_m": round(entry_pos, 2),
                            "entry_time_s": round(belt_enter_t[iid], 2),
                            "exit_time_s": round(belt_exit_t[iid], 2) if iid in belt_exit_t else est_exit,
                            "exit_realized": iid in belt_exit_t,
                            "status": carrier.state if carrier else "CONSUMED",
                        }
                    )
                elif planned_res is not None:
                    reservations_detail.append(
                        {
                            "source": "planned",
                            "item_id": iid,
                            "carrier_id": carrier.id if carrier else f"C:{iid}",
                            "zone_id": planned_res["zone_id"],
                            "entry_position_m": planned_res["entry_position_m"],
                            "entry_time_s": planned_res["entry_time_s"],
                            "exit_time_s": planned_res["exit_time_s"],
                            "exit_realized": False,
                            "status": "PLANNED",
                        }
                    )

            reservations_detail.sort(key=lambda r: (r["entry_time_s"], r["item_id"]))

            selected_detail = {
                **row_summary,
                "pack_start_s": round(pack_start_t[o.id], 2) if o.id in pack_start_t else None,
                "reserved_consolidation_slots": list(self.consolidation_reserved.get(o.id, [])),
                "items": items_detail,
                "reservations": reservations_detail,
                "events": list(events_by_order.get(o.id, [])),
            }

        return {
            "time_s": round(self.time_s, 2),
            "policy": self.cfg.policy,
            "summary": {
                "total_orders": len(order_rows),
                "open_orders": open_count,
                "completed_orders": completed_count,
                "late_orders": late_count,
                "mean_buffer_wait_s": round(sum(all_buf_waits) / len(all_buf_waits), 2) if all_buf_waits else None,
                "mean_consolidation_wait_s": round(sum(all_cons_waits) / len(all_cons_waits), 2) if all_cons_waits else None,
            },
            "orders": order_rows,
            "selected_order": selected_detail,
        }

    def decision_review_view(self, limit: int = 120) -> dict[str, Any]:
        """Build decision-review payload strictly from actual decision, plan, and constraint records."""
        lim = max(10, min(500, int(limit)))
        headway_m = round(self.cfg.carrier_length_m + self.cfg.safe_gap_m, 2)
        belt_positions = sorted(c.position_m for c in self.carriers.values() if c.state == "ON_BELT")
        min_obs_headway: float | None = None
        if len(belt_positions) >= 2:
            min_obs_headway = round(
                min(b - a for a, b in zip(belt_positions, belt_positions[1:])),
                2,
            )

        guard_s = self.policy.effective_starvation_guard_s(self)
        promoted_orders = 0
        complete_waiting_pack = 0
        for o in self.orders.values():
            if o.status == "COMPLETED":
                continue
            if guard_s is not None and (self.time_s - o.arrival_s) >= guard_s - 1e-9:
                promoted_orders += 1
            if o.status != "PACKING" and all(
                self.items[iid].location == "CONSOLIDATION" for iid in o.item_ids
            ):
                complete_waiting_pack += 1

        zone_constraints: list[dict[str, Any]] = []
        for zid in ("Z1", "Z2", "Z3", "Z4"):
            z_robots = [r for r in self.robots.values() if r.zone_id == zid]
            claims = self._zone_local_claims(zid)
            zone_constraints.append(
                {
                    "id": zid,
                    "local_claims": claims,
                    "buffer_slots": self.cfg.buffer_slots_per_zone,
                    "saturated": claims >= self.cfg.buffer_slots_per_zone,
                    "queued_tasks": sum(
                        1 for t in self.tasks.values() if t.zone_id == zid and t.status == "QUEUED"
                    ),
                    "ready_carriers": sum(
                        1 for c in self.carriers.values() if c.zone_id == zid and c.state == "READY"
                    ),
                    "active_robots": sum(1 for r in z_robots if r.state not in ("IDLE", "FAILED")),
                    "failed_robots": sum(1 for r in z_robots if r.state == "FAILED"),
                    "total_robots": len(z_robots),
                }
            )

        active_disruptions: list[dict[str, Any]] = []
        if self.belt_stopped and self.belt_stopped_until_s is not None:
            active_disruptions.append(
                {
                    "kind": "BELT_STOP",
                    "target": "BELT",
                    "remaining_s": round(max(0.0, self.belt_stopped_until_s - self.time_s), 1),
                    "restore_at_s": round(self.belt_stopped_until_s, 1),
                }
            )
        for r in self.robots.values():
            if r.state == "FAILED":
                rem = max(0.0, r.failed_until_s - self.time_s) if r.failed_until_s is not None else 0.0
                active_disruptions.append(
                    {
                        "kind": "ROBOT_FAILURE",
                        "target": r.id,
                        "remaining_s": round(rem, 1),
                        "restore_at_s": round(r.failed_until_s, 1) if r.failed_until_s is not None else None,
                    }
                )
        for st in self.packing:
            if st.failed_until_s is not None and self.time_s < st.failed_until_s:
                active_disruptions.append(
                    {
                        "kind": "PACKING_FAILURE",
                        "target": st.id,
                        "remaining_s": round(max(0.0, st.failed_until_s - self.time_s), 1),
                        "restore_at_s": round(st.failed_until_s, 1),
                    }
                )

        plan_history: list[dict[str, Any]] = []
        total_task_changes = 0
        total_release_changes = 0
        for d in self.decision_log:
            kind = d.get("kind")
            if kind not in ("plan", "repair"):
                continue
            det = d.get("details", {})
            ct = int(det.get("changed_task_positions", 0))
            cr = int(det.get("changed_release_positions", 0))
            total_task_changes += ct
            total_release_changes += cr
            plan_history.append(
                {
                    "time_s": d["time_s"],
                    "policy": d["policy"],
                    "kind": kind,
                    "plan_version": det.get("plan_version"),
                    "trigger": det.get("trigger"),
                    "J_best": det.get("J_best"),
                    "J_incumbent": det.get("J_incumbent"),
                    "J_B1": det.get("J_B1"),
                    "J_B2": det.get("J_B2"),
                    "accepted": det.get("accepted"),
                    "evaluations": det.get("evaluations"),
                    "iterations": det.get("iterations"),
                    "wall_ms": det.get("wall_ms"),
                    "changed_task_positions": ct,
                    "changed_release_positions": cr,
                    "moved_tasks": det.get("moved_tasks"),
                    "moved_releases": det.get("moved_releases"),
                }
            )

        if len(plan_history) > lim:
            plan_history = plan_history[-lim:]

        reserved_total = sum(len(v) for v in self.consolidation_reserved.values())
        admitted_open = sum(1 for o in self.orders.values() if o.status != "COMPLETED" and o.admitted)
        packing_busy = sum(1 for p in self.packing if p.order_id is not None)
        packing_failed = sum(
            1 for p in self.packing if p.failed_until_s is not None and self.time_s < p.failed_until_s
        )

        return {
            "time_s": round(self.time_s, 2),
            "policy": self.cfg.policy,
            "robot_rule": self.cfg.robot_rule,
            "plan_version": int(getattr(self.policy, "plan_version", 0)),
            "planner": getattr(self.policy, "last_plan_summary", None),
            "totals": {
                "plan_decisions": sum(1 for p in plan_history if p["kind"] == "plan"),
                "repair_decisions": sum(1 for p in plan_history if p["kind"] == "repair"),
                "changed_task_positions": total_task_changes,
                "changed_release_positions": total_release_changes,
                "total_decisions_logged": len(self.decision_log),
                "total_events_logged": len(self.event_log),
            },
            "active_constraints": {
                "headway_m": headway_m,
                "min_observed_headway_m": min_obs_headway,
                "on_belt_count": len(belt_positions),
                "belt_stopped": self.belt_stopped,
                "belt_restore_at_s": (
                    round(self.belt_stopped_until_s, 1)
                    if self.belt_stopped and self.belt_stopped_until_s
                    else None
                ),
                "belt_speed_mps": self.cfg.belt_speed_mps,
                "belt_length_m": self.topo.belt_length_m,
                "consolidation_reserved": reserved_total,
                "consolidation_capacity": self.cfg.consolidation_slots,
                "admitted_open_orders": admitted_open,
                "whole_order_admission": True,
                "packing_busy": packing_busy,
                "packing_failed": packing_failed,
                "packing_total": len(self.packing),
                "complete_waiting_pack": complete_waiting_pack,
                "starvation_guard_s": guard_s,
                "starvation_promoted_orders": promoted_orders,
                "zones": zone_constraints,
                "active_disruptions": active_disruptions,
            },
            "plan_history": plan_history,
            "planned_reservations": self._enriched_planned_reservations(),
            "recent_decisions": self._tail(self.decision_log, lim),
            "recent_events": self._tail(self.event_log, lim),
        }
