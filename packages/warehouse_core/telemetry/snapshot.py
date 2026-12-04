from dataclasses import asdict
from warehouse_core.domain.models import is_item_arrived
from warehouse_core.policies import get_policy_spec
from warehouse_core.resources.robots import is_battery_suitable, ready_estimate, task_pick_distance


def snapshot(engine):
    s, c, now = engine.state, engine.config, engine.now
    topo = getattr(engine, "topology", None)
    policy_spec = get_policy_spec(engine.policy)
    sched_orders = engine.schedule.orders if engine.schedule is not None else {}
    orders = []
    for o in s.orders.values():
        value = asdict(o)
        value["missing_item_ids"] = [i for i in o.item_ids if not is_item_arrived(s.items[i].location)]
        value["wait_reason"] = (
            "consolidation_capacity"
            if o.status == "WAITING_ADMISSION"
            else "packing_capacity_or_outage"
            if o.status == "WAITING_PACKING"
            else "packing_in_progress"
            if o.status == "PACKING"
            else "awaiting_components"
            if o.status == "PREPARING"
            else None
        )
        value["deferral_count"] = engine.telemetry.order_deferrals.get(o.id, 0)
        plan_order = sched_orders.get(o.id)
        value["estimated_completion_s"] = (
            o.completed_s
            if o.completed_s is not None
            else (plan_order.estimated_completion_s if plan_order is not None else None)
        )
        # Authoritative per-order wait breakdown (simulation seconds).
        adm_wait = round((o.admitted_s if o.admitted_s is not None else now) - o.arrival_s, 9)
        arrived_times = [
            s.carriers[f"C:{iid}"].arrived_s
            for iid in o.item_ids
            if f"C:{iid}" in s.carriers and s.carriers[f"C:{iid}"].arrived_s is not None
        ]
        cons_wait = (
            round(max(0.0, (o.ready_for_packing_s if o.ready_for_packing_s is not None else now) - min(arrived_times)), 9)
            if arrived_times
            else 0.0
        )
        pack_wait = (
            round(max(0.0, (o.packing_started_s if o.packing_started_s is not None else now) - o.ready_for_packing_s), 9)
            if o.ready_for_packing_s is not None
            else 0.0
        )
        lb_waits = []
        assigned_robots = []
        for iid in o.item_ids:
            t = s.tasks.get(f"T:{iid}")
            if t is not None:
                if t.robot_id:
                    assigned_robots.append(t.robot_id)
                if t.ready_s is not None:
                    car = s.carriers.get(f"C:{iid}")
                    end_lb = car.entered_s if (car is not None and car.entered_s is not None) else now
                    lb_waits.append(round(max(0.0, end_lb - t.ready_s), 9))
        value["assigned_robot_ids"] = sorted(set(assigned_robots))
        value["waiting_durations_s"] = dict(
            total_s=round((o.completed_s if o.completed_s is not None else now) - o.arrival_s, 9),
            admission_s=adm_wait,
            local_buffer_max_s=max(lb_waits) if lb_waits else 0.0,
            consolidation_s=cons_wait,
            packing_queue_s=pack_wait,
        )
        orders.append(value)

    robots = []
    for r in s.robots.values():
        value = asdict(r)
        value.pop("remaining_s")  # Realized future pick duration is intentionally private.
        active_task = s.tasks.get(r.task_id) if r.task_id else None
        if topo is not None:
            eff_state = r.interrupted_state if r.state == "FAILED" else r.state
            wpos, heading = topo.sample_robot_world(
                r.zone_id,
                r.lane,
                eff_state or r.state,
                r.distance_m,
                shelf_id=active_task.shelf_id if active_task else None,
                charger_id=r.charger_id,
            )
            value["position"] = [wpos[0], wpos[1], wpos[2]]
            value["heading"] = heading
            value["route_distance_m"] = task_pick_distance(engine, active_task, r.zone_id)
        else:
            value["position"] = [engine.zones[r.zone_id].entry_m + r.lane * 1.5, 0, -3 - r.distance_m]
            value["heading"] = None
            value["route_distance_m"] = engine.zones[r.zone_id].pick_distance_m
        value["waiting_for_charger"] = r.state == "IDLE" and not is_battery_suitable(r, c)
        value["estimated_ready_s"] = ready_estimate(engine, active_task) if active_task else None
        robots.append(value)

    carriers = []
    for car in s.carriers.values():
        value = asdict(car)
        if topo is not None:
            if car.state == "LOCAL_BUFFER":
                slot_idx = car.buffer_slot_idx if car.buffer_slot_idx is not None else 0
                wpos = topo.sample_local_buffer_world(car.zone_id, slot_idx)
                value["world_position"] = [wpos[0], wpos[1], wpos[2]]
                value["world_yaw"] = 0.0
                value["segment_id"] = topo.zones[car.zone_id].induction_id
            elif car.state == "ON_BELT":
                wpos, yaw, seg_id = topo.sample_belt_world(car.position_m)
                value["world_position"] = [wpos[0], wpos[1], wpos[2]]
                value["world_yaw"] = yaw
                value["segment_id"] = seg_id
            elif car.state == "CONSOLIDATION":
                slot_id = car.consolidation_slot_id or s.consolidation_slot_map.get(car.item_id)
                wpos = topo.consolidation_slots[slot_id] if (slot_id and slot_id in topo.consolidation_slots) else (44.0, 1.12, 104.0)
                value["world_position"] = [wpos[0], wpos[1], wpos[2]]
                value["world_yaw"] = 0.0
                value["segment_id"] = slot_id.split(":", 1)[0] if slot_id else "SORT-01"
            elif car.state == "PACKING":
                st = next((p for p in s.packing.values() if p.order_id == car.order_id), None)
                st_topo = topo.packing_stations.get(st.id) if st else None
                siblings = [x.id for x in s.carriers.values() if x.order_id == car.order_id and x.state == "PACKING"]
                s_idx = siblings.index(car.id) if car.id in siblings else 0
                if st_topo:
                    col = s_idx % 4
                    row = s_idx // 4
                    value["world_position"] = [
                        round(st_topo.center[0] - 1.5 + col * 1.0, 4),
                        1.32,
                        round(st_topo.center[2] - 0.5 + row * 1.0, 4),
                    ]
                    value["segment_id"] = st_topo.physical_id
                else:
                    value["world_position"] = [104.0, 1.32, 104.0]
                    value["segment_id"] = "PACK-01"
                value["world_yaw"] = 0.0
            else:  # CONSUMED
                pkg = s.packages.get(f"PKG:{car.order_id}")
                if pkg and pkg.world_position:
                    value["world_position"] = list(pkg.world_position)
                    value["segment_id"] = pkg.dock_id
                else:
                    value["world_position"] = None
                    value["segment_id"] = None
                value["world_yaw"] = 0.0
        carriers.append(value)

    packing_list = []
    for p in s.packing.values():
        value = asdict(p)
        if topo is not None and p.id in topo.packing_stations:
            st_topo = topo.packing_stations[p.id]
            value["physical_id"] = st_topo.physical_id
            value["world_position"] = list(st_topo.center)
            value["access_point"] = list(st_topo.access_point)
        packing_list.append(value)

    packages_list = []
    for pkg in s.packages.values():
        value = asdict(pkg)
        if value.get("world_position") is not None:
            value["world_position"] = list(value["world_position"])
        packages_list.append(value)

    items_list = []
    for it in s.items.values():
        value = asdict(it)
        if value.get("shelf_position") is not None:
            value["shelf_position"] = list(value["shelf_position"])
        items_list.append(value)

    zones_list = []
    for a in engine.agents:
        zd = a.observe(engine)
        if topo is not None and a.zone_id in topo.zones:
            tz = topo.zones[a.zone_id]
            zd["layout_zone_id"] = tz.layout_zone_id
            zd["display_name"] = tz.display_name
            zd["bounds"] = list(tz.bounds)
            zd["rack_count"] = tz.rack_count
            zd["induction_id"] = tz.induction_id
            zd["mean_route_distance_m"] = tz.mean_route_distance_m
        zones_list.append(zd)

    out = dict(
        schema_version="2.0",
        tick=s.tick,
        time_s=now,
        tick_s=c.tick_s,
        policy=engine.policy,
        policy_code=policy_spec.code,
        interruption_mode=getattr(engine, "interruption_mode", "replanning"),
        predictor=getattr(engine, "predictor_name", getattr(engine.predictor, "name", "historical")),
        search_budget=engine.search_budget,
        population_size=getattr(engine, "population_size", None),
        time_limit_ms=engine.time_limit_ms,
        scenario=engine.scenario.name,
        scenario_seed=engine.scenario.scenario_seed,
        algorithm_seed=engine.algorithm_seed,
        config=c.to_dict(),
        orders=orders,
        items=items_list,
        tasks=[asdict(v) for v in s.tasks.values()],
        robots=robots,
        carriers=carriers,
        packages=packages_list,
        packing=packing_list,
        zones=zones_list,
        belt=dict(stopped=s.belt_stopped_until_s is not None, restore_at_s=s.belt_stopped_until_s),
        consolidation=dict(
            reserved_slots=sum(s.consolidation.values()),
            capacity_slots=c.consolidation_slots,
            orders=dict(s.consolidation),
            slot_map=dict(s.consolidation_slot_map) if topo is not None else {},
        ),
        reservations=engine.book.dump(),
        schedule=engine.schedule.to_summary_dict() if engine.schedule is not None else None,
        plan_timeline=engine.telemetry.plan_timeline[-10:],
        reservation_timeline=engine.telemetry.reservation_timeline[-100:],
        events=engine.telemetry.events[-100:],
        decisions=engine.telemetry.decisions[-10:],
        metrics=engine.current_metrics(),
        finished=engine.finished,
    )
    if topo is not None:
        out["topology"] = topo.to_summary_dict(
            charging_capacity=getattr(engine, "effective_charging_capacity", len(topo.charger_order)),
            occupied_bays=s.charging_bays,
        )
    else:
        out["topology"] = None
    return out
