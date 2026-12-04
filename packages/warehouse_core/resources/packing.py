from warehouse_core.domain.models import CustomerPackage
from warehouse_core.prediction.duration import quantize
from warehouse_core.resources.buffers import release_consolidation


def start_packing(engine):
    """Assign complete orders to the first suitable packing station in order of actual readiness."""
    s, c = engine.state, engine.config
    # Ensure any complete PREPARING order (e.g. from constructed state) is marked WAITING_PACKING.
    for order in s.orders.values():
        if order.status == "PREPARING" and all(s.items[i].location == "CONSOLIDATION" for i in order.item_ids):
            arrived = [s.carriers[f"C:{i}"].arrived_s for i in order.item_ids]
            order.ready_for_packing_s = max(t for t in arrived if t is not None) if all(t is not None for t in arrived) else engine.now
            order.status = "WAITING_PACKING"

    ready_orders = sorted(
        (o for o in s.orders.values() if o.status == "WAITING_PACKING"),
        key=lambda o: (o.ready_for_packing_s if o.ready_for_packing_s is not None else engine.now, o.arrival_s, o.id),
    )
    stations = sorted(s.packing.values(), key=lambda p: p.id)

    for order in ready_orders:
        assert all(s.items[i].location == "CONSOLIDATION" for i in order.item_ids), "cannot pack incomplete order"
        station = next((p for p in stations if p.order_id is None and not p.item_ids and p.failed_until_s is None), None)
        if station is None:
            break
        # Atomic transfer from consolidation to explicit packing station ownership.
        released = release_consolidation(s, order.id)
        assert released == len(order.item_ids), "consolidation slot mismatch on transfer to packing"
        station.order_id = order.id
        station.item_ids = list(order.item_ids)
        station.remaining_s = engine.predictor.packing_seconds(len(order.item_ids), c)
        if not engine.evaluation_mode:
            engine._predicted_packing_s[order.id] = station.remaining_s
        for item_id in order.item_ids:
            s.items[item_id].location = f"PACKING:{station.id}"
            s.consolidation_slot_map.pop(item_id, None)
            car = s.carriers[f"C:{item_id}"]
            car.state = "PACKING"
            car.consolidation_slot_id = None
        order.status = "PACKING"
        order.packing_started_s = engine.now
        order.packing_station_id = station.id
        engine.emit(
            "PACKING_STARTED",
            order_id=order.id,
            station_id=station.id,
            item_ids=list(order.item_ids),
            released_consolidation_slots=released,
        )
        engine.request_replan("capacity_released")


def advance_packing(engine):
    s = engine.state
    for station in s.packing.values():
        if station.order_id is None or station.failed_until_s is not None:
            continue
        station.remaining_s = max(0.0, round(station.remaining_s - engine.config.tick_s, 9))
        if station.remaining_s > 1e-8:
            continue
        order = s.orders[station.order_id]
        expected_loc = f"PACKING:{station.id}"
        assert set(station.item_ids) == set(order.item_ids), "packing station item ownership mismatch"
        assert all(s.items[i].location == expected_loc for i in order.item_ids), "item missing from packing station"
        order.status, order.completed_s = "COMPLETED", engine.now
        if not engine.evaluation_mode and order.packing_started_s is not None:
            pred_pack = engine._predicted_packing_s.pop(
                order.id,
                engine.predictor.packing_seconds(len(order.item_ids), engine.config),
            )
            engine.predictor.observe_packing(
                len(order.item_ids),
                round(engine.now - order.packing_started_s, 9),
                predicted_s=pred_pack,
                time_s=engine.now,
                order_id=order.id,
            )
        pid = f"PKG:{order.id}"
        topo = getattr(engine, "topology", None)
        dock_id: str | None = None
        world_pos: tuple[float, float, float] | None = None
        if topo is not None:
            dock_id, world_pos = topo.outbound_slot_for_package(len(s.packages))
        s.packages[pid] = CustomerPackage(pid, order.id, list(order.item_ids), engine.now, dock_id=dock_id, world_position=world_pos)
        for item_id in order.item_ids:
            s.items[item_id].location = "PACKAGE"
            s.carriers[f"C:{item_id}"].state = "CONSUMED"
        station.order_id = None
        station.item_ids = []
        station.remaining_s = 0.0
        engine.emit(
            "PACKING_COMPLETED",
            order_id=order.id,
            station_id=station.id,
            package_id=pid,
            flow_time_s=order.completed_s - order.arrival_s,
        )
        engine.request_replan("capacity_released")
