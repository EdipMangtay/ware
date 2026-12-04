"""Isolated Equation 1 candidate evaluation with separated planning horizon and completion rule.

Proposal Section 4.3, Equation 1:
    J(X, t) = (1 / |O_t|) * sum_{o in O_t} (C_hat_o(X) - r_o)

where O_t is the frozen set of known incomplete orders at decision instant t, r_o is order o's
arrival time, and C_hat_o(X) is order o's predicted packing completion time under candidate plan X.

Two-phase rollout separation:
1. Planning horizon [t, t + planning_horizon_s]: advance the isolated observable-state copy
   using candidate plan X through the shared physical ScheduleBuilder.
2. Common completion rule [t + planning_horizon_s, t + planning_horizon_s + completion_horizon_s]:
   advance any jobs remaining unfinished outside the planning horizon under a common deterministic
   FIFO completion rule so every resolvable order in O_t receives a physical completion estimate
   (never averaging over only early-completing orders).

Explicit candidate classifications:
- EMPTY_COHORT: |O_t| == 0 (no known incomplete orders at decision instant t).
- RESOLVED_IN_HORIZON: all orders in O_t finished physically within planning_horizon_s;
  predicted_objective_s == score == exact Equation 1.
- RESOLVED_BY_COMPLETION_RULE: all orders in O_t finished physically across Phase 1 + Phase 2;
  predicted_objective_s == score == exact Equation 1.
- UNRESOLVABLE: rollout obeyed all physical invariants, but >= 1 order remained unfinished past
  the completion cap (e.g. outage exceeding completion_horizon_s); predicted_objective_s is None
  (never conflated with penalized score), has_incomplete_penalty is True, and score carries a
  documented penalized ranking term strictly worse than resolved candidates.
- INFEASIBLE: candidate plan is structurally invalid or violates a physical constraint/invariant;
  strictly rejected with feasible=False and score=inf (never a finite safety penalty).
- TIMEOUT: wall-clock deadline expired before evaluation finished; strictly rejected with
  feasible=False, timed_out=True, and score=inf.
"""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass, field, replace
from time import perf_counter

from warehouse_core.optimization.representation import Priorities
from warehouse_core.planning.schedule_builder import ScheduleBuilder
from warehouse_core.prediction.duration import quantize
from warehouse_core.simulation.invariants import assert_invariants
from warehouse_core.telemetry.recorder import Recorder

VALID_EVALUATION_CLASSIFICATIONS: tuple[str, ...] = (
    "EMPTY_COHORT",
    "RESOLVED_IN_HORIZON",
    "RESOLVED_BY_COMPLETION_RULE",
    "UNRESOLVABLE",
    "INFEASIBLE",
    "TIMEOUT",
)


@dataclass(frozen=True)
class Evaluation:
    score: float
    open_orders: int
    feasible: bool
    order_ids: tuple[str, ...]
    predicted_completion_s: dict[str, float | None]
    schedule_feasible: bool = True
    rollout_feasible: bool = True
    infeasibility_reason: str | None = None
    delayed_tasks: int = 0
    advanced_tasks: int = 0
    unscheduled_tasks: int = 0
    estimated_mean_completion_s: float | None = None
    timed_out: bool = False
    classification: str = "RESOLVED_IN_HORIZON"
    resolved: bool = True
    predicted_objective_s: float | None = None
    has_incomplete_penalty: bool = False
    planning_horizon_s: float = 0.0
    completion_horizon_s: float = 0.0
    completion_rule: str = "fifo"
    completed_in_horizon: int = 0
    completed_by_completion_rule: int = 0
    completion_source: dict[str, str] = field(default_factory=dict)


class CandidateEvaluator:
    """Frozen decision cohort; no future arrivals, hidden incidents, or unrealized service times."""

    completion_rule_name: str = "fifo"

    def __init__(self, engine, planning_horizon_s: float | None = None):
        self.decision_time_s = engine.now
        self.order_ids = tuple(sorted(o.id for o in engine.state.orders.values() if o.completed_s is None))
        self.open_task_ids = tuple(
            sorted(t.id for t in engine.state.tasks.values() if t.status != "DELIVERED")
        )
        self._open_task_set = frozenset(self.open_task_ids)

        # Build an isolated observable-state copy; strip future arrivals, future incidents, RNG seeds, and hidden zone scales.
        stripped = replace(
            engine.scenario,
            orders=(),
            incidents=(),
            stream_seeds={},
            zone_pick_scales={},
            arrivals_period_s=None,
            drain_limit_s=None,
        )
        self.base = engine.clone_for_evaluation(stripped)
        self._queued_task_set = frozenset(
            tid for tid, t in self.base.state.tasks.items() if t.status == "QUEUED"
        )
        self._unentered_task_set = frozenset(
            tid for tid, t in self.base.state.tasks.items() if t.status in {"QUEUED", "PREPARING", "READY"}
        )
        self._rollout_cache: dict[tuple[tuple[str, ...], tuple[str, ...]], Evaluation] = {}

        # Replace hidden realized PICKING remaining time with the frozen observable predictor estimate.
        for robot in self.base.state.robots.values():
            phase = robot.interrupted_state if robot.state == "FAILED" else robot.state
            if phase == "PICKING":
                predicted = self.base.predictor.pick_seconds(robot.zone_id, self.base.config)
                elapsed = max(0.0, self.base.now - robot.phase_started_s)
                robot.remaining_s = quantize(
                    max(self.base.config.tick_s, predicted - elapsed),
                    self.base.config,
                )

        c = engine.config
        ph = c.planning_horizon_s if planning_horizon_s is None else float(planning_horizon_s)
        if ph <= 0:
            raise ValueError("planning_horizon_s must be positive")
        self.planning_horizon_s = ph

        # Bounded deterministic completion-rule cap for jobs finishing outside the planning horizon.
        items = sum(len(engine.state.orders[oid].item_ids) for oid in self.order_ids)
        worst = (
            max(2 * z.pick_distance_m / c.robot_speed_mps for z in c.zones)
            + c.pick_s
            + c.drop_s
            + c.packing_s
            + c.packing_per_item_s
            + c.belt_length_m / c.belt_speed_mps
            + c.charge_s
        )
        self.completion_horizon_s = max(120.0, min(7200.0, items * worst + 120.0))
        self.total_horizon_s = round(self.planning_horizon_s + self.completion_horizon_s, 9)
        # Backward-compatible attribute representing total evaluation span.
        self.horizon_s = self.total_horizon_s

    def _validate_candidate_plan(self, plan) -> str | None:
        if not isinstance(plan, Priorities):
            return f"invalid_candidate_plan: expected Priorities, got {type(plan).__name__}"
        n = len(self.open_task_ids)
        for dim_name, seq in (("preparation", plan.preparation), ("conveyor", plan.conveyor)):
            if len(seq) != n:
                return f"invalid_candidate_plan: {dim_name} length {len(seq)} != open tasks {n}"
            seen = set(seq)
            if len(seen) != n:
                return f"invalid_candidate_plan: duplicate task IDs in {dim_name}"
            if seen != self._open_task_set:
                extra = sorted(seen - self._open_task_set)[:3]
                missing = sorted(self._open_task_set - seen)[:3]
                return f"invalid_candidate_plan: {dim_name} task mismatch (extra={extra}, missing={missing})"
        return None

    def _make_rejected(
        self,
        *,
        classification: str,
        reason: str,
        timed_out: bool = False,
        schedule_feasible: bool = False,
        delayed_tasks: int = 0,
        advanced_tasks: int = 0,
        unscheduled_tasks: int = 0,
        estimated_mean_completion_s: float | None = None,
    ) -> Evaluation:
        return Evaluation(
            score=float("inf"),
            open_orders=len(self.order_ids),
            feasible=False,
            order_ids=self.order_ids,
            predicted_completion_s={},
            schedule_feasible=schedule_feasible,
            rollout_feasible=False,
            infeasibility_reason=reason,
            delayed_tasks=delayed_tasks,
            advanced_tasks=advanced_tasks,
            unscheduled_tasks=unscheduled_tasks,
            estimated_mean_completion_s=estimated_mean_completion_s,
            timed_out=timed_out,
            classification=classification,
            resolved=False,
            predicted_objective_s=None,
            has_incomplete_penalty=False,
            planning_horizon_s=self.planning_horizon_s,
            completion_horizon_s=self.completion_horizon_s,
            completion_rule=self.completion_rule_name,
            completed_in_horizon=0,
            completed_by_completion_rule=0,
            completion_source={},
        )

    def evaluate(self, plan, deadline_perf: float | None = None) -> Evaluation:
        if deadline_perf is not None and perf_counter() >= deadline_perf:
            return self._make_rejected(
                classification="TIMEOUT",
                reason="time_limit_exceeded",
                timed_out=True,
                schedule_feasible=False,
            )

        plan_error = self._validate_candidate_plan(plan)
        if plan_error is not None:
            return self._make_rejected(
                classification="INFEASIBLE",
                reason=plan_error,
                schedule_feasible=False,
            )

        if not self.order_ids:
            return Evaluation(
                score=0.0,
                open_orders=0,
                feasible=True,
                order_ids=(),
                predicted_completion_s={},
                schedule_feasible=True,
                rollout_feasible=True,
                infeasibility_reason=None,
                classification="EMPTY_COHORT",
                resolved=True,
                predicted_objective_s=None,
                has_incomplete_penalty=False,
                planning_horizon_s=self.planning_horizon_s,
                completion_horizon_s=self.completion_horizon_s,
                completion_rule=self.completion_rule_name,
                completed_in_horizon=0,
                completed_by_completion_rule=0,
                completion_source={},
            )

        eff_key = (
            tuple(tid for tid in plan.preparation if tid in self._queued_task_set),
            tuple(tid for tid in plan.conveyor if tid in self._unentered_task_set),
        )
        cached_eval = self._rollout_cache.get(eff_key)
        if cached_eval is not None:
            return cached_eval

        sim = self.base.clone_for_evaluation()
        sim.plan = plan
        # Preserve already-started physical operations & near-term commitments; cancel only tentative future entries.
        for tid, r in list(sim.book.entries.items()):
            if (
                sim.state.tasks[tid].status not in {"IN_TRANSIT", "DELIVERED"}
                and r.entry_s > sim.now + sim.config.commitment_s + 1e-8
            ):
                sim.book.cancel(tid)

        try:
            initial_schedule = ScheduleBuilder.build(sim, plan)
        except (AssertionError, ValueError) as exc:
            return self._make_rejected(
                classification="INFEASIBLE",
                reason=str(exc) or type(exc).__name__,
                schedule_feasible=False,
            )

        sim.schedule = None
        sim.replan_reason = "candidate_start"
        planning_end_s = round(sim.now + self.planning_horizon_s, 9)
        completion_end_s = round(planning_end_s + self.completion_horizon_s, 9)
        ticks_run = 0

        def _timeout_eval() -> Evaluation:
            return self._make_rejected(
                classification="TIMEOUT",
                reason="time_limit_exceeded",
                timed_out=True,
                schedule_feasible=initial_schedule.feasible,
                delayed_tasks=len(initial_schedule.delayed_tasks),
                advanced_tasks=len(initial_schedule.advanced_tasks),
                unscheduled_tasks=len(initial_schedule.unscheduled_tasks),
                estimated_mean_completion_s=initial_schedule.estimated_mean_completion_s,
            )

        try:
            # Phase 1: Planning horizon rollout under candidate plan X via shared ScheduleBuilder.
            while sim.now < planning_end_s - 1e-8 and not sim.finished:
                if deadline_perf is not None and ticks_run > 0 and ticks_run % 8 == 0 and perf_counter() >= deadline_perf:
                    return _timeout_eval()
                sim.step()
                ticks_run += 1

            done_in_horizon = {
                oid for oid in self.order_ids if sim.state.orders[oid].completed_s is not None
            }

            # Phase 2: Common deterministic FIFO completion rule for unfinished jobs outside planning horizon.
            # Because no new orders arrive in candidate evaluation, FIFO task order is invariant across Phase 2.
            if not sim.finished:
                from warehouse_core.policies.reference import fifo
                sim.plan = fifo(sim.state, sim.now)
                sim.schedule = None
                sim.replan_reason = "completion_rule"
                while sim.now < completion_end_s - 1e-8 and not sim.finished:
                    if deadline_perf is not None and ticks_run > 0 and ticks_run % 8 == 0 and perf_counter() >= deadline_perf:
                        return _timeout_eval()
                    sim.step()
                    ticks_run += 1

            assert_invariants(sim)
        except (AssertionError, ValueError) as exc:
            return self._make_rejected(
                classification="INFEASIBLE",
                reason=str(exc) or type(exc).__name__,
                schedule_feasible=initial_schedule.feasible,
                delayed_tasks=len(initial_schedule.delayed_tasks),
                advanced_tasks=len(initial_schedule.advanced_tasks),
                unscheduled_tasks=len(initial_schedule.unscheduled_tasks),
                estimated_mean_completion_s=initial_schedule.estimated_mean_completion_s,
            )

        completed = {oid: sim.state.orders[oid].completed_s for oid in self.order_ids}
        completion_source: dict[str, str] = {}
        in_horizon_count = 0
        tail_rule_count = 0
        unresolved_count = 0
        for oid in self.order_ids:
            if oid in done_in_horizon:
                completion_source[oid] = "planning_horizon"
                in_horizon_count += 1
            elif completed[oid] is not None:
                completion_source[oid] = "completion_rule"
                tail_rule_count += 1
            else:
                completion_source[oid] = "unresolved"
                unresolved_count += 1

        if unresolved_count == 0:
            # Exact Equation 1: J(X, t) = (1 / |O_t|) * sum_{o in O_t} (C_hat_o(X) - r_o)
            eq1 = sum(
                completed[oid] - sim.state.orders[oid].arrival_s for oid in self.order_ids
            ) / len(self.order_ids)
            classification = (
                "RESOLVED_IN_HORIZON" if tail_rule_count == 0 else "RESOLVED_BY_COMPLETION_RULE"
            )
            result = Evaluation(
                score=eq1,
                open_orders=0,
                feasible=True,
                order_ids=self.order_ids,
                predicted_completion_s=completed,
                schedule_feasible=initial_schedule.feasible,
                rollout_feasible=True,
                infeasibility_reason=initial_schedule.infeasibility_reason,
                delayed_tasks=len(initial_schedule.delayed_tasks),
                advanced_tasks=len(initial_schedule.advanced_tasks),
                unscheduled_tasks=len(initial_schedule.unscheduled_tasks),
                estimated_mean_completion_s=initial_schedule.estimated_mean_completion_s,
                timed_out=False,
                classification=classification,
                resolved=True,
                predicted_objective_s=eq1,
                has_incomplete_penalty=False,
                planning_horizon_s=self.planning_horizon_s,
                completion_horizon_s=self.completion_horizon_s,
                completion_rule=self.completion_rule_name,
                completed_in_horizon=in_horizon_count,
                completed_by_completion_rule=tail_rule_count,
                completion_source=completion_source,
            )
            self._rollout_cache[eff_key] = result
            return result

        # Unresolvable candidate: physically valid rollout, but >= 1 order could not finish even under
        # the common completion rule. Do NOT average only early-completing orders and do NOT equate the
        # documented ranking penalty with an actual Equation 1 predicted completion time.
        penalized_values = [
            (
                end - sim.state.orders[oid].arrival_s
                if end is not None
                else sim.now - sim.state.orders[oid].arrival_s + self.total_horizon_s
            )
            for oid, end in completed.items()
        ]
        penalized_score = sum(penalized_values) / len(penalized_values)
        result = Evaluation(
            score=penalized_score,
            open_orders=unresolved_count,
            feasible=True,
            order_ids=self.order_ids,
            predicted_completion_s=completed,
            schedule_feasible=initial_schedule.feasible,
            rollout_feasible=True,
            infeasibility_reason=initial_schedule.infeasibility_reason or "unresolved_after_completion_rule",
            delayed_tasks=len(initial_schedule.delayed_tasks),
            advanced_tasks=len(initial_schedule.advanced_tasks),
            unscheduled_tasks=len(initial_schedule.unscheduled_tasks),
            estimated_mean_completion_s=initial_schedule.estimated_mean_completion_s,
            timed_out=False,
            classification="UNRESOLVABLE",
            resolved=False,
            predicted_objective_s=None,
            has_incomplete_penalty=True,
            planning_horizon_s=self.planning_horizon_s,
            completion_horizon_s=self.completion_horizon_s,
            completion_rule=self.completion_rule_name,
            completed_in_horizon=in_horizon_count,
            completed_by_completion_rule=tail_rule_count,
            completion_source=completion_source,
        )
        self._rollout_cache[eff_key] = result
        return result
