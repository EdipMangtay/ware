"""Zone Agent owning local robots, local buffer checks, timestamped observation, and execution feedback."""
from __future__ import annotations

from dataclasses import dataclass
import math

from warehouse_core.coordination.messages import (
    RobotObservation,
    ZoneExecutionFeedback,
    ZoneObservation,
)
from warehouse_core.resources.buffers import claim_local_slot, local_claims
from warehouse_core.resources.robots import (
    choose_robot,
    is_battery_suitable,
    is_robot_eligible,
    ready_estimate,
    start_charging,
    start_task,
)


def _expected_robot_available_s(engine, robot) -> float:
    """Observable expected time when robot becomes IDLE and eligible again (zero private duration leakage)."""
    s, c, now = engine.state, engine.config, engine.now
    if robot.state == "IDLE":
        if is_battery_suitable(robot, c):
            return now
        return round(now + c.charge_s, 9)
    if robot.state == "CHARGING":
        elapsed = max(0.0, now - robot.phase_started_s)
        return round(now + max(c.tick_s, c.charge_s - elapsed), 9)
    if robot.state == "FAILED":
        restore = (
            math.ceil((robot.failed_until_s - 1e-9) / c.tick_s) * c.tick_s
            if robot.failed_until_s is not None and robot.failed_until_s > now + 1e-9
            else now
        )
        if robot.task_id and robot.task_id in s.tasks:
            base = ready_estimate(engine, s.tasks[robot.task_id])
            needs_charge = (robot.jobs_since_charge + 1) >= c.battery_tasks
            return round(base + (c.charge_s if needs_charge else 0.0), 9)
        if robot.interrupted_state == "CHARGING":
            elapsed = max(0.0, now - robot.phase_started_s)
            return round(restore + max(c.tick_s, c.charge_s - elapsed), 9)
        return round(restore, 9)
    if robot.task_id and robot.task_id in s.tasks:
        base = ready_estimate(engine, s.tasks[robot.task_id])
        needs_charge = (robot.jobs_since_charge + 1) >= c.battery_tasks
        return round(base + (c.charge_s if needs_charge else 0.0), 9)
    return now


@dataclass(frozen=True)
class ZoneAgent:
    zone_id: str

    def execute(self, engine, priorities, schedule=None) -> ZoneExecutionFeedback:
        """Execute approved global preparation decisions subject to local physical constraints.

        Uses the shared deterministic earliest-expected-completion robot assignment rule across
        all policies and returns explicit local execution feedback without ever overriding
        global conveyor reservations or mutating physical invariants.
        """
        zone = engine.zones[self.zone_id]
        s, now = engine.state, engine.now
        c = engine.config
        record_fb = not engine.evaluation_mode
        zone_robots_map = getattr(engine, "zone_robots", None)
        if zone_robots_map is not None:
            z_robots = zone_robots_map[self.zone_id]
        else:
            z_robots = tuple(sorted((r for r in s.robots.values() if r.zone_id == self.zone_id), key=lambda r: r.id))

        charging_started: list[str] = []
        active_interruptions: list[str] = []
        accepted_tasks: list[dict] = []
        deferred_tasks: list[dict] = []

        # Any idle robot that no longer satisfies battery suitability must charge before dispatch.
        has_eligible_robot = False
        for robot in z_robots:
            if robot.state == "FAILED":
                if record_fb:
                    active_interruptions.append(robot.id)
            elif robot.state == "IDLE":
                if not is_battery_suitable(robot, c):
                    started = start_charging(engine, robot)
                    if started and record_fb:
                        charging_started.append(robot.id)
                elif robot.task_id is None and robot.failed_until_s is None:
                    has_eligible_robot = True

        ordered_ids = schedule.preparation_order if schedule is not None else priorities
        buf_claims = s.local_buffers[self.zone_id]
        tasks = s.tasks
        consolidation = s.consolidation
        sched_tasks = schedule.tasks if schedule is not None else None

        # Fast path: no eligible robot or full local buffer -> zero tasks can be dispatched this tick.
        if not has_eligible_robot or len(buf_claims) >= zone.buffer_slots:
            if record_fb:
                reason = "local_buffer_full" if len(buf_claims) >= zone.buffer_slots else "no_eligible_robot"
                for task_id in ordered_ids:
                    task = tasks.get(task_id)
                    if task is not None and task.zone_id == self.zone_id and task.status == "QUEUED":
                        deferred_tasks.append(
                            dict(
                                task_id=task.id,
                                order_id=task.order_id,
                                reason="unadmitted_order" if task.order_id not in consolidation else reason,
                            )
                        )
            return ZoneExecutionFeedback(
                zone_id=self.zone_id,
                time_s=now,
                tick=s.tick,
                plan_version=schedule.plan_version if schedule is not None else engine.plan_version,
                accepted_tasks=(),
                deferred_tasks=tuple(deferred_tasks),
                charging_started=tuple(charging_started),
                active_interruptions=tuple(active_interruptions),
                completed_ready_tasks=tuple(
                    t.id for t in tasks.values() if t.zone_id == self.zone_id and t.status == "READY"
                ) if record_fb else (),
            )

        # Anti-deadlock fallback: active_in_zone equals bool(s.local_buffers[zone_id]) by buffer invariant.
        active_in_zone = bool(buf_claims)
        no_robot_left = False
        for task_id in ordered_ids:
            task = tasks.get(task_id)
            if task is None or task.zone_id != self.zone_id or task.status != "QUEUED":
                continue
            if task.order_id not in consolidation:
                if record_fb:
                    deferred_tasks.append(dict(task_id=task.id, order_id=task.order_id, reason="unadmitted_order"))
                continue
            if len(buf_claims) >= zone.buffer_slots:
                if record_fb:
                    deferred_tasks.append(dict(task_id=task.id, order_id=task.order_id, reason="local_buffer_full"))
                continue
            if no_robot_left:
                if record_fb:
                    deferred_tasks.append(dict(task_id=task.id, order_id=task.order_id, reason="no_eligible_robot"))
                continue
            plan_item = sched_tasks.get(task_id) if sched_tasks is not None else None
            # Honor conveyor-aware delayed preparation start when a valid future entry is planned.
            if (
                plan_item is not None
                and plan_item.planned_entry_s is not None
                and plan_item.planned_start_s > now + 1e-8
            ):
                if record_fb:
                    deferred_tasks.append(
                        dict(
                            task_id=task.id,
                            order_id=task.order_id,
                            reason=f"conveyor_aware_delay_until_{plan_item.planned_start_s:.1f}s",
                        )
                    )
                continue
            # If the task is unscheduled due to temporary horizon pressure and zone is idle, allow forward progress.
            if (
                plan_item is not None
                and plan_item.planned_entry_s is None
                and active_in_zone
            ):
                if record_fb:
                    deferred_tasks.append(dict(task_id=task.id, order_id=task.order_id, reason="horizon_pressure_deferred"))
                continue
            robot = choose_robot(engine, task)
            if robot is None:
                no_robot_left = True
                if record_fb:
                    deferred_tasks.append(dict(task_id=task.id, order_id=task.order_id, reason="no_eligible_robot"))
                    continue
                break
            if not claim_local_slot(s, zone, task.id):
                if record_fb:
                    deferred_tasks.append(dict(task_id=task.id, order_id=task.order_id, reason="local_buffer_full"))
                continue
            start_task(engine, task, robot)
            active_in_zone = True
            if record_fb:
                accepted_tasks.append(
                    dict(
                        task_id=task.id,
                        order_id=task.order_id,
                        robot_id=robot.id,
                        expected_ready_s=ready_estimate(engine, task),
                    )
                )
            if plan_item is not None:
                plan_item.status = "EXECUTING"
                plan_item.robot_id = robot.id
                if record_fb:
                    if plan_item.delayed_start:
                        engine.telemetry.delayed_preparations += 1
                    if plan_item.advanced_for_conveyor:
                        engine.telemetry.conveyor_advancements += 1
            # Transparently record deferral if a later-arriving order's task started ahead of an older
            # un-delayed admitted order's queued task in this zone.
            if record_fb:
                this_arr = s.orders[task.order_id].arrival_s
                for other in tasks.values():
                    if (
                        other.zone_id == self.zone_id
                        and other.status == "QUEUED"
                        and other.order_id in consolidation
                        and s.orders[other.order_id].arrival_s < this_arr - 1e-9
                    ):
                        other_plan = sched_tasks.get(other.id) if sched_tasks is not None else None
                        if other_plan is None or not other_plan.delayed_start:
                            engine.telemetry.record_deferral(other.order_id)

        return ZoneExecutionFeedback(
            zone_id=self.zone_id,
            time_s=now,
            tick=s.tick,
            plan_version=schedule.plan_version if schedule is not None else engine.plan_version,
            accepted_tasks=tuple(accepted_tasks),
            deferred_tasks=tuple(deferred_tasks),
            charging_started=tuple(charging_started),
            active_interruptions=tuple(active_interruptions),
            completed_ready_tasks=tuple(
                t.id for t in tasks.values() if t.zone_id == self.zone_id and t.status == "READY"
            ) if record_fb else (),
        )

    def dispatch(self, engine, priorities, schedule=None):
        """Backward-compatible wrapper around execute()."""
        return self.execute(engine, priorities, schedule=schedule)

    def observe_state(self, engine, *, revision: int = 0) -> ZoneObservation:
        """Produce a complete, structured, timestamped local observation using only physical state."""
        s, c, now = engine.state, engine.config, engine.now
        zone = engine.zones[self.zone_id]
        tasks = [t for t in s.tasks.values() if t.zone_id == self.zone_id]
        zone_robots_map = getattr(engine, "zone_robots", None)
        zone_robots = (
            zone_robots_map[self.zone_id]
            if zone_robots_map is not None
            else tuple(sorted((r for r in s.robots.values() if r.zone_id == self.zone_id), key=lambda r: r.id))
        )

        robot_obs: list[RobotObservation] = []
        eligible_count = 0
        waiting_for_charger_count = 0
        failed_resources: list[str] = []
        topo = getattr(engine, "topology", None)
        for r in zone_robots:
            eligible = is_robot_eligible(engine, r, self.zone_id)
            if eligible:
                eligible_count += 1
            if r.state == "FAILED":
                failed_resources.append(r.id)
            if r.state == "IDLE" and not is_battery_suitable(r, c):
                waiting_for_charger_count += 1
            if topo is not None:
                eff_state = r.interrupted_state if r.state == "FAILED" else r.state
                shelf_id = s.tasks[r.task_id].shelf_id if (r.task_id and r.task_id in s.tasks) else None
                pos, _ = topo.sample_robot_world(
                    r.zone_id,
                    r.lane,
                    eff_state or r.state,
                    r.distance_m,
                    shelf_id=shelf_id,
                    charger_id=r.charger_id,
                )
            else:
                pos = (round(zone.entry_m + r.lane * 1.5, 4), 0.0, round(-3.0 - r.distance_m, 4))
            robot_obs.append(
                RobotObservation(
                    robot_id=r.id,
                    zone_id=r.zone_id,
                    lane=r.lane,
                    distance_m=round(r.distance_m, 4),
                    position=pos,
                    state=r.state,
                    eligible=eligible,
                    battery_suitable=is_battery_suitable(r, c),
                    jobs_since_charge=r.jobs_since_charge,
                    battery_tasks_limit=c.battery_tasks,
                    charging=r.state == "CHARGING",
                    failed=r.state == "FAILED",
                    failed_until_s=r.failed_until_s,
                    active_task_id=r.task_id,
                    expected_available_s=_expected_robot_available_s(engine, r),
                )
            )

        active_tasks = tuple(t.id for t in tasks if t.status == "PREPARING")
        queued_tasks = tuple(t.id for t in tasks if t.status == "QUEUED")
        prepared_items = tuple(t.item_id for t in tasks if t.status == "READY")
        ready_estimates = {
            t.id: ready_estimate(engine, t)
            for t in tasks
            if t.status in {"PREPARING", "READY"}
        }
        reserved_buf = local_claims(s, self.zone_id)
        actual_buf = len(prepared_items)

        # Deferred queued tasks with explicit physical reasons
        sched_tasks = engine.schedule.tasks if getattr(engine, "schedule", None) is not None else None
        deferred: list[dict[str, str]] = []
        for t in tasks:
            if t.status != "QUEUED":
                continue
            if t.order_id not in s.consolidation:
                deferred.append(dict(task_id=t.id, order_id=t.order_id, reason="awaiting_consolidation_admission"))
            elif reserved_buf >= zone.buffer_slots:
                deferred.append(dict(task_id=t.id, order_id=t.order_id, reason="local_buffer_full"))
            elif eligible_count == 0:
                deferred.append(dict(task_id=t.id, order_id=t.order_id, reason="no_eligible_robot"))
            elif sched_tasks is not None and t.id in sched_tasks:
                pi = sched_tasks[t.id]
                if pi.planned_entry_s is not None and pi.planned_start_s > now + 1e-8:
                    deferred.append(
                        dict(
                            task_id=t.id,
                            order_id=t.order_id,
                            reason=f"conveyor_aware_delay_until_{pi.planned_start_s:.1f}s",
                        )
                    )

        local_constraints = dict(
            buffer_backpressure=reserved_buf >= zone.buffer_slots,
            all_robots_busy_or_unavailable=eligible_count == 0,
            has_failed_robot=bool(failed_resources),
            has_charging_robot=any(r.state == "CHARGING" for r in zone_robots),
            waiting_for_charger=waiting_for_charger_count,
            belt_stopped=s.belt_stopped_until_s is not None,
        )
        if topo is not None:
            tz = topo.zones[self.zone_id]
            cap = getattr(engine, "effective_charging_capacity", len(topo.charger_order))
            local_constraints.update(
                layout_zone_id=tz.layout_zone_id,
                display_name=tz.display_name,
                bounds=list(tz.bounds),
                rack_count=tz.rack_count,
                induction_id=tz.induction_id,
                available_charging_bays=max(0, cap - len(s.charging_bays)),
                total_charging_bays=cap,
                preferred_charger_free=tz.preferred_charger_id not in s.charging_bays,
            )

        return ZoneObservation(
            zone_id=self.zone_id,
            observation_revision=revision,
            time_s=now,
            tick=s.tick,
            entry_m=zone.entry_m,
            pick_distance_m=zone.pick_distance_m,
            robot_ids=tuple(r.id for r in zone_robots),
            robots=tuple(robot_obs),
            eligible_robots=eligible_count,
            active_tasks=active_tasks,
            queued_tasks=queued_tasks,
            prepared_items=prepared_items,
            estimated_preparation_times=ready_estimates,
            local_buffer_capacity=zone.buffer_slots,
            actual_buffer_occupancy=actual_buf,
            reserved_buffer_capacity=reserved_buf,
            failed_resources=tuple(failed_resources),
            local_workload=len(active_tasks) + len(queued_tasks) + actual_buf,
            deferred_tasks=tuple(deferred),
            local_constraints=local_constraints,
        )

    def observe(self, engine):
        """Backward-compatible snapshot dict used by telemetry.snapshot."""
        return self.observe_state(engine).to_snapshot_dict()
