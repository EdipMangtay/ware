from __future__ import annotations
from dataclasses import dataclass, field

VALID_ROBOT_STATES = frozenset({
    "IDLE",
    "ASSIGNED",
    "MOVING_TO_PICK",
    "PICKING",
    "CARRYING",
    "DROPPING",
    "CHARGING",
    "FAILED",
})

ACTIVE_ROBOT_TASK_STATES = frozenset({
    "ASSIGNED",
    "MOVING_TO_PICK",
    "PICKING",
    "CARRYING",
    "DROPPING",
})

CARRYING_ROBOT_STATES = frozenset({"CARRYING", "DROPPING"})

VALID_ORDER_STATES = frozenset({
    "WAITING_ADMISSION",
    "PREPARING",
    "WAITING_PACKING",
    "PACKING",
    "COMPLETED",
})

VALID_TASK_STATES = frozenset({"QUEUED", "PREPARING", "READY", "IN_TRANSIT", "DELIVERED"})

VALID_CARRIER_STATES = frozenset({"LOCAL_BUFFER", "ON_BELT", "CONSOLIDATION", "PACKING", "CONSUMED"})


def is_item_arrived(location: str) -> bool:
    """True once an item has reached consolidation, packing, or final package."""
    return location in {"CONSOLIDATION", "PACKAGE"} or location.startswith("PACKING:")


@dataclass
class Item:
    id: str
    sku: str
    order_id: str
    zone_id: str
    location: str = "SHELF"
    rack_id: str | None = None
    shelf_id: str | None = None
    shelf_position: tuple[float, float] | None = None


@dataclass
class Order:
    id: str
    arrival_s: float
    due_s: float
    item_ids: list[str]
    status: str = "WAITING_ADMISSION"
    admitted_s: float | None = None
    ready_for_packing_s: float | None = None
    packing_started_s: float | None = None
    packing_station_id: str | None = None
    completed_s: float | None = None


@dataclass
class PickTask:
    id: str
    order_id: str
    item_id: str
    zone_id: str
    status: str = "QUEUED"
    robot_id: str | None = None
    started_s: float | None = None
    ready_s: float | None = None
    completed_s: float | None = None
    rack_id: str | None = None
    shelf_id: str | None = None
    route_distance_m: float | None = None


@dataclass
class Robot:
    id: str
    zone_id: str
    lane: int
    state: str = "IDLE"
    task_id: str | None = None
    distance_m: float = 0.0
    remaining_s: float = 0.0
    phase_started_s: float = 0.0
    jobs_since_charge: int = 0
    failed_until_s: float | None = None
    interrupted_state: str | None = None
    charger_id: str | None = None


@dataclass
class Carrier:
    id: str
    item_id: str
    order_id: str
    zone_id: str
    task_id: str
    state: str = "LOCAL_BUFFER"
    position_m: float = 0.0
    entered_s: float | None = None
    arrived_s: float | None = None
    buffer_slot_idx: int | None = None
    consolidation_slot_id: str | None = None


@dataclass
class CustomerPackage:
    id: str
    order_id: str
    item_ids: list[str]
    completed_s: float
    dock_id: str | None = None
    world_position: tuple[float, float, float] | None = None


@dataclass
class PackingStation:
    id: str
    order_id: str | None = None
    item_ids: list[str] = field(default_factory=list)
    remaining_s: float = 0.0
    failed_until_s: float | None = None
    physical_id: str | None = None


@dataclass
class State:
    tick: int = 0
    orders: dict[str, Order] = field(default_factory=dict)
    items: dict[str, Item] = field(default_factory=dict)
    tasks: dict[str, PickTask] = field(default_factory=dict)
    robots: dict[str, Robot] = field(default_factory=dict)
    carriers: dict[str, Carrier] = field(default_factory=dict)
    packages: dict[str, CustomerPackage] = field(default_factory=dict)
    packing: dict[str, PackingStation] = field(default_factory=dict)
    # Atomic zonal local-buffer slot claims: zone_id -> active claimed task IDs (PREPARING + READY).
    local_buffers: dict[str, list[str]] = field(default_factory=dict)
    # One slot per unit item/carrier, reserved atomically for ALL components until transfer to packing.
    consolidation: dict[str, int] = field(default_factory=dict)
    belt_stopped_until_s: float | None = None
    # Exclusive physical resource ownership tables used when PhysicalTopology is active (zero modulo aliasing).
    charging_bays: dict[str, str] = field(default_factory=dict)  # charger_id -> robot_id
    consolidation_slot_map: dict[str, str] = field(default_factory=dict)  # item_id -> physical slot_id

    def clone(self) -> "State":
        """Fast structural copy without generic copy.deepcopy reflection overhead."""
        return State(
            tick=self.tick,
            orders={
                k: Order(
                    o.id,
                    o.arrival_s,
                    o.due_s,
                    list(o.item_ids),
                    o.status,
                    o.admitted_s,
                    o.ready_for_packing_s,
                    o.packing_started_s,
                    o.packing_station_id,
                    o.completed_s,
                )
                for k, o in self.orders.items()
            },
            items={
                k: Item(i.id, i.sku, i.order_id, i.zone_id, i.location, i.rack_id, i.shelf_id, i.shelf_position)
                for k, i in self.items.items()
            },
            tasks={
                k: PickTask(
                    t.id,
                    t.order_id,
                    t.item_id,
                    t.zone_id,
                    t.status,
                    t.robot_id,
                    t.started_s,
                    t.ready_s,
                    t.completed_s,
                    t.rack_id,
                    t.shelf_id,
                    t.route_distance_m,
                )
                for k, t in self.tasks.items()
            },
            robots={
                k: Robot(
                    r.id,
                    r.zone_id,
                    r.lane,
                    r.state,
                    r.task_id,
                    r.distance_m,
                    r.remaining_s,
                    r.phase_started_s,
                    r.jobs_since_charge,
                    r.failed_until_s,
                    r.interrupted_state,
                    r.charger_id,
                )
                for k, r in self.robots.items()
            },
            carriers={
                k: Carrier(
                    p.id,
                    p.item_id,
                    p.order_id,
                    p.zone_id,
                    p.task_id,
                    p.state,
                    p.position_m,
                    p.entered_s,
                    p.arrived_s,
                    p.buffer_slot_idx,
                    p.consolidation_slot_id,
                )
                for k, p in self.carriers.items()
            },
            packages={
                k: CustomerPackage(pkg.id, pkg.order_id, list(pkg.item_ids), pkg.completed_s, pkg.dock_id, pkg.world_position)
                for k, pkg in self.packages.items()
            },
            packing={
                k: PackingStation(
                    st.id,
                    st.order_id,
                    list(st.item_ids),
                    st.remaining_s,
                    st.failed_until_s,
                    st.physical_id,
                )
                for k, st in self.packing.items()
            },
            local_buffers={z: list(tids) for z, tids in self.local_buffers.items()},
            consolidation=dict(self.consolidation),
            belt_stopped_until_s=self.belt_stopped_until_s,
            charging_bays=dict(self.charging_bays),
            consolidation_slot_map=dict(self.consolidation_slot_map),
        )
