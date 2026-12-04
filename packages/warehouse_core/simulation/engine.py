from __future__ import annotations
import hashlib
import math
import random
from time import perf_counter

from warehouse_core.domain.models import ACTIVE_ROBOT_TASK_STATES, State, Robot, PackingStation, Order, Item, PickTask
from warehouse_core.domain.topology import resolve_topology
from warehouse_core.coordination.coordinator import GlobalCoordinator
from warehouse_core.coordination.zone import ZoneAgent
from warehouse_core.optimization.representation import Priorities
from warehouse_core.planning.reservations import ReservationBook
from warehouse_core.prediction import create_predictor
from warehouse_core.resources.robots import advance_robots
from warehouse_core.resources.conveyor import enter_ready_carriers, advance_belt
from warehouse_core.resources.packing import start_packing, advance_packing
from warehouse_core.telemetry.recorder import Recorder
from .scenario import Scenario


class Simulation:
    def __init__(self, scenario: Scenario, policy: str = "fifo", algorithm_seed: int = 7,
                 search_budget: int = 12, time_limit_ms: float | None = None, validate: bool = True,
                 population_size: int | None = None, interruption_mode: str = "replanning",
                 predictor: str = "historical"):
        from warehouse_core.policies import INTERRUPTION_MODES, POLICIES
        if policy not in POLICIES or type(search_budget) is not int or search_budget < 1 or search_budget > 10000:
            raise ValueError("unknown policy or invalid search budget")
        if interruption_mode not in INTERRUPTION_MODES:
            raise ValueError(f"unknown interruption_mode: {interruption_mode!r}")
        if time_limit_ms is not None and (isinstance(time_limit_ms, bool) or not math.isfinite(time_limit_ms) or time_limit_ms <= 0):
            raise ValueError("time_limit_ms must be positive")
        if population_size is not None and (type(population_size) is not int or population_size < 3 or population_size > 256):
            raise ValueError("population_size must be an integer between 3 and 256")
        self.scenario, self.config = scenario, scenario.config
        self.topology = resolve_topology(self.config.warehouse_profile)
        self.effective_charging_capacity = (
            self.config.charging_capacity
            if self.config.charging_capacity is not None
            else (len(self.topology.charger_order) if self.topology is not None else 10**6)
        )
        self.policy, self.algorithm_seed = policy, algorithm_seed
        self.interruption_mode = interruption_mode
        self.predictor_name = predictor
        self.search_budget, self.time_limit_ms = search_budget, time_limit_ms
        self.population_size = population_size
        self.search_rng = random.Random(algorithm_seed)
        self.state = State()
        self.zones = {z.id: z for z in self.config.zones}
        self.agents = [ZoneAgent(z.id) for z in self.config.zones]
        self.coordinator = GlobalCoordinator(self)
        self.state.local_buffers = {z.id: [] for z in self.config.zones}
        self.state.robots = {f"{z.id}-R{i+1}": Robot(f"{z.id}-R{i+1}", z.id, i)
                             for z in self.config.zones for i in range(z.robots)}
        self.zone_robots: dict[str, tuple[Robot, ...]] = {
            z.id: tuple(
                sorted((r for r in self.state.robots.values() if r.zone_id == z.id), key=lambda r: r.id)
            )
            for z in self.config.zones
        }
        self.state.packing = {
            f"P{i+1}": PackingStation(
                f"P{i+1}",
                physical_id=(
                    self.topology.packing_stations[f"P{i+1}"].physical_id
                    if self.topology is not None and f"P{i+1}" in self.topology.packing_stations
                    else None
                ),
            )
            for i in range(self.config.packing_stations)
        }
        self.book, self.telemetry = ReservationBook(self.config), Recorder()
        self.predictor = create_predictor(predictor)
        # Pre-execution predictions stored per active entity for leak-free MAE/RMSE tracking.
        self._predicted_pick_s: dict[str, float] = {}
        self._predicted_prep_s: dict[str, float] = {}
        self._predicted_conveyor_s: dict[str, float] = {}
        self._predicted_packing_s: dict[str, float] = {}
        self.plan = Priorities((), ())
        self.schedule = None
        self.plan_version = 0
        self.next_order = self.next_incident = 0
        self.replan_reason, self.last_replan_s = "initial", -math.inf
        self.pending_triggers: list[str] = ["initial"]
        self.pending_invalidated: list[dict] = []
        self.wall_clock_step_ms: float = 0.0
        self.wall_clock_run_ms: float = 0.0
        self._now_tick: int = -1
        self._now_s: float = 0.0
        self.validate, self.evaluation_mode = validate, False
        self._arrivals()

    def clone_for_evaluation(self, stripped_scenario: Scenario | None = None) -> "Simulation":
        """Fast, leak-free structural clone for CandidateEvaluator rollouts (replaces copy.deepcopy)."""
        from copy import deepcopy
        from warehouse_core.prediction.duration import HistoricalPredictor, PhysicalPredictor

        clone = Simulation.__new__(Simulation)
        clone.scenario = self.scenario if stripped_scenario is None else stripped_scenario
        clone.config = self.config
        clone.topology = self.topology
        clone.effective_charging_capacity = self.effective_charging_capacity
        clone.policy = self.policy
        clone.algorithm_seed = self.algorithm_seed
        clone.interruption_mode = self.interruption_mode
        clone.predictor_name = self.predictor_name
        clone.search_budget = self.search_budget
        clone.time_limit_ms = self.time_limit_ms
        clone.population_size = self.population_size
        clone.search_rng = None
        clone.zones = self.zones
        clone.agents = self.agents
        clone.coordinator = GlobalCoordinator(clone, max_cycles=0)
        clone.state = self.state.clone()
        clone.zone_robots = {
            z.id: tuple(
                sorted((r for r in clone.state.robots.values() if r.zone_id == z.id), key=lambda r: r.id)
            )
            for z in self.config.zones
        }
        clone.book = self.book.clone()
        clone.telemetry = Recorder()
        pred = self.predictor
        if type(pred) is HistoricalPredictor:
            clone.predictor = HistoricalPredictor(
                name=pred.name,
                prior_weight=pred.prior_weight,
                samples=dict(pred.samples),
            )
        elif type(pred) is PhysicalPredictor:
            clone.predictor = PhysicalPredictor(name=pred.name)
        else:
            clone.predictor = deepcopy(pred)
        clone._predicted_pick_s = {}
        clone._predicted_prep_s = {}
        clone._predicted_conveyor_s = {}
        clone._predicted_packing_s = {}
        clone.plan = self.plan
        clone.schedule = None
        clone.plan_version = self.plan_version
        clone.next_order = 0
        clone.next_incident = 0
        clone.replan_reason = self.replan_reason
        clone.last_replan_s = self.last_replan_s
        clone.pending_triggers = []
        clone.pending_invalidated = []
        clone.wall_clock_step_ms = 0.0
        clone.wall_clock_run_ms = 0.0
        clone._now_tick = -1
        clone._now_s = 0.0
        clone.validate = True
        clone.evaluation_mode = True
        return clone

    @property
    def accepted_scenario_orders(self) -> tuple[dict, ...]:
        return self.scenario.accepted_scenario_orders

    def request_replan(self, reason: str) -> None:
        self.replan_reason = reason
        if reason and reason not in self.pending_triggers:
            self.pending_triggers.append(reason)

    def record_invalidation(self, reservation, reason: str) -> None:
        if self.evaluation_mode or reservation is None:
            return
        self.telemetry.last_invalidated_entry[reservation.task_id] = reservation.entry_s
        self.pending_invalidated.append(
            dict(
                task_id=reservation.task_id,
                order_id=reservation.order_id,
                zone_id=reservation.zone_id,
                old_entry_s=reservation.entry_s,
                old_exit_s=reservation.exit_s,
                reason=reason,
                time_s=self.now,
            )
        )

    @property
    def now(self) -> float:
        tick = self.state.tick
        if tick != self._now_tick:
            self._now_tick = tick
            self._now_s = round(tick * self.config.tick_s, 9)
        return self._now_s

    def emit(self, kind, **data):
        if not self.evaluation_mode:
            self.telemetry.emit(self.now, kind, **data)

    def _arrivals(self):
        orders = self.accepted_scenario_orders
        while self.next_order < len(orders) and orders[self.next_order]["arrival_s"] <= self.now + 1e-8:
            self.add_order(orders[self.next_order])
            self.next_order += 1

    def add_order(self, spec: dict):
        oid = str(spec["id"])
        components = list(spec["zones"])
        arrival = float(spec.get("arrival_s", self.now))
        due = float(spec.get("due_s", self.now + 120))
        if (
            oid in self.state.orders
            or not oid
            or oid.strip() != oid
            or ":" in oid
            or not components
            or len(components) > self.config.consolidation_slots
        ):
            raise ValueError("duplicate order or invalid component count")
        if any(z not in self.zones for z in components) or not 0 <= arrival <= self.now + 1e-8 or not math.isfinite(due) or due < arrival:
            raise ValueError("invalid zones or order times")
        ids = [f"{oid}:I{i+1}" for i in range(len(components))]
        explicit_shelves = spec.get("shelves")
        self.state.orders[oid] = Order(oid, arrival, due, ids)
        for idx, (iid, zone) in enumerate(zip(ids, components)):
            rack_id: str | None = None
            shelf_id: str | None = None
            shelf_pos: tuple[float, float] | None = None
            route_dist: float | None = None
            if self.topology is not None:
                if explicit_shelves and idx < len(explicit_shelves) and explicit_shelves[idx] in self.topology.shelves_by_id:
                    shelf = self.topology.shelves_by_id[explicit_shelves[idx]]
                    if shelf.zone_id != zone:
                        raise ValueError(f"shelf {shelf.id} belongs to {shelf.zone_id}, not {zone}")
                else:
                    shelf = self.topology.select_shelf_for_item(zone, iid, self.scenario.stream_seeds["orders"])
                rack_id = shelf.rack_id
                shelf_id = shelf.id
                shelf_pos = shelf.access_point
                route_dist = shelf.route_distance_m
            self.state.items[iid] = Item(
                iid,
                f"SKU:{rack_id or zone}",
                oid,
                zone,
                rack_id=rack_id,
                shelf_id=shelf_id,
                shelf_position=shelf_pos,
            )
            tid = f"T:{iid}"
            self.state.tasks[tid] = PickTask(
                tid,
                oid,
                iid,
                zone,
                rack_id=rack_id,
                shelf_id=shelf_id,
                route_distance_m=route_dist,
            )
        self.emit("ORDER_ARRIVED", order_id=oid, item_ids=ids)
        self.request_replan("new_order")

    def pick_duration(self, task):
        if self.evaluation_mode:
            return self.predictor.pick_seconds(task.zone_id, self.config)
        # Stable per-item Common Random Numbers independent of dispatch order, policy, and algorithm seed.
        seed = f"{self.scenario.stream_seeds['preparation']}:{task.item_id}".encode()
        rng = random.Random(int.from_bytes(hashlib.sha256(seed).digest()[:8], "big"))
        cv = self.config.preparation_cv
        sigma = math.sqrt(math.log1p(cv * cv))
        zone_scale = self.scenario.zone_pick_scales.get(task.zone_id, 1.0)
        return self.config.pick_s * zone_scale * rng.lognormvariate(-sigma * sigma / 2, sigma)

    def inject(self, kind: str, target: str | None = None, duration_s: float = 20):
        if isinstance(duration_s, bool) or not math.isfinite(duration_s) or duration_s <= 0:
            raise ValueError("duration_s must be finite and positive")
        until = round(self.now + duration_s, 9)
        if kind == "BELT_STOP":
            self.state.belt_stopped_until_s = max(until, self.state.belt_stopped_until_s or 0.0)
            for tid in list(self.book.entries):
                if self.state.tasks[tid].status not in {"IN_TRANSIT", "DELIVERED"}:
                    removed = self.book.cancel(tid)
                    if removed is not None and not self.evaluation_mode:
                        self.record_invalidation(removed, "belt_stop")
                        self.telemetry.record_reservation(
                            self.now,
                            task_id=removed.task_id,
                            order_id=removed.order_id,
                            zone_id=removed.zone_id,
                            entry_s=removed.entry_s,
                            exit_s=removed.exit_s,
                            status="INVALIDATED",
                            reason="belt_stop",
                        )
                    self.emit("RESERVATION_CANCELLED", task_id=tid, reason="belt_stop")
            trigger_reason = "belt_stop"
        elif kind == "ROBOT_FAILURE" and target in self.state.robots:
            robot = self.state.robots[target]
            if robot.state != "FAILED":
                robot.interrupted_state, robot.state = robot.state, "FAILED"
            robot.failed_until_s = max(until, robot.failed_until_s or 0.0)
            if robot.task_id:
                removed = self.book.cancel(robot.task_id)
                if removed is not None and not self.evaluation_mode:
                    self.record_invalidation(removed, "robot_failure")
                    self.telemetry.record_reservation(
                        self.now,
                        task_id=removed.task_id,
                        order_id=removed.order_id,
                        zone_id=removed.zone_id,
                        entry_s=removed.entry_s,
                        exit_s=removed.exit_s,
                        status="INVALIDATED",
                        reason="robot_failure",
                    )
                self.emit("RESERVATION_CANCELLED", task_id=robot.task_id, reason="robot_failure")
            trigger_reason = "robot_failure"
        elif kind == "PACKING_FAILURE" and target in self.state.packing:
            station = self.state.packing[target]
            station.failed_until_s = max(until, station.failed_until_s or 0.0)
            trigger_reason = "packing_failure"
        else:
            raise ValueError("unknown disruption kind or target")
        if not self.evaluation_mode:
            self.telemetry.record_interruption_start(self.state, self.now, kind=kind, resource=target or "BELT", until_s=until)
        self.emit("RESOURCE_INTERRUPTED", resource=target or "BELT", interruption=kind, until_s=until)
        self.request_replan(trigger_reason)

    def _interruptions(self):
        while self.next_incident < len(self.scenario.incidents) and self.scenario.incidents[self.next_incident]["at_s"] <= self.now + 1e-8:
            incident = self.scenario.incidents[self.next_incident]
            self.inject(incident["kind"], incident.get("target"), incident["duration_s"])
            self.next_incident += 1
        if self.state.belt_stopped_until_s is not None and self.now + 1e-9 >= self.state.belt_stopped_until_s:
            self.state.belt_stopped_until_s = None
            if not self.evaluation_mode:
                self.telemetry.record_interruption_restored(self.state, self.now, resource="BELT")
            self.emit("RESOURCE_RESTORED", resource="BELT")
            self.request_replan("belt_restarted")
        for robot in self.state.robots.values():
            if robot.failed_until_s is not None and self.now + 1e-9 >= robot.failed_until_s:
                robot.state, robot.interrupted_state = robot.interrupted_state or "IDLE", None
                robot.failed_until_s = None
                if not self.evaluation_mode:
                    self.telemetry.record_interruption_restored(self.state, self.now, resource=robot.id)
                self.emit("RESOURCE_RESTORED", resource=robot.id)
                self.request_replan("robot_restored")
        for station in self.state.packing.values():
            if station.failed_until_s is not None and self.now + 1e-9 >= station.failed_until_s:
                station.failed_until_s = None
                if not self.evaluation_mode:
                    self.telemetry.record_interruption_restored(self.state, self.now, resource=station.id)
                self.emit("RESOURCE_RESTORED", resource=station.id)
                self.request_replan("packing_restored")

    def _capture_interval_activity(self) -> dict:
        """Capture exact active resource counts for the tick interval [t, t + dt] prior to completions."""
        s = self.state
        active_by_zone = {z.id: 0 for z in self.config.zones}
        active_robots = charging_robots = failed_robots = 0
        for r in s.robots.values():
            if r.state in ACTIVE_ROBOT_TASK_STATES:
                active_robots += 1
                active_by_zone[r.zone_id] += 1
            elif r.state == "CHARGING":
                charging_robots += 1
            elif r.state == "FAILED":
                failed_robots += 1
        belt_stopped = s.belt_stopped_until_s is not None
        on_belt = sum(c.state == "ON_BELT" for c in s.carriers.values())
        moving_belt = 0 if belt_stopped else on_belt
        active_packing = sum(
            p.order_id is not None and p.failed_until_s is None for p in s.packing.values()
        )
        failed_packing = sum(p.failed_until_s is not None for p in s.packing.values())
        return dict(
            active_robots=active_robots,
            charging_robots=charging_robots,
            failed_robots=failed_robots,
            active_robots_by_zone=active_by_zone,
            belt_stopped=belt_stopped,
            on_belt_carriers=on_belt,
            moving_belt_carriers=moving_belt,
            active_packing_stations=active_packing,
            failed_packing_stations=failed_packing,
        )

    def step(self, count: int = 1):
        from warehouse_core.coordination.coordinator import coordinate
        from .invariants import assert_invariants
        if type(count) is not int or count < 0:
            raise ValueError("step count must be nonnegative integer")
        t0 = perf_counter() if not self.evaluation_mode else 0.0
        for _ in range(count):
            self._arrivals()
            self._interruptions()
            start_packing(self)
            coordinate(self)
            enter_ready_carriers(self)
            activity = self._capture_interval_activity() if not self.evaluation_mode else None
            # Resource completions are timestamped at the END of the interval.
            self.state.tick += 1
            advance_robots(self)
            advance_belt(self)
            advance_packing(self)
            if self.validate:
                assert_invariants(self)
            if not self.evaluation_mode:
                self._sample(activity)
        if not self.evaluation_mode:
            self.wall_clock_step_ms += (perf_counter() - t0) * 1000.0

    def _sample(self, activity: dict | None = None):
        from warehouse_core.resources.buffers import local_claims
        s = self.state
        claims = {z.id: local_claims(s, z.id) for z in self.config.zones}
        local_reserved = sum(claims.values())
        local_actual = sum(t.status == "READY" for t in s.tasks.values())
        cons_reserved = sum(s.consolidation.values())
        cons_actual = sum(i.location == "CONSOLIDATION" for i in s.items.values())
        self.telemetry.max_consolidation = max(self.telemetry.max_consolidation, cons_reserved)
        self.telemetry.max_consolidation_occupancy = max(self.telemetry.max_consolidation_occupancy, cons_actual)
        self.telemetry.max_local_reserved = max(self.telemetry.max_local_reserved, local_reserved)
        self.telemetry.max_local_occupancy = max(self.telemetry.max_local_occupancy, local_actual)
        for z, n in claims.items():
            self.telemetry.max_local_claims[z] = max(n, self.telemetry.max_local_claims.get(z, 0))
        sample = dict(
            time_s=self.now,
            task_queue=sum(t.status == "QUEUED" for t in s.tasks.values()),
            packing_queue=sum(o.status == "WAITING_PACKING" for o in s.orders.values()),
            local_reserved=local_reserved,
            local_occupancy=local_actual,
            consolidation_reserved=cons_reserved,
            consolidation_occupancy=cons_actual,
            local_claims=claims,
        )
        if activity is not None:
            sample.update(activity)
        self.telemetry.samples.append(sample)
        self.telemetry.update_interruption_recovery(s, self.now)

    @property
    def finished(self):
        if self.next_order < len(self.accepted_scenario_orders):
            return False
        if self.scenario.arrivals_period_s is not None and self.now < self.scenario.arrivals_period_s - 1e-8:
            return False
        return all(o.completed_s is not None for o in self.state.orders.values())

    def current_metrics(self) -> dict:
        return self.telemetry.metrics(
            self.state,
            self.now,
            predictor=self.predictor,
            config=self.config,
            scenario=self.scenario,
            next_order=self.next_order,
            wall_clock_run_ms=(self.wall_clock_run_ms if self.wall_clock_run_ms > 0 else self.wall_clock_step_ms),
        )

    def run(self, until_s: float | None = None):
        end = self.scenario.technical_limit_s if until_s is None else until_s
        t0 = perf_counter()
        while self.now < end - 1e-8 and not self.finished:
            self.step()
        self.wall_clock_run_ms += (perf_counter() - t0) * 1000.0
        return self.current_metrics()

    def snapshot(self):
        from warehouse_core.telemetry.snapshot import snapshot
        return snapshot(self)
