"""Global State Aggregation layer combining consistent Zone Agent observations with shared resources.

Enforces two non-negotiable architectural invariants:
1. Timestamp consistency: every ZoneObservation combined into a GlobalObservation
   must come from the exact same simulation instant (tick, time_s). Stale or
   incompatible observations raise ValueError.
2. Zero future leakage: excludes unarrived scenario orders, future incidents, and
   private realized random pick durations.
"""
from __future__ import annotations

from warehouse_core.coordination.messages import GlobalObservation, ZoneObservation
from warehouse_core.domain.models import is_item_arrived
from warehouse_core.resources.robots import ready_estimate


class GlobalStateAggregator:
    """Builds a consistent, leak-free GlobalObservation from all Zone Agents and shared resources."""

    def __init__(self) -> None:
        self.revision: int = 0
        self.latest: GlobalObservation | None = None

    def aggregate(
        self,
        engine,
        zone_observations: list[ZoneObservation] | tuple[ZoneObservation, ...] | None = None,
    ) -> GlobalObservation:
        s, c, now = engine.state, engine.config, engine.now
        self.revision += 1
        rev = self.revision

        if zone_observations is None:
            collected = [agent.observe_state(engine, revision=rev) for agent in engine.agents]
        else:
            collected = list(zone_observations)

        expected_zones = {z.id for z in c.zones}
        observed_map: dict[str, ZoneObservation] = {}
        for obs in collected:
            if obs.zone_id in observed_map:
                raise ValueError(f"Duplicate observation for zone {obs.zone_id}")
            if obs.tick != s.tick or abs(obs.time_s - now) > 1e-9:
                raise ValueError(
                    f"Stale or incompatible zone observation for {obs.zone_id}: "
                    f"obs=(tick={obs.tick}, t={obs.time_s}) != sim=(tick={s.tick}, t={now})"
                )
            observed_map[obs.zone_id] = obs

        if set(observed_map.keys()) != expected_zones:
            missing = sorted(expected_zones - set(observed_map.keys()))
            extra = sorted(set(observed_map.keys()) - expected_zones)
            raise ValueError(f"Incomplete zone observations: missing={missing}, extra={extra}")

        # Observable known orders only (never inspect engine.scenario.orders[next_order:]).
        known_orders: list[dict] = []
        missing_components: dict[str, tuple[str, ...]] = {}
        for oid in sorted(s.orders.keys()):
            o = s.orders[oid]
            missing = tuple(iid for iid in o.item_ids if not is_item_arrived(s.items[iid].location))
            missing_components[oid] = missing
            known_orders.append(
                dict(
                    order_id=o.id,
                    status=o.status,
                    arrival_s=o.arrival_s,
                    due_s=o.due_s,
                    admitted_s=o.admitted_s,
                    completed_s=o.completed_s,
                    item_ids=list(o.item_ids),
                    missing_count=len(missing),
                    in_consolidation=o.id in s.consolidation,
                )
            )

        item_locations = {iid: s.items[iid].location for iid in sorted(s.items.keys())}

        # Shared conveyor & merge availability
        headway_m = round(c.carrier_length_m + c.safe_gap_m, 9)
        on_belt = [car for car in s.carriers.values() if car.state == "ON_BELT"]
        topo = getattr(engine, "topology", None)
        carrier_positions_list: list[dict] = []
        for car in sorted(s.carriers.values(), key=lambda x: x.id):
            if car.state == "CONSUMED":
                continue
            entry = dict(
                carrier_id=car.id,
                order_id=car.order_id,
                item_id=car.item_id,
                zone_id=car.zone_id,
                task_id=car.task_id,
                state=car.state,
                position_m=round(car.position_m, 4),
            )
            if topo is not None and car.state == "ON_BELT":
                wpos, _, seg_id = topo.sample_belt_world(car.position_m)
                entry["world_position"] = list(wpos)
                entry["segment_id"] = seg_id
            elif topo is not None and car.consolidation_slot_id:
                entry["consolidation_slot_id"] = car.consolidation_slot_id
            carrier_positions_list.append(entry)
        carrier_positions = tuple(carrier_positions_list)

        merge_availability: dict[str, dict] = {}
        for z in c.zones:
            blocking = [
                car.id
                for car in on_belt
                if abs(car.position_m - z.entry_m) < headway_m - 1e-8
            ]
            res_count = sum(1 for r in engine.book.entries.values() if r.zone_id == z.id and r.entry_s >= now - 1e-8)
            merge_availability[z.id] = dict(
                entry_m=z.entry_m,
                clear_now=(s.belt_stopped_until_s is None and not blocking),
                blocking_carriers=blocking,
                upcoming_reservations=res_count,
            )

        conveyor_state = dict(
            belt_length_m=c.belt_length_m,
            belt_speed_mps=c.belt_speed_mps,
            carrier_length_m=c.carrier_length_m,
            safe_gap_m=c.safe_gap_m,
            headway_m=headway_m,
            stopped=s.belt_stopped_until_s is not None,
            restore_at_s=s.belt_stopped_until_s,
            on_belt_count=len(on_belt),
        )

        active_reservations = tuple(engine.book.dump())

        consolidation_reserved = sum(s.consolidation.values())
        consolidation_actual = sum(1 for item in s.items.values() if item.location == "CONSOLIDATION")
        consolidation_state = dict(
            capacity_slots=c.consolidation_slots,
            reserved_slots=consolidation_reserved,
            actual_occupancy=consolidation_actual,
            available_slots=max(0, c.consolidation_slots - consolidation_reserved),
            saturated=consolidation_reserved >= c.consolidation_slots,
            admitted_orders=dict(s.consolidation),
        )

        packing_stations = tuple(
            dict(
                station_id=p.id,
                physical_id=p.physical_id,
                order_id=p.order_id,
                busy=p.order_id is not None,
                failed=p.failed_until_s is not None,
                failed_until_s=p.failed_until_s,
            )
            for p in sorted(s.packing.values(), key=lambda x: x.id)
        )
        packing_queue = tuple(
            o.id for o in sorted(s.orders.values(), key=lambda x: (x.ready_for_packing_s or 0.0, x.arrival_s, x.id))
            if o.status == "WAITING_PACKING"
        )

        # Observed active interruptions ONLY (never expose future scheduled incidents)
        active_interruptions = dict(
            belt_stopped=s.belt_stopped_until_s is not None,
            belt_restore_at_s=s.belt_stopped_until_s,
            failed_robots=sorted(r.id for r in s.robots.values() if r.state == "FAILED"),
            failed_packing_stations=sorted(p.id for p in s.packing.values() if p.failed_until_s is not None),
        )

        # Valid near-term commitments
        preserved: list[dict] = []
        if s.belt_stopped_until_s is None:
            for tid, res in sorted(engine.book.entries.items(), key=lambda pair: (pair[1].entry_s, pair[0])):
                task = s.tasks.get(tid)
                if task is None or task.status not in {"PREPARING", "READY"}:
                    continue
                if task.order_id not in s.consolidation:
                    continue
                if res.entry_s > now + c.commitment_s + 1e-8 or res.entry_s < now - 1e-8:
                    continue
                if ready_estimate(engine, task) > res.entry_s + 1e-8:
                    continue
                preserved.append(
                    dict(
                        task_id=tid,
                        order_id=res.order_id,
                        zone_id=res.zone_id,
                        entry_s=res.entry_s,
                        exit_s=res.exit_s,
                    )
                )

        obs = GlobalObservation(
            observation_revision=rev,
            time_s=now,
            tick=s.tick,
            plan_version=engine.plan_version,
            zone_observations=observed_map,
            known_orders=tuple(known_orders),
            missing_components=missing_components,
            item_locations=item_locations,
            conveyor_state=conveyor_state,
            carrier_positions=carrier_positions,
            merge_availability=merge_availability,
            active_reservations=active_reservations,
            consolidation_state=consolidation_state,
            packing_stations=packing_stations,
            packing_queue=packing_queue,
            active_interruptions=active_interruptions,
            preserved_commitments=tuple(preserved),
        )
        self.latest = obs
        return obs
