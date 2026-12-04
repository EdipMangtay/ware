"""Exclusive robot phases on dedicated zone lanes or real 2D large-warehouse aisle routes."""
from __future__ import annotations
import math

from warehouse_core.domain.models import Carrier, Robot, PickTask
from warehouse_core.prediction.duration import quantize


def task_pick_distance(engine, task: PickTask | None, zone_id: str | None = None) -> float:
    """Actual route distance (m) for a task: per-shelf collision-free route in large_warehouse_v1 or zone pick_distance_m."""
    if task is not None and task.route_distance_m is not None:
        return task.route_distance_m
    zid = task.zone_id if task is not None else zone_id
    assert zid is not None
    return engine.zones[zid].pick_distance_m


def is_battery_suitable(robot: Robot, config) -> bool:
    """A robot must have remaining task capacity before charging to accept a new task."""
    return robot.jobs_since_charge < config.battery_tasks


def is_robot_eligible(engine, robot: Robot, zone_id: str) -> bool:
    if robot.zone_id != zone_id or robot.state != "IDLE":
        return False
    if robot.task_id is not None or robot.failed_until_s is not None:
        return False
    if not is_battery_suitable(robot, engine.config):
        return False
    return not any(item.location == robot.id for item in engine.state.items.values())


def expected_task_completion_s(engine, robot: Robot, task: PickTask) -> float:
    """Observable expected completion time (to local buffer drop) for assigning task to robot."""
    dist = task_pick_distance(engine, task)
    return round(
        engine.now + engine.predictor.preparation_seconds(task.zone_id, robot.distance_m, engine.config, pick_distance_m=dist),
        9,
    )


def choose_robot(engine, task: PickTask) -> Robot | None:
    """Shared deterministic assignment: earliest expected completion among eligible robots."""
    dist = task_pick_distance(engine, task)
    eligible = [r for r in engine.state.robots.values() if is_robot_eligible(engine, r, task.zone_id)]
    if not eligible:
        return None
    return min(
        eligible,
        key=lambda r: (
            expected_task_completion_s(engine, r, task),
            max(0.0, dist - r.distance_m),
            r.jobs_since_charge,
            r.id,
        ),
    )


def _allocate_local_buffer_slot(engine, zone_id: str) -> int | None:
    """Allocate a unique unoccupied physical staging slot index inside the zone's local buffer."""
    topo = getattr(engine, "topology", None)
    if topo is None:
        return None
    zone = engine.zones[zone_id]
    used = {
        c.buffer_slot_idx
        for c in engine.state.carriers.values()
        if c.zone_id == zone_id and c.state == "LOCAL_BUFFER" and c.buffer_slot_idx is not None
    }
    for idx in range(zone.buffer_slots):
        if idx not in used:
            return idx
    return len(used)


def start_charging(engine, robot: Robot) -> bool:
    """Start charging if an exclusive physical charging bay is available (unlimited when topology is None)."""
    assert robot.state == "IDLE" and robot.task_id is None
    topo = getattr(engine, "topology", None)
    if topo is not None:
        cap = getattr(engine, "effective_charging_capacity", len(topo.charger_order))
        bay_id = topo.choose_free_charger(robot.zone_id, engine.state.charging_bays, cap)
        if bay_id is None:
            return False
        engine.state.charging_bays[bay_id] = robot.id
        robot.charger_id = bay_id
    set_phase(engine, robot, "CHARGING", engine.config.charge_s)
    return True


def start_task(engine, task: PickTask, robot: Robot) -> None:
    assert is_robot_eligible(engine, robot, task.zone_id), f"robot {robot.id} is not eligible for {task.id}"
    assert task.status == "QUEUED" and task.robot_id is None, f"task {task.id} is not queued"
    now = engine.now
    expected_s = expected_task_completion_s(engine, robot, task)
    if not engine.evaluation_mode:
        engine._predicted_prep_s[task.id] = round(expected_s - now, 9)
    task.status, task.robot_id, task.started_s = "PREPARING", robot.id, now
    robot.task_id = task.id
    set_phase(engine, robot, "ASSIGNED", engine.config.tick_s)
    engine.emit(
        "TASK_ASSIGNED",
        task_id=task.id,
        order_id=task.order_id,
        robot_id=robot.id,
        expected_ready_s=expected_s,
        reason="earliest expected completion, battery suitability, robot ID",
    )


def set_phase(engine, robot: Robot, phase: str, duration: float) -> None:
    robot.state = phase
    robot.remaining_s = 0.0 if phase == "IDLE" else quantize(duration, engine.config)
    robot.phase_started_s = engine.now
    engine.emit("ROBOT_PHASE", robot_id=robot.id, task_id=robot.task_id, phase=phase)


def advance_robots(engine) -> None:
    c, s, dt = engine.config, engine.state, engine.config.tick_s
    for robot in s.robots.values():
        if robot.state == "FAILED":
            robot.phase_started_s = round(robot.phase_started_s + dt, 9)
            continue
        if robot.state == "IDLE":
            continue
        zone = engine.zones[robot.zone_id]
        task = s.tasks.get(robot.task_id) if robot.task_id else None
        target_dist = task_pick_distance(engine, task, robot.zone_id)
        robot.remaining_s = max(0.0, round(robot.remaining_s - dt, 9))
        if robot.state == "MOVING_TO_PICK":
            robot.distance_m = min(target_dist, robot.distance_m + c.robot_speed_mps * dt)
        elif robot.state == "CARRYING":
            robot.distance_m = max(0.0, robot.distance_m - c.robot_speed_mps * dt)
        if robot.remaining_s > 1e-8:
            continue
        if robot.state == "ASSIGNED":
            assert task is not None
            set_phase(engine, robot, "MOVING_TO_PICK", max(0.0, target_dist - robot.distance_m) / c.robot_speed_mps)
        elif robot.state == "MOVING_TO_PICK":
            assert task is not None
            robot.distance_m = target_dist
            if not engine.evaluation_mode:
                engine._predicted_pick_s[task.id] = quantize(engine.predictor.pick_seconds(zone.id, c), c)
            set_phase(engine, robot, "PICKING", engine.pick_duration(task))
        elif robot.state == "PICKING":
            assert task is not None
            # Completion at the end of this step; phase start is at previous step end.
            # Simulated candidate rollouts never treat synthetic picks as real observations.
            if not engine.evaluation_mode:
                pred_pick = engine._predicted_pick_s.pop(task.id, quantize(engine.predictor.pick_seconds(zone.id, c), c))
                engine.predictor.observe_pick(
                    zone.id,
                    round(engine.now - robot.phase_started_s, 9),
                    predicted_s=pred_pick,
                    time_s=engine.now,
                    item_id=task.item_id,
                )
            s.items[task.item_id].location = robot.id
            engine.emit("ITEM_PICKED", item_id=task.item_id, task_id=task.id, robot_id=robot.id)
            set_phase(engine, robot, "CARRYING", engine.predictor.carry_seconds(zone.id, c, pick_distance_m=target_dist))
        elif robot.state == "CARRYING":
            assert task is not None
            robot.distance_m = 0.0
            set_phase(engine, robot, "DROPPING", engine.predictor.drop_seconds(zone.id, c))
        elif robot.state == "DROPPING":
            assert task is not None
            task.status, task.ready_s, task.completed_s = "READY", engine.now, engine.now
            if not engine.evaluation_mode and task.started_s is not None:
                pred_prep = engine._predicted_prep_s.pop(
                    task.id,
                    engine.predictor.preparation_seconds(zone.id, 0.0, c, pick_distance_m=target_dist),
                )
                engine.predictor.observe_preparation(
                    zone.id,
                    round(engine.now - task.started_s, 9),
                    predicted_s=pred_prep,
                    time_s=engine.now,
                    task_id=task.id,
                )
            s.items[task.item_id].location = f"BUFFER:{zone.id}"
            cid = f"C:{task.item_id}"
            buf_slot = _allocate_local_buffer_slot(engine, zone.id)
            s.carriers[cid] = Carrier(
                cid,
                task.item_id,
                task.order_id,
                zone.id,
                task.id,
                position_m=zone.entry_m,
                buffer_slot_idx=buf_slot,
            )
            engine.emit("ITEM_READY", order_id=task.order_id, task_id=task.id, item_id=task.item_id, carrier_id=cid)
            robot.task_id = None
            robot.jobs_since_charge += 1
            if not is_battery_suitable(robot, c):
                topo = getattr(engine, "topology", None)
                if topo is not None:
                    cap = getattr(engine, "effective_charging_capacity", len(topo.charger_order))
                    bay_id = topo.choose_free_charger(robot.zone_id, s.charging_bays, cap)
                    if bay_id is not None:
                        s.charging_bays[bay_id] = robot.id
                        robot.charger_id = bay_id
                        set_phase(engine, robot, "CHARGING", c.charge_s)
                    else:
                        # All physical chargers occupied: remain IDLE (battery-ineligible) until a bay frees up.
                        set_phase(engine, robot, "IDLE", 0.0)
                else:
                    set_phase(engine, robot, "CHARGING", c.charge_s)
            else:
                set_phase(engine, robot, "IDLE", 0.0)
        elif robot.state == "CHARGING":
            if robot.charger_id is not None:
                s.charging_bays.pop(robot.charger_id, None)
                robot.charger_id = None
            robot.jobs_since_charge = 0
            set_phase(engine, robot, "IDLE", 0.0)
            engine.request_replan("robot_charged")


def ready_estimate(engine, task: PickTask) -> float:
    if task.status == "READY":
        return engine.now
    dist = task_pick_distance(engine, task)
    if task.status == "QUEUED" or task.robot_id is None:
        if getattr(engine, "schedule", None) is not None and task.id in engine.schedule.tasks:
            return engine.schedule.tasks[task.id].planned_ready_s
        robot = choose_robot(engine, task)
        if robot is not None:
            return expected_task_completion_s(engine, robot, task)
        c, zone = engine.config, engine.zones[task.zone_id]
        return round(
            engine.now
            + quantize(c.tick_s, c)
            + 2 * quantize(dist / c.robot_speed_mps, c)
            + quantize(engine.predictor.pick_seconds(zone.id, c), c)
            + quantize(c.drop_s, c),
            9,
        )
    robot = engine.state.robots[task.robot_id]
    c, zone = engine.config, engine.zones[task.zone_id]
    phase = robot.interrupted_state if robot.state == "FAILED" else robot.state
    pick = quantize(engine.predictor.pick_seconds(zone.id, c), c)
    to_shelf = quantize(max(0.0, dist - robot.distance_m) / c.robot_speed_mps, c)
    carry = quantize(dist / c.robot_speed_mps, c)
    drop = quantize(c.drop_s, c)
    remaining = robot.remaining_s
    if phase == "PICKING":
        remaining = quantize(max(c.tick_s, pick - (engine.now - robot.phase_started_s)), c)
    tail = {
        "ASSIGNED": to_shelf + pick + carry + drop,
        "MOVING_TO_PICK": pick + carry + drop,
        "PICKING": carry + drop,
        "CARRYING": drop,
        "DROPPING": 0.0,
    }[phase]
    recovery = 0.0
    if robot.failed_until_s is not None and robot.failed_until_s > engine.now + 1e-9:
        restore_tick_s = math.ceil((robot.failed_until_s - 1e-9) / c.tick_s) * c.tick_s
        recovery = max(0.0, restore_tick_s - engine.now)
    return round(engine.now + recovery + remaining + tail, 9)
