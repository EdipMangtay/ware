"""Common integrated preparation and conveyor ScheduleBuilder shared across all policies."""
from __future__ import annotations
from dataclasses import dataclass, asdict, field
import math

from warehouse_core.domain.models import ACTIVE_ROBOT_TASK_STATES, is_item_arrived
from warehouse_core.optimization.representation import Priorities
from warehouse_core.planning.reservations import Reservation, ReservationBook
from warehouse_core.prediction.duration import quantize
from warehouse_core.resources.robots import is_battery_suitable, ready_estimate


def _ceil_tick(seconds: float, tick_s: float) -> float:
    return round(math.ceil((seconds - 1e-9) / tick_s) * tick_s, 9)


def _floor_tick(seconds: float, tick_s: float) -> float:
    return round(math.floor((seconds + 1e-9) / tick_s) * tick_s, 9)


@dataclass
class PlanItem:
    task_id: str
    order_id: str
    item_id: str
    zone_id: str
    robot_id: str | None
    status: str  # PLANNED | COMMITTED | EXECUTING | COMPLETED | INVALIDATED | REVISED
    earliest_start_s: float
    planned_start_s: float
    planned_ready_s: float
    planned_entry_s: float | None
    planned_exit_s: float | None
    crossings: dict[str, float] = field(default_factory=dict)
    delayed_start: bool = False
    advanced_for_conveyor: bool = False
    reason: str = ""


@dataclass
class OrderPlan:
    order_id: str
    admitted: bool
    planned_admission_s: float | None
    estimated_consolidation_ready_s: float | None
    planned_packing_station_id: str | None
    planned_packing_start_s: float | None
    estimated_completion_s: float | None
    consolidation_slots: int
    status: str  # PLANNED | COMMITTED | EXECUTING | COMPLETED | DEFERRED


@dataclass
class BuiltSchedule:
    time_s: float
    plan_version: int
    policy: str
    feasible: bool
    infeasibility_reason: str | None
    preparation_order: tuple[str, ...]
    conveyor_order: tuple[str, ...]
    admission_order: tuple[str, ...]
    tasks: dict[str, PlanItem]
    orders: dict[str, OrderPlan]
    reservations: dict[str, Reservation]
    delayed_tasks: tuple[str, ...]
    advanced_tasks: tuple[str, ...]
    unscheduled_tasks: tuple[str, ...]
    estimated_mean_completion_s: float | None

    def to_summary_dict(self) -> dict:
        return dict(
            time_s=self.time_s,
            plan_version=self.plan_version,
            policy=self.policy,
            feasible=self.feasible,
            infeasibility_reason=self.infeasibility_reason,
            preparation_order=list(self.preparation_order),
            conveyor_order=list(self.conveyor_order),
            admission_order=list(self.admission_order),
            delayed_tasks=list(self.delayed_tasks),
            advanced_tasks=list(self.advanced_tasks),
            unscheduled_tasks=list(self.unscheduled_tasks),
            estimated_mean_completion_s=self.estimated_mean_completion_s,
            tasks=[asdict(self.tasks[tid]) for tid in sorted(self.tasks)],
            orders=[asdict(self.orders[oid]) for oid in sorted(self.orders)],
        )


def _interval_peak(intervals: list[tuple[float, float]], start_s: float, end_s: float) -> int:
    """Maximum simultaneous occupancy in half-open interval [start_s, end_s)."""
    if end_s <= start_s + 1e-9:
        return 0
    events: list[tuple[float, int]] = []
    for a, b in intervals:
        lo = max(a, start_s)
        hi = min(b, end_s)
        if hi > lo + 1e-9:
            events.append((lo, 1))
            events.append((hi, -1))
    if not events:
        return 0
    # Process releases (-1) before acquisitions (+1) at identical timestamps.
    events.sort(key=lambda pair: (pair[0], pair[1]))
    cur = peak = 0
    for _, delta in events:
        cur += delta
        if cur > peak:
            peak = cur
    return peak


def _weighted_interval_peak(intervals: list[tuple[float, float, int]], start_s: float, end_s: float) -> int:
    if end_s <= start_s + 1e-9:
        return 0
    events: list[tuple[float, int]] = []
    for a, b, weight in intervals:
        lo = max(a, start_s)
        hi = min(b, end_s)
        if hi > lo + 1e-9:
            events.append((lo, weight))
            events.append((hi, -weight))
    if not events:
        return 0
    events.sort(key=lambda pair: (pair[0], pair[1]))
    cur = peak = 0
    for _, delta in events:
        cur += delta
        if cur > peak:
            peak = cur
    return peak


def _interval_free(intervals: list[tuple[float, float]], start_s: float, end_s: float, capacity: int) -> bool:
    return _interval_peak(intervals, start_s, end_s) < capacity


def _earliest_interval_start(
    intervals: list[tuple[float, float]],
    earliest_s: float,
    duration_s: float,
    capacity: int,
    tick_s: float,
    horizon_end_s: float,
) -> float | None:
    """Earliest tick >= earliest_s where [t, t + duration_s) fits within capacity."""
    t = _ceil_tick(earliest_s, tick_s)
    if duration_s <= 1e-9:
        return t
    candidates = sorted({t} | {_ceil_tick(b, tick_s) for _, b in intervals if b >= t - 1e-9})
    for cand in candidates:
        if cand > horizon_end_s + 1e-9:
            return None
        if _interval_free(intervals, cand, cand + duration_s, capacity):
            return cand
    return None


def _earliest_consolidation_start(
    intervals: list[tuple[float, float, int]],
    earliest_s: float,
    slots: int,
    capacity: int,
    tick_s: float,
    horizon_end_s: float,
) -> float | None:
    t = _ceil_tick(earliest_s, tick_s)
    candidates = sorted({t} | {_ceil_tick(b, tick_s) for _, b, _ in intervals if b >= t - 1e-9})
    for cand in candidates:
        if cand > horizon_end_s + 1e-9:
            return None
        used = sum(w for a, b, w in intervals if a <= cand + 1e-9 and b > cand + 1e-9)
        if used + slots <= capacity:
            return cand
    return None


class ScheduleBuilder:
    """Shared joint preparation + conveyor + buffer + consolidation + packing schedule builder.

    All experimental policies invoke this exact builder with their Priorities(preparation, conveyor).
    Reads only observable simulation state and predictor estimates (zero future leakage).
    """

    @staticmethod
    def _prep_duration_s(engine, zone_id: str, start_distance_m: float, *, pick_distance_m: float | None = None) -> float:
        return engine.predictor.preparation_seconds(zone_id, start_distance_m, engine.config, pick_distance_m=pick_distance_m)

    @staticmethod
    def _buffer_lead_s(config) -> float:
        """Safety lead margin under preparation duration uncertainty (0 when deterministic)."""
        if config.preparation_cv <= 1e-9:
            return 0.0
        return quantize(min(config.pick_s * config.preparation_cv, config.pick_s), config)

    @classmethod
    def build(
        cls,
        engine,
        priorities: Priorities,
        plan_version: int | None = None,
        *,
        project_unadmitted: bool = True,
    ) -> BuiltSchedule:
        s, c, now = engine.state, engine.config, engine.now
        version = engine.plan_version + 1 if plan_version is None else plan_version
        horizon_end = now + c.reservation_horizon_s
        vbook = ReservationBook(c)
        belt_available_s = (
            _ceil_tick(s.belt_stopped_until_s, c.tick_s)
            if s.belt_stopped_until_s is not None and s.belt_stopped_until_s > now + 1e-9
            else now
        )
        lead_s = cls._buffer_lead_s(c)

        # ------------------------------------------------------------------
        # 1. Lock physically executing / completed carriers & valid commitments
        # ------------------------------------------------------------------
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

        # Preserve valid near-term commitments (within commitment_s) for READY / PREPARING tasks.
        committed_ids: set[str] = set()
        for tid, res in engine.book.entries.items():
            task = s.tasks.get(tid)
            if task is None or task.status not in {"PREPARING", "READY"}:
                continue
            if task.order_id not in s.consolidation:
                continue
            if res.entry_s < belt_available_s - 1e-8:
                continue
            if res.entry_s > now + c.commitment_s + 1e-8:
                continue
            est = ready_estimate(engine, task)
            if est > res.entry_s + 1e-8 or res.entry_s < now - 1e-8:
                continue
            # Re-verify physical compatibility against locked ON_BELT / exit clearance entries.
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
                vbook.entries[tid] = Reservation(
                    task_id=tid,
                    order_id=task.order_id,
                    zone_id=task.zone_id,
                    entry_s=res.entry_s,
                    exit_s=exit_s,
                    crossings=crossings,
                    committed=True,
                    status="COMMITTED",
                    reason="commitment_window",
                )
                committed_ids.add(tid)

        # ------------------------------------------------------------------
        # 2. Build observable robot, buffer, packing, and consolidation timelines
        # ------------------------------------------------------------------
        robot_busy: dict[str, list[tuple[float, float]]] = {rid: [] for rid in s.robots}
        robot_jobs: dict[str, int] = {}
        robot_pos: dict[str, float] = {}
        charge_dur_s = quantize(c.charge_s, c)

        for rid, r in s.robots.items():
            if r.state == "IDLE":
                if not is_battery_suitable(r, c):
                    robot_busy[rid].append((now, round(now + charge_dur_s, 9)))
                    robot_jobs[rid] = 0
                    robot_pos[rid] = 0.0
                else:
                    robot_jobs[rid] = r.jobs_since_charge
                    robot_pos[rid] = r.distance_m
            elif r.state == "CHARGING":
                end_s = round(now + r.remaining_s, 9)
                if end_s > now + 1e-9:
                    robot_busy[rid].append((now, end_s))
                robot_jobs[rid] = 0
                robot_pos[rid] = 0.0
            elif r.state in ACTIVE_ROBOT_TASK_STATES or (r.state == "FAILED" and r.task_id is not None):
                task = s.tasks[r.task_id]
                end_s = ready_estimate(engine, task)
                if end_s > now + 1e-9:
                    robot_busy[rid].append((now, end_s))
                jobs_after = r.jobs_since_charge + 1
                if jobs_after >= c.battery_tasks:
                    robot_busy[rid].append((end_s, round(end_s + charge_dur_s, 9)))
                    robot_jobs[rid] = 0
                else:
                    robot_jobs[rid] = jobs_after
                robot_pos[rid] = 0.0
            elif r.state == "FAILED":
                restore_s = _ceil_tick(r.failed_until_s, c.tick_s) if r.failed_until_s is not None else now
                if r.interrupted_state == "CHARGING":
                    end_s = round(restore_s + r.remaining_s, 9)
                    if end_s > now + 1e-9:
                        robot_busy[rid].append((now, end_s))
                    robot_jobs[rid] = 0
                    robot_pos[rid] = 0.0
                else:
                    if restore_s > now + 1e-9:
                        robot_busy[rid].append((now, restore_s))
                    if not is_battery_suitable(r, c):
                        robot_busy[rid].append((restore_s, round(restore_s + charge_dur_s, 9)))
                        robot_jobs[rid] = 0
                    else:
                        robot_jobs[rid] = r.jobs_since_charge
                    robot_pos[rid] = r.distance_m

        # Packing station availability timeline
        packing_free: dict[str, float] = {}
        for pid, p in sorted(s.packing.items()):
            if p.failed_until_s is not None and p.failed_until_s > now + 1e-9:
                restore_s = _ceil_tick(p.failed_until_s, c.tick_s)
                packing_free[pid] = round(restore_s + (p.remaining_s if p.order_id else 0.0), 9)
            elif p.order_id is not None:
                packing_free[pid] = round(now + p.remaining_s, 9)
            else:
                packing_free[pid] = now

        # Consolidation interval timeline: (start_s, end_s, slots)
        consolidation_intervals: list[tuple[float, float, int]] = []
        order_plans: dict[str, OrderPlan] = {}

        # Completed and actively packing orders do not hold consolidation slots.
        for oid, order in s.orders.items():
            if order.status == "COMPLETED":
                order_plans[oid] = OrderPlan(
                    order_id=oid,
                    admitted=True,
                    planned_admission_s=order.admitted_s,
                    estimated_consolidation_ready_s=order.ready_for_packing_s,
                    planned_packing_station_id=order.packing_station_id,
                    planned_packing_start_s=order.packing_started_s,
                    estimated_completion_s=order.completed_s,
                    consolidation_slots=len(order.item_ids),
                    status="COMPLETED",
                )
            elif order.status == "PACKING":
                station = s.packing[order.packing_station_id]
                est_done = packing_free[station.id]
                order_plans[oid] = OrderPlan(
                    order_id=oid,
                    admitted=True,
                    planned_admission_s=order.admitted_s,
                    estimated_consolidation_ready_s=order.ready_for_packing_s,
                    planned_packing_station_id=station.id,
                    planned_packing_start_s=order.packing_started_s,
                    estimated_completion_s=est_done,
                    consolidation_slots=len(order.item_ids),
                    status="EXECUTING",
                )

        # Assign WAITING_PACKING orders to packing stations in exact readiness order.
        waiting_pack = sorted(
            (o for o in s.orders.values() if o.status == "WAITING_PACKING"),
            key=lambda o: (o.ready_for_packing_s if o.ready_for_packing_s is not None else now, o.arrival_s, o.id),
        )
        for order in waiting_pack:
            pid = min(packing_free, key=lambda k: (packing_free[k], k))
            start_pack = max(now, packing_free[pid])
            pack_dur = quantize(c.packing_s + len(order.item_ids) * c.packing_per_item_s, c)
            end_pack = round(start_pack + pack_dur, 9)
            packing_free[pid] = end_pack
            consolidation_intervals.append((now, start_pack, len(order.item_ids)))
            order_plans[order.id] = OrderPlan(
                order_id=order.id,
                admitted=True,
                planned_admission_s=order.admitted_s,
                estimated_consolidation_ready_s=order.ready_for_packing_s,
                planned_packing_station_id=pid,
                planned_packing_start_s=start_pack,
                estimated_completion_s=end_pack,
                consolidation_slots=len(order.item_ids),
                status="COMMITTED",
            )

        # ------------------------------------------------------------------
        # 3. Record DELIVERED / IN_TRANSIT / READY / PREPARING tasks
        # ------------------------------------------------------------------
        plan_items: dict[str, PlanItem] = {}
        buffer_intervals: dict[str, list[tuple[float, float]]] = {z.id: [] for z in c.zones}
        unscheduled: list[str] = []

        # Track DELIVERED and IN_TRANSIT tasks first.
        for tid, task in s.tasks.items():
            if task.status == "DELIVERED":
                carrier = s.carriers[f"C:{task.item_id}"]
                plan_items[tid] = PlanItem(
                    task_id=tid,
                    order_id=task.order_id,
                    item_id=task.item_id,
                    zone_id=task.zone_id,
                    robot_id=task.robot_id,
                    status="COMPLETED",
                    earliest_start_s=task.started_s if task.started_s is not None else now,
                    planned_start_s=task.started_s if task.started_s is not None else now,
                    planned_ready_s=task.ready_s if task.ready_s is not None else now,
                    planned_entry_s=carrier.entered_s,
                    planned_exit_s=carrier.arrived_s,
                    crossings={},
                    reason="delivered",
                )
            elif task.status == "IN_TRANSIT":
                res = vbook.entries[tid]
                plan_items[tid] = PlanItem(
                    task_id=tid,
                    order_id=task.order_id,
                    item_id=task.item_id,
                    zone_id=task.zone_id,
                    robot_id=task.robot_id,
                    status="EXECUTING",
                    earliest_start_s=task.started_s if task.started_s is not None else now,
                    planned_start_s=task.started_s if task.started_s is not None else now,
                    planned_ready_s=task.ready_s if task.ready_s is not None else now,
                    planned_entry_s=res.entry_s,
                    planned_exit_s=res.exit_s,
                    crossings=dict(res.crossings),
                    reason="on_belt",
                )

        # Book conveyor slots for already-READY and already-PREPARING tasks in conveyor priority order.
        ordered_active_tasks = [
            tid for tid in priorities.conveyor
            if tid in s.tasks and s.tasks[tid].status in {"READY", "PREPARING"}
        ]
        for tid in s.tasks:
            if s.tasks[tid].status in {"READY", "PREPARING"} and tid not in ordered_active_tasks:
                ordered_active_tasks.append(tid)

        for tid in ordered_active_tasks:
            task = s.tasks[tid]
            est_ready = ready_estimate(engine, task)
            if tid in committed_ids:
                res = vbook.entries[tid]
                status = "COMMITTED"
                reason = "commitment_window"
            else:
                has_dest = task.order_id in s.consolidation
                res = vbook.reserve(
                    tid,
                    task.order_id,
                    task.zone_id,
                    max(belt_available_s, est_ready),
                    has_dest,
                    now,
                    status="EXECUTING" if task.status == "PREPARING" else "PLANNED",
                    reason="active_task",
                )
                status = "EXECUTING" if task.status == "PREPARING" else "PLANNED"
                reason = "active_task"
                if res is not None and res.entry_s <= now + c.commitment_s + 1e-8:
                    res.committed = True
                    if task.status == "READY":
                        res.status = "COMMITTED"
                        status = "COMMITTED"
            if res is None:
                unscheduled.append(tid)
                buffer_intervals[task.zone_id].append((now, horizon_end))
            else:
                buffer_intervals[task.zone_id].append((now, res.entry_s))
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
                planned_entry_s=res.entry_s if res else None,
                planned_exit_s=res.exit_s if res else None,
                crossings=dict(res.crossings) if res else {},
                reason=reason if res else "reservation_horizon_exceeded",
            )

        # ------------------------------------------------------------------
        # 4. Determine admission order & consolidation availability
        # ------------------------------------------------------------------
        prep_order_ids = list(dict.fromkeys(
            s.tasks[tid].order_id for tid in priorities.preparation if tid in s.tasks
        ))
        for oid in sorted(s.orders):
            if oid not in prep_order_ids and s.orders[oid].status in {"WAITING_ADMISSION", "PREPARING"}:
                prep_order_ids.append(oid)

        admitted_now: set[str] = set(s.consolidation.keys())
        planned_admission: dict[str, float] = {oid: s.orders[oid].admitted_s or now for oid in admitted_now}
        used_now = sum(s.consolidation.values())
        admission_order: list[str] = []

        # Orders that fit right now (in preparation order) can be admitted immediately at `now`.
        for oid in prep_order_ids:
            order = s.orders[oid]
            if order.status != "WAITING_ADMISSION":
                continue
            slots = len(order.item_ids)
            if used_now + slots <= c.consolidation_slots:
                used_now += slots
                admitted_now.add(oid)
                planned_admission[oid] = now
                admission_order.append(oid)

        # ------------------------------------------------------------------
        # 5. Stage A & B: Jointly plan QUEUED tasks of admitted-now orders
        # ------------------------------------------------------------------
        admitted_queued = [
            tid for tid in priorities.preparation
            if tid in s.tasks and s.tasks[tid].status == "QUEUED" and s.tasks[tid].order_id in admitted_now
        ]
        for tid in sorted(s.tasks):
            if s.tasks[tid].status == "QUEUED" and s.tasks[tid].order_id in admitted_now and tid not in admitted_queued:
                admitted_queued.append(tid)

        # Stage A: Estimate earliest robot start & readiness per queued task in preparation order.
        tentative_robot: dict[str, tuple[str, float, float, float]] = {}  # tid -> (rid, start_s, dur_s, ready_s)
        temp_robot_busy = {rid: list(iv) for rid, iv in robot_busy.items()}
        temp_robot_jobs = dict(robot_jobs)
        temp_robot_pos = dict(robot_pos)
        zone_rids_map = {
            z.id: sorted(rid for rid, r in s.robots.items() if r.zone_id == z.id)
            for z in c.zones
        }
        prep_dur_zero = {z.id: cls._prep_duration_s(engine, z.id, 0.0) for z in c.zones}

        for tid in admitted_queued:
            task = s.tasks[tid]
            zone = engine.zones[task.zone_id]
            task_dist = task.route_distance_m if task.route_distance_m is not None else zone.pick_distance_m
            zone_rids = zone_rids_map[task.zone_id]
            best_choice: tuple[float, float, int, str, float, float] | None = None
            for rid in zone_rids:
                rpos = temp_robot_pos[rid]
                if rpos == 0.0 and task.route_distance_m is None:
                    dur_s = prep_dur_zero[task.zone_id]
                else:
                    dur_s = cls._prep_duration_s(engine, task.zone_id, rpos, pick_distance_m=task_dist)
                start_s = _earliest_interval_start(temp_robot_busy[rid], now, dur_s, 1, c.tick_s, horizon_end)
                if start_s is None:
                    continue
                ready_s = round(start_s + dur_s, 9)
                rem_dist = max(0.0, task_dist - rpos)
                key = (ready_s, rem_dist, temp_robot_jobs[rid], rid, start_s, dur_s)
                if best_choice is None or key[:4] < best_choice[:4]:
                    best_choice = key
            if best_choice is None:
                unscheduled.append(tid)
                continue
            ready_s, _, _, rid, start_s, dur_s = best_choice
            tentative_robot[tid] = (rid, start_s, dur_s, ready_s)
            temp_robot_busy[rid].append((start_s, ready_s))
            temp_robot_pos[rid] = 0.0
            temp_robot_jobs[rid] += 1
            if temp_robot_jobs[rid] >= c.battery_tasks:
                temp_robot_busy[rid].append((ready_s, round(ready_s + charge_dur_s, 9)))
                temp_robot_jobs[rid] = 0

        # Stage B: Reserve future conveyor slots in priorities.conveyor order.
        conv_queued = [tid for tid in priorities.conveyor if tid in tentative_robot]
        for tid in admitted_queued:
            if tid in tentative_robot and tid not in conv_queued:
                conv_queued.append(tid)

        queued_res: dict[str, Reservation] = {}
        for tid in conv_queued:
            task = s.tasks[tid]
            _, _, _, earliest_ready_s = tentative_robot[tid]
            res = vbook.reserve(
                tid,
                task.order_id,
                task.zone_id,
                max(belt_available_s, earliest_ready_s),
                True,
                now,
                status="PLANNED",
                reason="joint_plan",
            )
            if res is None:
                unscheduled.append(tid)
            else:
                queued_res[tid] = res

        # ------------------------------------------------------------------
        # 6. Stage C: Bidirectional Re-Timing (Delayed Prep Start + Gap Advancement)
        # ------------------------------------------------------------------
        # Count total local buffer demand per zone (existing + admitted queued) to recognize tight buffers.
        zone_demand: dict[str, int] = {
            z.id: len(buffer_intervals[z.id]) + sum(1 for tid in admitted_queued if s.tasks[tid].zone_id == z.id)
            for z in c.zones
        }
        zone_active_busy = {rid: list(iv) for rid, iv in robot_busy.items()}
        zone_active_jobs = dict(robot_jobs)
        zone_active_pos = dict(robot_pos)
        zone_buf = {zid: list(iv) for zid, iv in buffer_intervals.items()}
        delayed_tasks: list[str] = []
        advanced_tasks: list[str] = []

        # Schedule each queued task's concrete (robot, planned_start_s, planned_ready_s, planned_entry_s),
        # allowing JIT delayed starts when finishing too early would needlessly occupy a limited buffer.
        planned_queued: dict[str, PlanItem] = {}
        belt_stopped = s.belt_stopped_until_s is not None and s.belt_stopped_until_s > now + 1e-9

        # Order tasks by their conveyor entry opportunity when two tasks in a tight-buffer zone
        # can start at `now` on available robots, while preserving preparation order otherwise!
        zone_to_queued: dict[str, list[str]] = {z.id: [] for z in c.zones}
        for tid in admitted_queued:
            if tid in queued_res:
                zone_to_queued[s.tasks[tid].zone_id].append(tid)

        prep_rank = {tid: idx for idx, tid in enumerate(admitted_queued)}
        conv_rank = {tid: idx for idx, tid in enumerate(conv_queued)}

        for z in c.zones:
            z_tasks = zone_to_queued[z.id]
            if not z_tasks:
                continue
            z_rids = zone_rids_map[z.id]
            tight_buffer = z.buffer_slots == 1 or zone_demand[z.id] > z.buffer_slots

            # First assign each task's robot & initial start/JIT delayed start.
            # When buffer is limited and multiple tasks share earliest_start == now,
            # sort by (planned_entry_s, conv_rank, prep_rank) so earlier conveyor opportunities
            # get the scarce buffer slot first without letting a delayed task block them!
            if tight_buffer:
                z_order = sorted(
                    z_tasks,
                    key=lambda tid: (
                        queued_res[tid].entry_s,
                        conv_rank.get(tid, 10**9),
                        prep_rank[tid],
                    ),
                )
            else:
                z_order = list(z_tasks)

            first_prep_tid = z_tasks[0]
            for pos_idx, tid in enumerate(z_order):
                task = s.tasks[tid]
                task_dist = task.route_distance_m if task.route_distance_m is not None else z.pick_distance_m
                res = queued_res[tid]
                # Choose best robot on actual zone_active_busy timeline.
                best_r: tuple[float, float, int, str, float, float] | None = None
                for rid in z_rids:
                    rpos = zone_active_pos[rid]
                    if rpos == 0.0 and task.route_distance_m is None:
                        dur_s = prep_dur_zero[z.id]
                    else:
                        dur_s = cls._prep_duration_s(engine, z.id, rpos, pick_distance_m=task_dist)
                    est_start = _earliest_interval_start(zone_active_busy[rid], now, dur_s, 1, c.tick_s, horizon_end)
                    if est_start is None:
                        continue
                    # Ensure local buffer can host [est_start, entry_s) or later.
                    est_ready = round(est_start + dur_s, 9)
                    rem_dist = max(0.0, task_dist - rpos)
                    key = (est_ready, rem_dist, zone_active_jobs[rid], rid, est_start, dur_s)
                    if best_r is None or key[:4] < best_r[:4]:
                        best_r = key
                if best_r is None:
                    unscheduled.append(tid)
                    vbook.cancel(tid)
                    continue
                earliest_ready_s, _, _, rid, earliest_start_s, dur_s = best_r

                # Ensure conveyor reservation is still >= max(belt_available_s, earliest_ready_s).
                if res.entry_s < max(belt_available_s, earliest_ready_s) - 1e-8:
                    vbook.cancel(tid)
                    new_res = vbook.reserve(
                        tid,
                        task.order_id,
                        z.id,
                        max(belt_available_s, earliest_ready_s),
                        True,
                        now,
                        status="PLANNED",
                        reason="buffer_robot_sync",
                    )
                    if new_res is None:
                        unscheduled.append(tid)
                        continue
                    res = new_res
                    queued_res[tid] = res

                # Check if finishing early would needlessly occupy a limited buffer or hold during belt stop / long wait.
                buffer_wait_s = round(res.entry_s - earliest_ready_s, 9)
                jit_start = _floor_tick(res.entry_s - dur_s - lead_s, c.tick_s)
                should_delay = (
                    jit_start > earliest_start_s + 1e-8
                    and (
                        tight_buffer
                        or belt_stopped
                        or buffer_wait_s >= c.commitment_s - 1e-8
                    )
                )
                planned_start_s = earliest_start_s
                delayed = False
                reason = "normal"

                if should_delay:
                    # Verify the delayed interval [jit_start, jit_start + dur_s) is free on robot `rid`
                    # and local buffer [jit_start, res.entry_s) fits within capacity.
                    if (
                        _interval_free(zone_active_busy[rid], jit_start, round(jit_start + dur_s, 9), 1)
                        and _interval_free(zone_buf[z.id], jit_start, res.entry_s, z.buffer_slots)
                    ):
                        planned_start_s = jit_start
                        delayed = True
                        reason = "delayed_for_conveyor_window"

                # Enforce finite local buffer capacity over [planned_start_s, res.entry_s).
                if not _interval_free(zone_buf[z.id], planned_start_s, res.entry_s, z.buffer_slots):
                    # Shift start forward to earliest tick where buffer has a free slot for [t, res.entry_s)
                    # and re-reserve conveyor if ready time now exceeds res.entry_s.
                    buf_candidates = sorted(
                        {planned_start_s}
                        | {_ceil_tick(b, c.tick_s) for _, b in zone_buf[z.id] if b >= planned_start_s - 1e-9}
                    )
                    found = False
                    for cand_start in buf_candidates:
                        if cand_start > horizon_end:
                            break
                        cand_ready = round(cand_start + dur_s, 9)
                        if not _interval_free(zone_active_busy[rid], cand_start, cand_ready, 1):
                            continue
                        if cand_ready <= res.entry_s + 1e-8:
                            if _interval_free(zone_buf[z.id], cand_start, res.entry_s, z.buffer_slots):
                                planned_start_s = cand_start
                                delayed = planned_start_s > earliest_start_s + 1e-8
                                reason = "delayed_for_buffer_capacity"
                                found = True
                                break
                        else:
                            vbook.cancel(tid)
                            shifted = vbook.reserve(
                                tid,
                                task.order_id,
                                z.id,
                                max(belt_available_s, cand_ready),
                                True,
                                now,
                                status="PLANNED",
                                reason="buffer_capacity_shift",
                            )
                            if shifted is not None and _interval_free(zone_buf[z.id], cand_start, shifted.entry_s, z.buffer_slots):
                                res = shifted
                                queued_res[tid] = res
                                planned_start_s = cand_start
                                delayed = planned_start_s > earliest_start_s + 1e-8
                                reason = "delayed_for_buffer_capacity"
                                found = True
                                break
                    if not found:
                        unscheduled.append(tid)
                        vbook.cancel(tid)
                        continue

                planned_ready_s = round(planned_start_s + dur_s, 9)
                advanced = (
                    tight_buffer
                    and prep_rank[tid] > prep_rank[first_prep_tid]
                    and planned_start_s <= now + 1e-8
                    and pos_idx < prep_rank[tid]
                )
                if advanced:
                    reason = "advanced_for_conveyor_gap"
                    advanced_tasks.append(tid)
                if delayed:
                    delayed_tasks.append(tid)

                zone_active_busy[rid].append((planned_start_s, planned_ready_s))
                zone_active_pos[rid] = 0.0
                zone_active_jobs[rid] += 1
                if zone_active_jobs[rid] >= c.battery_tasks:
                    zone_active_busy[rid].append((planned_ready_s, round(planned_ready_s + charge_dur_s, 9)))
                    zone_active_jobs[rid] = 0
                zone_buf[z.id].append((planned_start_s, res.entry_s))

                planned_queued[tid] = PlanItem(
                    task_id=tid,
                    order_id=task.order_id,
                    item_id=task.item_id,
                    zone_id=z.id,
                    robot_id=rid,
                    status="COMMITTED" if res.entry_s <= now + c.commitment_s + 1e-8 else "PLANNED",
                    earliest_start_s=earliest_start_s,
                    planned_start_s=planned_start_s,
                    planned_ready_s=planned_ready_s,
                    planned_entry_s=res.entry_s,
                    planned_exit_s=res.exit_s,
                    crossings=dict(res.crossings),
                    delayed_start=delayed,
                    advanced_for_conveyor=advanced,
                    reason=reason,
                )

            # Second-pass conveyor-opportunity gap advancement (single-robot or multi-robot):
            # If an earlier-ranked task was delayed (planned_start_s > now), check whether a later queued
            # task in the same zone can start NOW, finish & enter an earlier open conveyor gap BEFORE
            # the delayed task starts, without delaying or disturbing any existing scheduled task!
            later_candidates = [
                tid for tid in z_order
                if tid in planned_queued and planned_queued[tid].planned_start_s > now + 1e-8
            ]
            for tid in later_candidates:
                item = planned_queued[tid]
                task = s.tasks[tid]
                task_dist = task.route_distance_m if task.route_distance_m is not None else z.pick_distance_m
                for rid in z_rids:
                    rpos = robot_pos[rid]
                    if rpos == 0.0 and task.route_distance_m is None:
                        dur_s = prep_dur_zero[z.id]
                    else:
                        dur_s = cls._prep_duration_s(engine, z.id, rpos, pick_distance_m=task_dist)
                    cand_ready = round(now + dur_s, 9)
                    # Check robot `rid` is free during [now, cand_ready) when excluding `tid`'s own later slot.
                    other_robot_busy = [
                        iv for iv in zone_active_busy[rid]
                        if not (rid == item.robot_id and abs(iv[0] - item.planned_start_s) < 1e-8 and abs(iv[1] - item.planned_ready_s) < 1e-8)
                    ]
                    if not _interval_free(other_robot_busy, now, cand_ready, 1):
                        continue
                    # Find strictly earlier conflict-free conveyor slot before item.planned_entry_s.
                    max_entry = round(item.planned_entry_s - c.tick_s, 9)
                    if max_entry < max(belt_available_s, cand_ready) - 1e-8:
                        continue
                    slot = vbook.find_slot(
                        tid,
                        z.id,
                        max(belt_available_s, cand_ready),
                        now,
                        max_entry_s=max_entry,
                    )
                    if slot is None:
                        continue
                    cand_entry, cand_exit, cand_crossings = slot
                    other_buf = [
                        iv for iv in zone_buf[z.id]
                        if not (abs(iv[0] - item.planned_start_s) < 1e-8 and abs(iv[1] - item.planned_entry_s) < 1e-8)
                    ]
                    if not _interval_free(other_buf, now, cand_entry, z.buffer_slots):
                        continue
                    # Safe, non-starving advancement found! Commit into vbook & zone timelines.
                    zone_active_busy[item.robot_id] = [
                        iv for iv in zone_active_busy[item.robot_id]
                        if not (abs(iv[0] - item.planned_start_s) < 1e-8 and abs(iv[1] - item.planned_ready_s) < 1e-8)
                    ]
                    zone_active_busy[rid].append((now, cand_ready))
                    zone_buf[z.id] = other_buf + [(now, cand_entry)]
                    vbook.entries[tid] = Reservation(
                        task_id=tid,
                        order_id=task.order_id,
                        zone_id=z.id,
                        entry_s=cand_entry,
                        exit_s=cand_exit,
                        crossings=cand_crossings,
                        committed=cand_entry <= now + c.commitment_s + 1e-8,
                        status="COMMITTED" if cand_entry <= now + c.commitment_s + 1e-8 else "PLANNED",
                        reason="advanced_for_conveyor_gap",
                    )
                    item.robot_id = rid
                    item.planned_start_s = now
                    item.planned_ready_s = cand_ready
                    item.planned_entry_s = cand_entry
                    item.planned_exit_s = cand_exit
                    item.crossings = dict(cand_crossings)
                    item.delayed_start = False
                    item.advanced_for_conveyor = True
                    item.reason = "advanced_for_conveyor_gap"
                    if tid in delayed_tasks:
                        delayed_tasks.remove(tid)
                    if tid not in advanced_tasks:
                        advanced_tasks.append(tid)
                    break

        plan_items.update(planned_queued)

        # ------------------------------------------------------------------
        # 7. Estimate packing & consolidation release for admitted orders,
        #    then project future WAITING_ADMISSION orders for full timeline
        # ------------------------------------------------------------------
        admitted_preparing = [
            o for o in s.orders.values() if o.id in admitted_now and o.id not in order_plans
        ]
        # Compute consolidation ready time per admitted order.
        ready_estimates_by_order: list[tuple[float, float, str]] = []
        for order in admitted_preparing:
            exits = []
            complete = True
            for iid in order.item_ids:
                it = s.items[iid]
                if is_item_arrived(it.location):
                    car = s.carriers.get(f"C:{iid}")
                    exits.append(car.arrived_s if car and car.arrived_s is not None else now)
                else:
                    pitem = plan_items.get(f"T:{iid}")
                    if pitem is None or pitem.planned_exit_s is None:
                        complete = False
                        break
                    exits.append(pitem.planned_exit_s)
            if complete and exits:
                ready_s = max(exits)
                ready_estimates_by_order.append((ready_s, order.arrival_s, order.id))
            else:
                consolidation_intervals.append((now, horizon_end, len(order.item_ids)))
                order_plans[order.id] = OrderPlan(
                    order_id=order.id,
                    admitted=True,
                    planned_admission_s=planned_admission[order.id],
                    estimated_consolidation_ready_s=None,
                    planned_packing_station_id=None,
                    planned_packing_start_s=None,
                    estimated_completion_s=None,
                    consolidation_slots=len(order.item_ids),
                    status="DEFERRED",
                )

        for ready_s, _, oid in sorted(ready_estimates_by_order):
            order = s.orders[oid]
            pid = min(packing_free, key=lambda k: (max(ready_s, packing_free[k]), k))
            pack_start = max(ready_s, packing_free[pid])
            pack_dur = quantize(c.packing_s + len(order.item_ids) * c.packing_per_item_s, c)
            pack_end = round(pack_start + pack_dur, 9)
            packing_free[pid] = pack_end
            consolidation_intervals.append((planned_admission[oid], pack_start, len(order.item_ids)))
            order_plans[oid] = OrderPlan(
                order_id=oid,
                admitted=True,
                planned_admission_s=planned_admission[oid],
                estimated_consolidation_ready_s=ready_s,
                planned_packing_station_id=pid,
                planned_packing_start_s=pack_start,
                estimated_completion_s=pack_end,
                consolidation_slots=len(order.item_ids),
                status="EXECUTING" if order.status == "PREPARING" else "PLANNED",
            )

        # Project remaining WAITING_ADMISSION orders onto consolidation + robot + belt + packing timelines
        # (only needed for live timeline inspection and initial candidate diagnostics; omitted during internal rollout ticks).
        if project_unadmitted:
            for oid in prep_order_ids:
                if oid in order_plans:
                    continue
                order = s.orders[oid]
                slots = len(order.item_ids)
                t_adm = _earliest_consolidation_start(
                    consolidation_intervals, now, slots, c.consolidation_slots, c.tick_s, horizon_end
                )
                if t_adm is None:
                    order_plans[oid] = OrderPlan(
                        order_id=oid,
                        admitted=False,
                        planned_admission_s=None,
                        estimated_consolidation_ready_s=None,
                        planned_packing_station_id=None,
                        planned_packing_start_s=None,
                        estimated_completion_s=None,
                        consolidation_slots=slots,
                        status="DEFERRED",
                    )
                    for iid in order.item_ids:
                        unscheduled.append(f"T:{iid}")
                    continue
                item_exits: list[float] = []
                order_ok = True
                for iid in order.item_ids:
                    tid = f"T:{iid}"
                    task = s.tasks[tid]
                    z = engine.zones[task.zone_id]
                    task_dist = task.route_distance_m if task.route_distance_m is not None else z.pick_distance_m
                    z_rids = zone_rids_map[z.id]
                    best_r: tuple[float, str, float, float] | None = None
                    for rid in z_rids:
                        rpos = zone_active_pos[rid]
                        if rpos == 0.0 and task.route_distance_m is None:
                            dur_s = prep_dur_zero[z.id]
                        else:
                            dur_s = cls._prep_duration_s(engine, z.id, rpos, pick_distance_m=task_dist)
                        st = _earliest_interval_start(zone_active_busy[rid], t_adm, dur_s, 1, c.tick_s, horizon_end)
                        if st is None:
                            continue
                        rd = round(st + dur_s, 9)
                        if best_r is None or (rd, rid) < (best_r[0], best_r[1]):
                            best_r = (rd, rid, st, dur_s)
                    if best_r is None:
                        order_ok = False
                        unscheduled.append(tid)
                        continue
                    rd, rid, st, dur_s = best_r
                    slot = vbook.find_slot(tid, z.id, max(belt_available_s, rd), now)
                    if slot is None:
                        order_ok = False
                        unscheduled.append(tid)
                        continue
                    ent, ext, cr = slot
                    # Future orders do not occupy engine.book until actually admitted, only projection timeline.
                    vbook.entries[tid] = Reservation(tid, oid, z.id, ent, ext, cr, False, "PLANNED", "future_order")
                    zone_active_busy[rid].append((st, rd))
                    zone_buf[z.id].append((st, ent))
                    item_exits.append(ext)
                    plan_items[tid] = PlanItem(
                        task_id=tid,
                        order_id=oid,
                        item_id=iid,
                        zone_id=z.id,
                        robot_id=rid,
                        status="PLANNED",
                        earliest_start_s=st,
                        planned_start_s=st,
                        planned_ready_s=rd,
                        planned_entry_s=ent,
                        planned_exit_s=ext,
                        crossings=dict(cr),
                        reason="awaiting_consolidation",
                    )
                if order_ok and item_exits:
                    ready_s = max(item_exits)
                    pid = min(packing_free, key=lambda k: (max(ready_s, packing_free[k]), k))
                    pack_start = max(ready_s, packing_free[pid])
                    pack_dur = quantize(c.packing_s + slots * c.packing_per_item_s, c)
                    pack_end = round(pack_start + pack_dur, 9)
                    packing_free[pid] = pack_end
                    consolidation_intervals.append((t_adm, pack_start, slots))
                    order_plans[oid] = OrderPlan(
                        order_id=oid,
                        admitted=False,
                        planned_admission_s=t_adm,
                        estimated_consolidation_ready_s=ready_s,
                        planned_packing_station_id=pid,
                        planned_packing_start_s=pack_start,
                        estimated_completion_s=pack_end,
                        consolidation_slots=slots,
                        status="PLANNED",
                    )
                else:
                    order_plans[oid] = OrderPlan(
                        order_id=oid,
                        admitted=False,
                        planned_admission_s=t_adm,
                        estimated_consolidation_ready_s=None,
                        planned_packing_station_id=None,
                        planned_packing_start_s=None,
                        estimated_completion_s=None,
                        consolidation_slots=slots,
                        status="DEFERRED",
                    )

        # Effective preparation execution order: tasks scheduled to start earlier come first, preserving prep_rank ties.
        effective_prep = tuple(sorted(
            (tid for tid in priorities.preparation if tid in s.tasks),
            key=lambda tid: (
                plan_items[tid].planned_start_s if tid in plan_items else horizon_end + 1.0,
                0 if (tid in plan_items and plan_items[tid].advanced_for_conveyor) else 1,
                prep_rank.get(tid, 10**9),
            ),
        ))

        # Only active/admitted reservations belong in live reservations (not un-admitted WAITING_ADMISSION projections).
        active_reservations = {
            tid: res for tid, res in vbook.entries.items()
            if tid in s.tasks and (s.tasks[tid].order_id in admitted_now or s.tasks[tid].status in {"IN_TRANSIT", "DELIVERED"})
        }

        open_oids = [oid for oid, o in s.orders.items() if o.completed_s is None]
        est_flows = [
            order_plans[oid].estimated_completion_s - s.orders[oid].arrival_s
            for oid in open_oids
            if oid in order_plans and order_plans[oid].estimated_completion_s is not None
        ]
        est_mean = (sum(est_flows) / len(est_flows)) if (open_oids and len(est_flows) == len(open_oids)) else None

        # Feasibility check: all admitted orders' non-delivered tasks must be scheduled within horizon.
        admitted_unscheduled = [
            tid for tid in unscheduled if tid in s.tasks and s.tasks[tid].order_id in admitted_now
        ]
        feasible = len(admitted_unscheduled) == 0
        infeas_reason = (
            f"unscheduled admitted tasks: {', '.join(admitted_unscheduled[:5])}"
            if not feasible
            else None
        )

        return BuiltSchedule(
            time_s=now,
            plan_version=version,
            policy=engine.policy,
            feasible=feasible,
            infeasibility_reason=infeas_reason,
            preparation_order=effective_prep,
            conveyor_order=tuple(priorities.conveyor),
            admission_order=tuple(admission_order),
            tasks=plan_items,
            orders=order_plans,
            reservations=active_reservations,
            delayed_tasks=tuple(delayed_tasks),
            advanced_tasks=tuple(advanced_tasks),
            unscheduled_tasks=tuple(unscheduled),
            estimated_mean_completion_s=est_mean,
        )
