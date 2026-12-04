from warehouse_core.domain.models import State
from warehouse_core.domain.config import Config, ZoneConfig


def local_claims(state: State, zone_id: str) -> int:
    """Number of atomically claimed local buffer slots in a zone (PREPARING + READY)."""
    return len(state.local_buffers.get(zone_id, ()))


def claim_local_slot(state: State, zone: ZoneConfig, task_id: str) -> bool:
    """Atomically claim one zonal buffer slot before starting preparation so loaded robots cannot deadlock."""
    claims = state.local_buffers.setdefault(zone.id, [])
    if task_id in claims:
        return True
    if len(claims) >= zone.buffer_slots:
        return False
    claims.append(task_id)
    return True


def release_local_slot(state: State, zone_id: str, task_id: str) -> None:
    """Release a zonal local buffer slot when its carrier leaves the buffer onto the conveyor."""
    claims = state.local_buffers.get(zone_id)
    if claims is None or task_id not in claims:
        raise AssertionError(f"cannot release unowned local buffer slot for {task_id} in {zone_id}")
    claims.remove(task_id)


def admit_order(state: State, config: Config, order_id: str, now: float) -> bool:
    """Atomically reserve consolidation capacity for every component of an order."""
    order = state.orders[order_id]
    if order_id in state.consolidation:
        return True
    if order.status != "WAITING_ADMISSION":
        return False
    slots = len(order.item_ids)
    if sum(state.consolidation.values()) + slots > config.consolidation_slots:
        return False
    state.consolidation[order_id] = slots
    order.status = "PREPARING"
    order.admitted_s = now
    return True


def release_consolidation(state: State, order_id: str) -> int:
    """Atomically release consolidation capacity when a complete order transfers to packing."""
    if order_id not in state.consolidation:
        raise AssertionError(f"order {order_id} has no consolidation reservation to release")
    return state.consolidation.pop(order_id)
