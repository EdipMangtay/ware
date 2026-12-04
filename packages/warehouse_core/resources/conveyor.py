from warehouse_core.planning.reservations import Reservation
from warehouse_core.resources.buffers import release_local_slot


def refresh_active_reservations(engine):
    """Preserve accepted carriers at their actual positions, including after belt stops."""
    now = engine.now
    belt_speed = engine.config.belt_speed_mps
    step = engine.config.tick_s
    entries = engine.book.entries
    zones = engine.zones
    for carrier in engine.state.carriers.values():
        if carrier.state != "ON_BELT":
            continue
        zone = zones[carrier.zone_id]
        equivalent_entry = now - (carrier.position_m - zone.entry_m) / belt_speed
        existing = entries.get(carrier.task_id)
        if (
            existing is not None
            and existing.status == "EXECUTING"
            and existing.committed
            and abs(existing.entry_s - equivalent_entry) <= 1e-9
            and existing.exit_s >= now + step - 1e-9
        ):
            continue
        crossings = engine.book.crossings(zone.id, equivalent_entry)
        exit_s = engine.book.discrete_exit_s(crossings, now)
        entries[carrier.task_id] = Reservation(
            carrier.task_id,
            carrier.order_id,
            zone.id,
            equivalent_entry,
            exit_s,
            crossings,
            True,
            status="EXECUTING",
            reason="on_belt",
        )


def _active_carrier_exit_s(engine, carrier) -> float:
    zone = engine.zones[carrier.zone_id]
    equivalent_entry = engine.now - (carrier.position_m - zone.entry_m) / engine.config.belt_speed_mps
    crossings = engine.book.crossings(zone.id, equivalent_entry)
    return engine.book.discrete_exit_s(crossings, engine.now)


def enter_ready_carriers(engine):
    if engine.state.belt_stopped_until_s is not None:
        return
    s, c = engine.state, engine.config
    headway_s = engine.book.headway_s
    min_spacing_m = c.carrier_length_m + c.safe_gap_m
    for task_id, reservation in sorted(list(engine.book.entries.items()), key=lambda pair: (pair[1].entry_s, pair[0])):
        task = s.tasks[task_id]
        if task.status != "READY" or reservation.entry_s > engine.now + 1e-8:
            continue
        start = engine.zones[task.zone_id].entry_m
        carrier = s.carriers.get(f"C:{task.item_id}")
        item = s.items[task.item_id]
        order = s.orders[task.order_id]
        # Independent execution-time physical guard: even a corrupted/obsolete plan cannot bypass physics.
        valid_transfer_deps = (
            carrier is not None
            and carrier.state == "LOCAL_BUFFER"
            and item.location == f"BUFFER:{task.zone_id}"
            and task.order_id in s.consolidation
            and order.status == "PREPARING"
        )
        occupied = any(
            p.state == "ON_BELT" and abs(p.position_m - start) < min_spacing_m - 1e-8
            for p in s.carriers.values()
        )
        candidate_crossings = engine.book.crossings(task.zone_id, engine.now)
        candidate_exit_s = engine.book.discrete_exit_s(candidate_crossings, engine.now)
        exit_conflict = any(
            (
                p.state == "ON_BELT"
                and abs(candidate_exit_s - _active_carrier_exit_s(engine, p)) < headway_s - 1e-8
            )
            or (
                p.state in {"CONSOLIDATION", "PACKING", "CONSUMED"}
                and p.arrived_s is not None
                and abs(candidate_exit_s - p.arrived_s) < headway_s - 1e-8
            )
            for p in s.carriers.values()
        )
        if not valid_transfer_deps or occupied or exit_conflict:
            removed = engine.book.cancel(task_id)
            engine.telemetry.reservation_misses += 1
            reason = (
                "transfer dependency or destination capacity"
                if not valid_transfer_deps
                else "entry spacing"
                if occupied
                else "exit clearance"
            )
            if removed is not None and not engine.evaluation_mode:
                engine.record_invalidation(removed, reason)
                engine.telemetry.record_reservation(
                    engine.now,
                    task_id=removed.task_id,
                    order_id=removed.order_id,
                    zone_id=removed.zone_id,
                    entry_s=removed.entry_s,
                    exit_s=removed.exit_s,
                    status="INVALIDATED",
                    reason=reason,
                )
            engine.emit("RESERVATION_INVALID", task_id=task_id, reason=reason)
            engine.request_replan("physical_repair")
            continue
        release_local_slot(s, task.zone_id, task.id)
        carrier.state, carrier.entered_s, carrier.position_m = "ON_BELT", engine.now, start
        carrier.buffer_slot_idx = None
        if not engine.evaluation_mode:
            engine._predicted_conveyor_s[carrier.id] = engine.predictor.conveyor_seconds(task.zone_id, c)
        task.status = "IN_TRANSIT"
        item.location = carrier.id
        reservation.entry_s = engine.now
        reservation.crossings = candidate_crossings
        reservation.exit_s = candidate_exit_s
        reservation.committed = True
        reservation.status = "EXECUTING"
        reservation.reason = "belt_entered"
        if not engine.evaluation_mode:
            engine.telemetry.record_reservation(
                engine.now,
                task_id=reservation.task_id,
                order_id=reservation.order_id,
                zone_id=reservation.zone_id,
                entry_s=reservation.entry_s,
                exit_s=reservation.exit_s,
                status="EXECUTING",
                reason="belt_entered",
            )
        engine.emit("BELT_ENTERED", carrier_id=carrier.id, item_id=carrier.item_id, order_id=carrier.order_id)


def advance_belt(engine):
    if engine.state.belt_stopped_until_s is not None:
        return
    s, c = engine.state, engine.config
    exit_key = engine.book.point_key(c.belt_length_m)
    for carrier in s.carriers.values():
        if carrier.state != "ON_BELT":
            continue
        carrier.position_m = min(c.belt_length_m, carrier.position_m + c.belt_speed_mps * c.tick_s)
        if carrier.position_m >= c.belt_length_m - 1e-8:
            carrier.position_m = c.belt_length_m
            carrier.state, carrier.arrived_s = "CONSOLIDATION", engine.now
            topo = getattr(engine, "topology", None)
            if topo is not None:
                slot_id = topo.choose_free_consolidation_slot(set(s.consolidation_slot_map.values()), c.consolidation_slots)
                assert slot_id is not None, "no free physical consolidation slot available"
                s.consolidation_slot_map[carrier.item_id] = slot_id
                carrier.consolidation_slot_id = slot_id
            if not engine.evaluation_mode and carrier.entered_s is not None:
                pred_conv = engine._predicted_conveyor_s.pop(
                    carrier.id,
                    engine.predictor.conveyor_seconds(carrier.zone_id, c),
                )
                engine.predictor.observe_conveyor(
                    carrier.zone_id,
                    round(engine.now - carrier.entered_s, 9),
                    predicted_s=pred_conv,
                    time_s=engine.now,
                    carrier_id=carrier.id,
                )
            s.items[carrier.item_id].location = "CONSOLIDATION"
            s.tasks[carrier.task_id].status = "DELIVERED"
            # Keep exit clearance until the complete carrier and safety gap clear the transfer.
            reservation = engine.book.entries.get(carrier.task_id)
            if reservation:
                reservation.exit_s = engine.now
                reservation.crossings[exit_key] = engine.now
                reservation.status = "COMPLETED"
                reservation.reason = "component_arrived"
                if not engine.evaluation_mode:
                    engine.telemetry.record_reservation(
                        engine.now,
                        task_id=reservation.task_id,
                        order_id=reservation.order_id,
                        zone_id=reservation.zone_id,
                        entry_s=reservation.entry_s,
                        exit_s=reservation.exit_s,
                        status="COMPLETED",
                        reason="component_arrived",
                    )
            engine.emit("COMPONENT_ARRIVED", carrier_id=carrier.id, item_id=carrier.item_id, order_id=carrier.order_id)
            order = s.orders[carrier.order_id]
            if order.status == "PREPARING" and all(s.items[i].location == "CONSOLIDATION" for i in order.item_ids):
                order.status = "WAITING_PACKING"
                order.ready_for_packing_s = engine.now
                engine.emit("ORDER_READY_FOR_PACKING", order_id=order.id, ready_s=engine.now)
            engine.request_replan("component_arrived")
