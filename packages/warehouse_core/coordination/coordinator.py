"""Global Coordinator implementing hierarchical multi-agent warehouse coordination.

One GlobalCoordinator instance owns warehouse-wide coordination per Simulation engine:
    Zone Agents (observe_state)
      -> GlobalStateAggregator (consistent timestamped GlobalObservation)
      -> GlobalCoordinator (selected decision policy B1-P1 or H3 simple_repair)
      -> ScheduleBuilder & Physical Validation
      -> Approved Plan & Consolidation Admission
      -> Zone Agents (execute) -> ZoneExecutionFeedback -> Cycle Record
"""
from __future__ import annotations

from collections import deque
from time import perf_counter

from warehouse_core.coordination.aggregator import GlobalStateAggregator
from warehouse_core.coordination.messages import (
    CoordinatorCycleRecord,
    GlobalObservation,
    ZoneExecutionFeedback,
)
from warehouse_core.optimization.representation import Priorities
from warehouse_core.planning.schedule_builder import ScheduleBuilder
from warehouse_core.planning.scheduler import (
    apply_schedule,
    simple_repair_schedule,
    validate_existing_reservations,
)
from warehouse_core.policies import fifo, get_policy_spec, order_aware
from warehouse_core.resources.buffers import admit_order
from warehouse_core.resources.robots import ready_estimate

INTERRUPTION_TRIGGERS: frozenset[str] = frozenset(
    {
        "robot_failure",
        "belt_stop",
        "packing_failure",
        "robot_restored",
        "belt_restarted",
        "packing_restored",
        "preparation_delay",
        "physical_repair",
    }
)


def _priority_diff(original: Priorities, revised: Priorities) -> dict:
    """Measure priority rank shifts on the intersection of open tasks across two plans."""
    common_prep = [tid for tid in original.preparation if tid in set(revised.preparation)]
    rev_prep_common = [tid for tid in revised.preparation if tid in set(common_prep)]
    prep_old_idx = {tid: i for i, tid in enumerate(common_prep)}
    prep_shifts = {
        tid: new_i - prep_old_idx[tid]
        for new_i, tid in enumerate(rev_prep_common)
        if new_i != prep_old_idx[tid]
    }

    common_belt = [tid for tid in original.conveyor if tid in set(revised.conveyor)]
    rev_belt_common = [tid for tid in revised.conveyor if tid in set(common_belt)]
    belt_old_idx = {tid: i for i, tid in enumerate(common_belt)}
    belt_shifts = {
        tid: new_i - belt_old_idx[tid]
        for new_i, tid in enumerate(rev_belt_common)
        if new_i != belt_old_idx[tid]
    }

    prep_changed = bool(prep_shifts)
    belt_changed = bool(belt_shifts)
    return dict(
        preparation_changed=prep_changed,
        conveyor_changed=belt_changed,
        any_changed=prep_changed or belt_changed,
        preparation_rank_shifts=prep_shifts,
        conveyor_rank_shifts=belt_shifts,
        preparation_changed_count=len(prep_shifts),
        conveyor_changed_count=len(belt_shifts),
    )


def _snapshot_preserved_commitments(engine) -> list[dict]:
    """Identify valid near-term committed reservations preserved at decision time."""
    s, c, now = engine.state, engine.config, engine.now
    if s.belt_stopped_until_s is not None:
        return []
    preserved: list[dict] = []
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
    return preserved


def _needs_schedule_refresh(engine) -> bool:
    if engine.schedule is None or engine.replan_reason is not None:
        return True
    s = engine.state
    for tid, task in s.tasks.items():
        if task.status in {"QUEUED", "PREPARING", "READY"} and task.order_id in s.consolidation:
            if tid not in engine.schedule.tasks:
                return True
            if task.status in {"PREPARING", "READY"} and s.belt_stopped_until_s is None and tid not in engine.book.entries:
                return True
    return False


class GlobalCoordinator:
    """Central mathematical coordinator owning policy orchestration, aggregation, and cycle history."""

    def __init__(self, engine, *, max_cycles: int = 60) -> None:
        self.engine = engine
        self.aggregator = GlobalStateAggregator()
        self.cycles: deque[CoordinatorCycleRecord] = deque(maxlen=max_cycles)
        self.latest_observation: GlobalObservation | None = None
        self.latest_cycle: CoordinatorCycleRecord | None = None
        self._cycle_seq: int = 0

    def observe_warehouse(self) -> GlobalObservation:
        """Gather consistent, timestamped observations from all Zone Agents and shared resources."""
        obs = self.aggregator.aggregate(self.engine)
        self.latest_observation = obs
        return obs

    def step(self) -> CoordinatorCycleRecord | None:
        engine = self.engine
        s, now = engine.state, engine.now
        prev_plan_version = engine.plan_version
        # 1. Validate live reservations & active belt positions before deciding whether to replan.
        invalidated = validate_existing_reservations(engine, rebuild=False)
        periodic_due = (not engine.evaluation_mode) and (now - engine.last_replan_s >= engine.config.replan_s)
        has_pending = bool(engine.replan_reason) or bool(getattr(engine, "pending_triggers", None))
        replan = (not engine.evaluation_mode) and (has_pending or periodic_due)
        trigger = engine.replan_reason or ("periodic" if replan else "refresh")
        used_simple_repair = False

        # 2. Aggregate consistent Zone Agent + shared-resource observations on live ticks
        #    (always when replanning, or on the first tick, or when refreshing/invalidated).
        global_obs: GlobalObservation | None = None
        if not engine.evaluation_mode:
            global_obs = self.observe_warehouse()

        decision_record: dict | None = None
        triggers_recorded: list[str] = []
        response_type_recorded = "refresh"
        active_constraints_recorded: dict = {}
        invalidated_count = len(getattr(engine, "pending_invalidated", []))
        preserved_count = len(global_obs.preserved_commitments) if global_obs is not None else 0

        if replan:
            started = perf_counter()
            spec = get_policy_spec(engine.policy)
            original_plan = Priorities(engine.plan.preparation, engine.plan.conveyor)
            triggers: list[str] = list(getattr(engine, "pending_triggers", []))
            if engine.replan_reason and engine.replan_reason not in triggers:
                triggers.append(engine.replan_reason)
            if periodic_due and "periodic" not in triggers:
                triggers.append("periodic")
            if hasattr(engine, "pending_triggers"):
                engine.pending_triggers.clear()
            triggers_recorded = list(triggers)
            reason = engine.replan_reason or (triggers[-1] if triggers else "periodic")

            preserved_commitments = (
                [dict(p) for p in global_obs.preserved_commitments]
                if global_obs is not None
                else _snapshot_preserved_commitments(engine)
            )
            preserved_count = len(preserved_commitments)
            invalidated_reservations = list(getattr(engine, "pending_invalidated", []))
            invalidated_count = len(invalidated_reservations)
            if hasattr(engine, "pending_invalidated"):
                engine.pending_invalidated.clear()

            fifo_plan = fifo(s, now)
            order_plan = order_aware(s, now)
            if engine.policy == "fifo":
                baseline, secondary_seed = fifo_plan, None
            elif engine.policy == "order_aware":
                baseline, secondary_seed = order_plan, None
            elif engine.policy == "gwo_conveyor":
                # B3 keeps FIFO preparation strictly fixed while allowing the same conveyor-side basic-rule seed.
                baseline = fifo_plan
                secondary_seed = Priorities(fifo_plan.preparation, order_plan.conveyor)
            else:
                baseline, secondary_seed = order_plan, fifo_plan

            interruption_mode = getattr(engine, "interruption_mode", "replanning")
            use_simple_repair = (
                interruption_mode == "simple_repair"
                and spec.uses_search
                and bool(triggers)
                and all(t in INTERRUPTION_TRIGGERS for t in triggers)
            )
            used_simple_repair = use_simple_repair

            zero_stats = dict(
                evaluations=0,
                rollout_evaluations=0,
                feasible_candidates=0,
                infeasible_candidates=0,
                feasible_ratio=None,
                unique_candidates=0,
                duplicate_candidates=0,
                best_score=None,
                worst_feasible_score=None,
                mean_feasible_score=None,
                median_feasible_score=None,
                std_feasible_score=None,
                resolved_candidates=0,
                unresolvable_candidates=0,
                infeasible_physical_candidates=0,
                timed_out_candidates=0,
                best_predicted_objective_s=None,
                timed_out=False,
                fallback=False,
                fallback_reason=None,
            )

            if use_simple_repair:
                # H3 simple-repair mode: keep existing priority order intact and shift only invalid reservations.
                open_ids = list(fifo_plan.preparation)
                repaired_plan = original_plan.adapt(open_ids) if original_plan.preparation else baseline
                if engine.policy == "gwo_conveyor":
                    repaired_plan = Priorities(fifo_plan.preparation, repaired_plan.conveyor)
                engine.plan = repaired_plan
                evaluations, score, candidates, fallback = 0, None, [], False
                cohort = sorted(o.id for o in s.orders.values() if o.completed_s is None)
                algorithm = "simple_repair"
                algorithm_variant = "earliest_feasible_reservation_shift"
                response_type = "simple_repair"
                population_size_used = None
                generations = 0
                timed_out = False
                fallback_reason = None
                convergence: list[dict] = []
                predicted_objective_s = None
                objective_classification = "SIMPLE_REPAIR"
                planning_horizon_s = engine.config.planning_horizon_s
                completion_rule = "fifo"
                search_stats = dict(zero_stats)
                schedule = simple_repair_schedule(engine, engine.plan)
            elif not spec.uses_search or len(baseline.preparation) < 2:
                engine.plan = baseline
                evaluations, score, candidates, fallback = 0, None, [], False
                cohort = sorted(o.id for o in s.orders.values() if o.completed_s is None)
                algorithm = "rule" if not spec.uses_search else ("local_search" if engine.policy == "local_search" else "gwo")
                algorithm_variant = "deterministic_rule" if not spec.uses_search else "trivial_cohort_bypass"
                response_type = "rule" if not spec.uses_search else "trivial_bypass"
                population_size_used = None
                generations = 0
                timed_out = False
                fallback_reason = None
                convergence = []
                predicted_objective_s = None
                objective_classification = "EMPTY_COHORT" if not cohort else "NOT_EVALUATED"
                planning_horizon_s = engine.config.planning_horizon_s
                completion_rule = "fifo"
                search_stats = dict(zero_stats)
                schedule = ScheduleBuilder.build(engine, engine.plan)
            else:
                from warehouse_core.optimization.search import search
                result = search(engine, baseline, secondary_seed=secondary_seed)
                engine.plan = result.plan
                evaluations, score, candidates, fallback = (
                    result.evaluations,
                    result.score,
                    result.candidates,
                    result.fallback,
                )
                cohort = result.cohort
                algorithm = result.algorithm
                algorithm_variant = result.algorithm_variant
                response_type = "full_replan"
                population_size_used = result.population_size
                generations = result.generations
                timed_out = result.timed_out
                fallback_reason = result.fallback_reason
                convergence = result.convergence
                predicted_objective_s = result.predicted_objective_s
                objective_classification = result.objective_classification
                planning_horizon_s = result.planning_horizon_s
                completion_rule = result.completion_rule
                search_stats = result.stats.to_dict() if result.stats is not None else {}
                schedule = ScheduleBuilder.build(engine, engine.plan)
                if not schedule.feasible and engine.plan != baseline:
                    # Physical fallback: never accept an infeasible schedule when baseline is feasible.
                    baseline_schedule = ScheduleBuilder.build(engine, baseline)
                    if baseline_schedule.feasible:
                        engine.plan = baseline
                        schedule = baseline_schedule
                        fallback = True
                        fallback_reason = fallback_reason or "live_schedule_infeasible"
                        predicted_objective_s = None
                        objective_classification = "FALLBACK"
                        if search_stats:
                            search_stats["fallback"] = True
                            search_stats["fallback_reason"] = fallback_reason

            response_type_recorded = response_type
            changed_priorities = _priority_diff(original_plan, engine.plan)
            recovery_duration_s = engine.telemetry.active_or_recent_recovery_duration(now)
            active_constraints = dict(
                belt_stopped=s.belt_stopped_until_s is not None,
                belt_restore_at_s=s.belt_stopped_until_s,
                failed_robots=sorted(r.id for r in s.robots.values() if r.state == "FAILED"),
                charging_robots=sorted(r.id for r in s.robots.values() if r.state == "CHARGING"),
                failed_packing_stations=sorted(p.id for p in s.packing.values() if p.failed_until_s is not None),
                busy_packing_stations=sorted(p.id for p in s.packing.values() if p.order_id is not None),
                saturated_local_buffers=sorted(
                    z.id for z in engine.config.zones if len(s.local_buffers[z.id]) >= z.buffer_slots
                ),
                local_buffer_claims={z.id: len(s.local_buffers[z.id]) for z in engine.config.zones},
                local_buffer_capacities={z.id: z.buffer_slots for z in engine.config.zones},
                consolidation_reserved=sum(s.consolidation.values()),
                consolidation_capacity=engine.config.consolidation_slots,
                consolidation_saturated=sum(s.consolidation.values()) >= engine.config.consolidation_slots,
                open_orders_in_cohort=len(cohort),
            )
            active_constraints_recorded = active_constraints
            explanation = (
                "Simple repair: preserved valid commitments and shifted invalid reservations to earliest feasible slots without rerunning optimization."
                if use_simple_repair
                else spec.description
            )
            decision = dict(
                id=f"D{len(engine.telemetry.decisions)+1}",
                time_s=now,
                policy=spec.id,
                policy_code=spec.code,
                policy_name=spec.name,
                interruption_mode=interruption_mode,
                response_type=response_type,
                algorithm=algorithm,
                algorithm_variant=algorithm_variant,
                population_size=population_size_used,
                configured_population_size=getattr(engine, "population_size", None),
                generations=generations,
                trigger=reason,
                triggers=triggers,
                plan_version=schedule.plan_version,
                algorithm_seed=engine.algorithm_seed,
                active_constraints=active_constraints,
                reservation_revisions_cumulative=engine.telemetry.reservation_revisions,
                original_plan=dict(
                    preparation=list(original_plan.preparation),
                    conveyor=list(original_plan.conveyor),
                ),
                revised_plan=dict(
                    preparation=list(engine.plan.preparation),
                    conveyor=list(engine.plan.conveyor),
                ),
                changed_priorities=changed_priorities,
                invalidated_reservations=invalidated_reservations,
                preserved_commitments=preserved_commitments,
                recovery_duration_s=recovery_duration_s,
                preparation=list(engine.plan.preparation),
                scheduled_preparation=list(schedule.preparation_order),
                conveyor=list(engine.plan.conveyor),
                cohort=cohort,
                evaluations=evaluations,
                score=score,
                predicted_objective_s=predicted_objective_s,
                objective_classification=objective_classification,
                planning_horizon_s=planning_horizon_s,
                completion_rule=completion_rule,
                estimated_mean_completion_s=schedule.estimated_mean_completion_s,
                schedule_feasible=schedule.feasible,
                delayed_tasks=list(schedule.delayed_tasks),
                advanced_tasks=list(schedule.advanced_tasks),
                candidates=candidates,
                convergence=convergence,
                search_stats=search_stats,
                compute_ms=(perf_counter() - started) * 1000,
                timed_out=timed_out,
                fallback=fallback,
                fallback_reason=fallback_reason,
                budget=engine.search_budget,
                time_limit_ms=engine.time_limit_ms,
                explanation=explanation,
                robot_rule="earliest expected completion, battery suitability, robot ID",
                commitment_s=engine.config.commitment_s,
            )
            decision_record = decision
            engine.telemetry.decisions.append(decision)
            engine.emit(
                "PLAN_SELECTED",
                decision_id=decision["id"],
                plan_version=schedule.plan_version,
                trigger=reason,
                response_type=response_type,
                interruption_mode=interruption_mode,
                evaluations=evaluations,
                delayed_tasks=len(schedule.delayed_tasks),
                advanced_tasks=len(schedule.advanced_tasks),
                invalidated_reservations=len(invalidated_reservations),
                preserved_commitments=len(preserved_commitments),
            )
            engine.last_replan_s, engine.replan_reason = now, None
            built_now = schedule
        elif invalidated or _needs_schedule_refresh(engine):
            built_now = ScheduleBuilder.build(engine, engine.plan, project_unadmitted=not engine.evaluation_mode)
            engine.replan_reason = None
            if hasattr(engine, "pending_triggers"):
                engine.pending_triggers.clear()
        else:
            built_now = None

        # 3. Order admission follows preparation priority order; all components reserved atomically.
        admitted_orders: list[str] = []
        candidate_order_ids = list(
            dict.fromkeys(s.tasks[tid].order_id for tid in engine.plan.preparation if tid in s.tasks)
        )
        for oid in candidate_order_ids:
            order = s.orders[oid]
            if order.status == "WAITING_ADMISSION" and admit_order(s, engine.config, oid, now):
                admitted_orders.append(oid)
                engine.emit("ORDER_ADMITTED", order_id=oid, slots=len(order.item_ids))
                if not engine.evaluation_mode:
                    for other in s.orders.values():
                        if other.status == "WAITING_ADMISSION" and other.arrival_s < order.arrival_s - 1e-9:
                            engine.telemetry.record_deferral(other.id)

        admitted_any = bool(admitted_orders)
        if built_now is None and admitted_any:
            built_now = (
                simple_repair_schedule(engine, engine.plan)
                if used_simple_repair
                else ScheduleBuilder.build(engine, engine.plan, project_unadmitted=not engine.evaluation_mode)
            )
        elif built_now is not None and admitted_any:
            built_now = (
                simple_repair_schedule(engine, engine.plan, plan_version=built_now.plan_version)
                if used_simple_repair
                else ScheduleBuilder.build(
                    engine,
                    engine.plan,
                    plan_version=built_now.plan_version,
                    project_unadmitted=not engine.evaluation_mode,
                )
            )

        if built_now is not None:
            apply_schedule(engine, built_now, trigger=trigger)

        # 4. Dispatch approved preparation schedule to Zone Agents and collect local execution feedback.
        zone_feedback: dict[str, ZoneExecutionFeedback] = {}
        for agent in engine.agents:
            fb = agent.execute(engine, engine.plan.preparation, engine.schedule)
            if not engine.evaluation_mode:
                zone_feedback[agent.zone_id] = fb

        if engine.evaluation_mode:
            return None

        # 5. Record cycle telemetry for live Multi-Agent Orchestration inspection
        #    (only record when replanned, admitted orders, schedule built, or any zone dispatched/charged).
        any_action = (
            replan
            or admitted_any
            or built_now is not None
            or any(fb.accepted_tasks or fb.charging_started for fb in zone_feedback.values())
        )
        spec_now = get_policy_spec(engine.policy)
        if any_action or self.latest_cycle is None:
            self._cycle_seq += 1
            record = CoordinatorCycleRecord(
                cycle_id=self._cycle_seq,
                time_s=now,
                tick=s.tick,
                observation_revision=global_obs.observation_revision if global_obs is not None else 0,
                plan_version=engine.plan_version,
                previous_plan_version=prev_plan_version,
                policy=spec_now.id,
                policy_code=spec_now.code,
                interruption_mode=getattr(engine, "interruption_mode", "replanning"),
                trigger=decision_record["trigger"] if decision_record else trigger,
                triggers=tuple(triggers_recorded or ([trigger] if trigger else [])),
                replanned=replan,
                response_type=response_type_recorded,
                decision_id=decision_record["id"] if decision_record else None,
                input_zone_ids=tuple(a.zone_id for a in engine.agents),
                approved_preparation_order=tuple(engine.plan.preparation),
                approved_conveyor_order=tuple(engine.plan.conveyor),
                admitted_orders=tuple(admitted_orders),
                candidate_evaluations=decision_record["evaluations"] if decision_record else 0,
                predicted_objective_s=decision_record["predicted_objective_s"] if decision_record else None,
                compute_ms=decision_record["compute_ms"] if decision_record else 0.0,
                reservation_revisions_cumulative=engine.telemetry.reservation_revisions,
                preserved_commitments_count=preserved_count,
                invalidated_reservations_count=invalidated_count,
                active_constraints=active_constraints_recorded or (
                    dict(
                        belt_stopped=s.belt_stopped_until_s is not None,
                        failed_robots=sorted(r.id for r in s.robots.values() if r.state == "FAILED"),
                        consolidation_reserved=sum(s.consolidation.values()),
                        consolidation_capacity=engine.config.consolidation_slots,
                    )
                ),
                zone_feedback=zone_feedback,
            )
            self.cycles.append(record)
            self.latest_cycle = record
            return record
        return self.latest_cycle


def coordinate(engine):
    """Module-level entrypoint forwarding cleanly to the engine's dedicated GlobalCoordinator."""
    coordinator = getattr(engine, "coordinator", None)
    if coordinator is None:
        coordinator = GlobalCoordinator(engine)
        engine.coordinator = coordinator
    return coordinator.step()
