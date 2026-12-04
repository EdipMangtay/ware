from __future__ import annotations
import math

from warehouse_core.optimization.representation import Priorities
from warehouse_core.planning.reservations import Reservation, ReservationBook
from warehouse_core.planning.schedule_builder import BuiltSchedule, PlanItem, ScheduleBuilder
from warehouse_core.resources.conveyor import refresh_active_reservations
from warehouse_core.resources.robots import ready_estimate


def _record_reservation(engine, res, status: str, reason: str = "") -> None:
    if engine.evaluation_mode:
        return
    engine.telemetry.record_reservation(
        engine.now,
        task_id=res.task_id,
        order_id=res.order_id,
        zone_id=res.zone_id,
        entry_s=res.entry_s,
        exit_s=res.exit_s,
        status=status,
        reason=reason,
    )


def validate_existing_reservations(engine, rebuild: bool = False) -> bool:
    """Refresh active belt reservations and detect/revise physically invalid pending reservations.

    Returns True if any reservation was revised or invalidated (triggering a schedule rebuild).
    """
    refresh_active_reservations(engine)
    s, c, now = engine.state, engine.config, engine.now
    if s.belt_stopped_until_s is not None:
        return False
    changed = False
    for task_id, reservation in list(engine.book.entries.items()):
        task = s.tasks[task_id]
        if task.status == "IN_TRANSIT":
            reservation.status = "EXECUTING"
            continue
        if task.status == "DELIVERED":
            reservation.status = "COMPLETED"
            if reservation.exit_s + engine.book.headway_s <= now + 1e-8:
                engine.book.cancel(task_id)
            continue
        if task.status == "QUEUED":
            missing_dest = task.order_id not in s.consolidation
            if missing_dest or reservation.entry_s < now - 1e-8 or rebuild:
                removed = engine.book.cancel(task_id)
                if removed is not None and (missing_dest or reservation.entry_s < now - 1e-8):
                    _record_reservation(
                        engine,
                        removed,
                        "INVALIDATED" if missing_dest else "REVISED",
                        "destination_capacity" if missing_dest else "stale_queued_plan",
                    )
                    changed = True
            continue
        # Active PREPARING / READY task reservation validation
        estimate = ready_estimate(engine, task)
        missing_dest = task.order_id not in s.consolidation
        invalid = missing_dest or estimate > reservation.entry_s + 1e-8 or reservation.entry_s < now - 1e-8
        committed = reservation.entry_s <= now + c.commitment_s + 1e-8
        if committed and not invalid and reservation.status != "COMMITTED":
            reservation.committed = True
            reservation.status = "COMMITTED"
            _record_reservation(engine, reservation, "COMMITTED", "commitment_window")
        else:
            reservation.committed = committed
        if invalid or (rebuild and not committed):
            removed = engine.book.cancel(task_id)
            if invalid:
                changed = True
                engine.telemetry.reservation_revisions += 1
                if reservation.entry_s <= now + 1e-8 and task.status != "READY":
                    engine.telemetry.reservation_misses += 1
                reason = "destination_capacity" if missing_dest else "preparation_delay"
                if removed is not None:
                    engine.record_invalidation(removed, reason)
                    _record_reservation(
                        engine,
                        removed,
                        "INVALIDATED" if missing_dest else "REVISED",
                        reason,
                    )
                engine.emit(
                    "RESERVATION_REVISED",
                    task_id=task_id,
                    old_entry_s=reservation.entry_s,
                    ready_estimate_s=estimate,
                    reason=reason,
                )
                engine.request_replan("preparation_delay")
    return changed


def simple_repair_schedule(engine, priorities: Priorities, plan_version: int | None = None) -> BuiltSchedule:
    """H3 simple-repair mode: preserve ALL still-valid reservations & existing priorities,
    and shift ONLY invalidated/unbooked reservations to the earliest physically feasible slots.

    Never reruns joint optimization and never reorders preparation or conveyor priorities,
    while obeying every physical constraint (carrier spacing, downstream merges, exit clearance,
    local buffers, consolidation capacity, and packing rules).
    """
    s, c, now = engine.state, engine.config, engine.now
    version = engine.plan_version + 1 if plan_version is None else plan_version
    vbook = ReservationBook(c)
    belt_available_s = (
        round(math.ceil((s.belt_stopped_until_s - 1e-9) / c.tick_s) * c.tick_s, 9)
        if s.belt_stopped_until_s is not None and s.belt_stopped_until_s > now + 1e-9
        else now
    )

    # 1. Lock physically executing ON_BELT carriers and recent exit-clearance arrivals.
    for carrier in s.carriers.values():
        if carrier.state == "ON_BELT":
            zone = engine.zones[carrier.zone_id]
            eq_entry = now - (carrier.position_m - zone.entry_m) / c.belt_speed_mps
            crossings = vbook.crossings(zone.id, eq_entry)
            exit_s = vbook.discrete_exit_s(crossings, now)
            vbook.entries[carrier.task_id] = Reservation(
                task_id=carrier.task_id,
                order_id=carrier.order_id,
                zone_id=zone.id,
                entry_s=eq_entry,
                exit_s=exit_s,
                crossings=crossings,
                committed=True,
                status="EXECUTING",
                reason="on_belt",
            )
        elif carrier.arrived_s is not None and carrier.arrived_s + vbook.headway_s > now - 1e-8:
            zone = engine.zones[carrier.zone_id]
            exit_key = vbook.point_key(c.belt_length_m)
            vbook.entries[carrier.task_id] = Reservation(
                task_id=carrier.task_id,
                order_id=carrier.order_id,
                zone_id=zone.id,
                entry_s=carrier.entered_s if carrier.entered_s is not None else carrier.arrived_s,
                exit_s=carrier.arrived_s,
                crossings={exit_key: carrier.arrived_s},
                committed=True,
                status="COMPLETED",
                reason="exit_clearance",
            )

    # 2. Preserve ALL still-valid existing reservations (both within and beyond commitment_s).
    preserved_ids: set[str] = set()
    for tid, res in sorted(engine.book.entries.items(), key=lambda pair: (pair[1].entry_s, pair[0])):
        task = s.tasks.get(tid)
        if task is None or task.status not in {"PREPARING", "READY"}:
            continue
        if task.order_id not in s.consolidation:
            continue
        est = ready_estimate(engine, task)
        if res.entry_s < max(belt_available_s, est, now) - 1e-8:
            continue
        crossings = vbook.crossings(task.zone_id, res.entry_s)
        exit_s = vbook.discrete_exit_s(crossings, res.entry_s)
        conflict = False
        for peer in vbook.entries.values():
            for pt in crossings.keys() & peer.crossings.keys():
                if abs(crossings[pt] - peer.crossings[pt]) < vbook.headway_s - 1e-8:
                    conflict = True
                    break
            if conflict or abs(exit_s - peer.exit_s) < vbook.headway_s - 1e-8:
                conflict = True
                break
        if not conflict:
            committed = res.entry_s <= now + c.commitment_s + 1e-8
            vbook.entries[tid] = Reservation(
                task_id=tid,
                order_id=task.order_id,
                zone_id=task.zone_id,
                entry_s=res.entry_s,
                exit_s=exit_s,
                crossings=crossings,
                committed=committed,
                status="COMMITTED" if committed else "PLANNED",
                reason="preserved_valid_reservation",
            )
            preserved_ids.add(tid)

    # 3. Shift ONLY invalidated or missing reservations for admitted active tasks to earliest feasible slots.
    active_conveyor_order = [
        tid for tid in priorities.conveyor
        if tid in s.tasks and s.tasks[tid].status in {"READY", "PREPARING"} and s.tasks[tid].order_id in s.consolidation
    ]
    for tid in sorted(s.tasks):
        t = s.tasks[tid]
        if t.status in {"READY", "PREPARING"} and t.order_id in s.consolidation and tid not in active_conveyor_order:
            active_conveyor_order.append(tid)

    plan_items: dict[str, PlanItem] = {}
    unscheduled: list[str] = []

    for tid in active_conveyor_order:
        task = s.tasks[tid]
        est_ready = ready_estimate(engine, task)
        if tid in preserved_ids:
            res = vbook.entries[tid]
            status = res.status
            reason = res.reason
        else:
            res = vbook.reserve(
                tid,
                task.order_id,
                task.zone_id,
                max(belt_available_s, est_ready),
                True,
                now,
                status="REVISED",
                reason="simple_repair_shift",
            )
            status = "REVISED" if res is not None else "INVALIDATED"
            reason = "simple_repair_shift" if res is not None else "reservation_horizon_exceeded"
            if res is not None and res.entry_s <= now + c.commitment_s + 1e-8:
                res.committed = True
                if task.status == "READY":
                    res.status = "COMMITTED"
                    status = "COMMITTED"
            if res is None:
                unscheduled.append(tid)
        plan_items[tid] = PlanItem(
            task_id=tid,
            order_id=task.order_id,
            item_id=task.item_id,
            zone_id=task.zone_id,
            robot_id=task.robot_id,
            status=status,
            earliest_start_s=task.started_s if task.started_s is not None else now,
            planned_start_s=task.started_s if task.started_s is not None else now,
            planned_ready_s=est_ready,
            planned_entry_s=res.entry_s if res is not None else None,
            planned_exit_s=res.exit_s if res is not None else None,
            crossings=dict(res.crossings) if res is not None else {},
            reason=reason,
        )

    # 4. Keep admitted QUEUED tasks eligible in their existing preparation priority order (no re-optimization).
    for tid in priorities.preparation:
        task = s.tasks.get(tid)
        if task is None or task.status != "QUEUED" or task.order_id not in s.consolidation:
            continue
        est_ready = ready_estimate(engine, task)
        plan_items[tid] = PlanItem(
            task_id=tid,
            order_id=task.order_id,
            item_id=task.item_id,
            zone_id=task.zone_id,
            robot_id=None,
            status="PLANNED",
            earliest_start_s=now,
            planned_start_s=now,
            planned_ready_s=est_ready,
            planned_entry_s=None,
            planned_exit_s=None,
            crossings={},
            reason="simple_repair_preserved_order",
        )

    feasible = len(unscheduled) == 0
    return BuiltSchedule(
        time_s=now,
        plan_version=version,
        policy=engine.policy,
        feasible=feasible,
        infeasibility_reason=(f"unscheduled active tasks: {', '.join(unscheduled[:5])}" if not feasible else None),
        preparation_order=tuple(tid for tid in priorities.preparation if tid in s.tasks),
        conveyor_order=tuple(tid for tid in priorities.conveyor if tid in s.tasks),
        admission_order=(),
        tasks=plan_items,
        orders={},
        reservations=dict(vbook.entries),
        delayed_tasks=(),
        advanced_tasks=(),
        unscheduled_tasks=tuple(unscheduled),
        estimated_mean_completion_s=None,
    )


def apply_schedule(engine, schedule: BuiltSchedule, trigger: str = "refresh") -> None:
    """Apply a BuiltSchedule's planned/committed reservations to engine.book and record timelines."""
    s, c, now = engine.state, engine.config, engine.now
    engine.schedule = schedule
    engine.plan_version = schedule.plan_version

    if not engine.evaluation_mode:
        engine.telemetry.record_plan(schedule, trigger=trigger)

    # While belt is stopped, active IN_TRANSIT / DELIVERED clearance entries stay locked;
    # pending future entries remain in `engine.schedule` (guiding delayed prep starts) until restart.
    if s.belt_stopped_until_s is not None:
        return

    previous_entries = dict(engine.book.entries)
    # Remove uncommitted non-executing entries superseded by the new schedule.
    for tid, old_res in list(engine.book.entries.items()):
        task = s.tasks[tid]
        if task.status in {"IN_TRANSIT", "DELIVERED"}:
            continue
        new_res = schedule.reservations.get(tid)
        if new_res is None:
            if not old_res.committed:
                engine.book.cancel(tid)
                _record_reservation(engine, old_res, "REVISED", "superseded_by_schedule")
        elif abs(new_res.entry_s - old_res.entry_s) > 1e-8:
            engine.book.cancel(tid)
            _record_reservation(engine, old_res, "REVISED", f"shifted_to_{new_res.entry_s}")

    # Install schedule reservations into engine.book (for admitted tasks).
    for tid, res in sorted(schedule.reservations.items(), key=lambda pair: (pair[1].entry_s, pair[0])):
        task = s.tasks.get(tid)
        if task is None or task.status in {"IN_TRANSIT", "DELIVERED"}:
            continue
        if task.order_id not in s.consolidation:
            continue
        old_res = previous_entries.get(tid)
        is_new = tid not in engine.book.entries
        status = "COMMITTED" if res.entry_s <= now + c.commitment_s + 1e-8 else res.status
        res.status = status
        res.committed = status in {"COMMITTED", "EXECUTING", "COMPLETED"}
        engine.book.entries[tid] = res
        if is_new:
            prev_invalid_entry = None if engine.evaluation_mode else engine.telemetry.last_invalidated_entry.pop(tid, None)
            ref_entry = old_res.entry_s if old_res is not None else prev_invalid_entry
            shifted = ref_entry is not None and abs(ref_entry - res.entry_s) > 1e-8
            if shifted and not engine.evaluation_mode and res.entry_s > ref_entry + 1e-8:
                engine.telemetry.record_reservation_delay(now, res.entry_s - ref_entry)
            _record_reservation(
                engine,
                res,
                "REVISED" if shifted else status,
                res.reason or ("rebooked" if shifted else "schedule_builder"),
            )
            engine.emit("TRANSFER_RESERVED", **vars(res))


def schedule_transfers(engine, rebuild: bool = False, trigger: str = "refresh") -> BuiltSchedule:
    """Validate existing reservations, build/refresh the joint schedule, and apply reservations."""
    invalidated = validate_existing_reservations(engine, rebuild=rebuild)
    if rebuild or invalidated or engine.schedule is None:
        schedule = ScheduleBuilder.build(engine, engine.plan)
        apply_schedule(engine, schedule, trigger=trigger)
        return schedule
    # Keep reservations synced for any active PREPARING/READY tasks without full rebuild if needed.
    s, now = engine.state, engine.now
    if s.belt_stopped_until_s is None:
        missing_active = any(
            t.status in {"PREPARING", "READY"} and t.order_id in s.consolidation and tid not in engine.book.entries
            for tid, t in s.tasks.items()
        )
        if missing_active:
            schedule = ScheduleBuilder.build(engine, engine.plan)
            apply_schedule(engine, schedule, trigger="sync_missing")
            return schedule
    return engine.schedule
