"""Modular optimization interfaces, shared evaluation tracker, and statistics."""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
import math
import statistics
from time import perf_counter
from typing import Any

from warehouse_core.planning.schedule_builder import ScheduleBuilder
from .evaluation import CandidateEvaluator, Evaluation
from .representation import Priorities


@dataclass(frozen=True)
class EvaluationStats:
    evaluations: int
    rollout_evaluations: int
    feasible_candidates: int
    infeasible_candidates: int
    feasible_ratio: float | None
    unique_candidates: int
    duplicate_candidates: int
    best_score: float | None
    worst_feasible_score: float | None
    mean_feasible_score: float | None
    median_feasible_score: float | None
    std_feasible_score: float | None
    resolved_candidates: int = 0
    unresolvable_candidates: int = 0
    infeasible_physical_candidates: int = 0
    timed_out_candidates: int = 0
    best_predicted_objective_s: float | None = None
    timed_out: bool = False
    fallback: bool = False
    fallback_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SearchResult:
    plan: Priorities
    score: float | None
    evaluations: int
    compute_ms: float
    cohort: list[str]
    candidates: list[dict]
    fallback: bool = False
    algorithm: str = ""
    algorithm_variant: str = ""
    population_size: int | None = None
    configured_population_size: int | None = None
    generations: int = 0
    timed_out: bool = False
    fallback_reason: str | None = None
    convergence: list[dict] = field(default_factory=list)
    stats: EvaluationStats | None = None
    predicted_objective_s: float | None = None
    objective_classification: str = "EMPTY_COHORT"
    planning_horizon_s: float = 0.0
    completion_rule: str = "fifo"


@dataclass
class OptimizationContext:
    engine: Any
    evaluator: CandidateEvaluator
    task_ids: list[str]
    baseline: Priorities
    previous: Priorities
    secondary_seed: Priorities | None
    conveyor_only: bool
    fixed_preparation: tuple[str, ...] | None
    budget: int
    time_limit_ms: float | None
    population_size: int | None
    rng: Any
    started_perf: float

    @property
    def deadline_perf(self) -> float | None:
        if self.time_limit_ms is None:
            return None
        return self.started_perf + self.time_limit_ms / 1000.0


class EvaluationTracker:
    """Shared budget, deadline, duplicate-detection, incumbent, and fallback controller.

    Every optimizer (GWO, local search, or any pluggable future algorithm) uses this exact
    tracker so computational budgets, duplicate caching, wall-clock deadlines, physical
    safety fallbacks, and evaluation statistics remain 100% uniform across comparisons.
    """

    def __init__(self, ctx: OptimizationContext):
        self.ctx = ctx
        self.evaluations: int = 0
        self.rollout_evaluations: int = 0
        self.duplicate_candidates: int = 0
        self.candidates: list[dict] = []
        self.eval_cache: dict[Priorities, Evaluation] = {}
        self.best_plan: Priorities = ctx.previous
        self.best_score: float = float("inf")
        self.timed_out: bool = False
        self.convergence: list[dict] = []

    def deadline_exceeded(self) -> bool:
        deadline = self.ctx.deadline_perf
        if deadline is None:
            return False
        if perf_counter() >= deadline:
            self.timed_out = True
            return True
        return False

    def available(self) -> bool:
        if self.evaluations >= self.ctx.budget:
            return False
        if self.timed_out or self.deadline_exceeded():
            return False
        return True

    def project(self, plan: Priorities) -> Priorities:
        adapted = plan.adapt(self.ctx.task_ids)
        if self.ctx.conveyor_only:
            return Priorities(self.ctx.baseline.preparation, adapted.conveyor)
        return adapted

    def evaluate(
        self,
        plan: Priorities,
        operator: str,
        *,
        generation: int = 0,
        wolf_index: int | None = None,
    ) -> Evaluation:
        if self.ctx.conveyor_only and plan.preparation != self.ctx.baseline.preparation:
            raise AssertionError("B3 (gwo_conveyor) must never modify FIFO preparation priorities")

        cached = self.eval_cache.get(plan)
        if cached is not None:
            result = cached
            is_duplicate = True
            self.duplicate_candidates += 1
        else:
            is_duplicate = False
            deadline = self.ctx.deadline_perf
            # Call with deadline_perf only if supported (supports simple monkeypatched 1-arg mocks in tests).
            try:
                result = self.ctx.evaluator.evaluate(plan, deadline_perf=deadline)
            except TypeError:
                result = self.ctx.evaluator.evaluate(plan)
            self.rollout_evaluations += 1
            if result.timed_out:
                self.timed_out = True
            else:
                self.eval_cache[plan] = result

        self.evaluations += 1
        feasible_finite = result.feasible and math.isfinite(result.score)
        if feasible_finite and result.score < self.best_score:
            self.best_plan = plan
            self.best_score = result.score

        # Derive exact Equation 1 predicted objective value strictly separately from penalized scores.
        if result.predicted_objective_s is not None:
            pred_obj = result.predicted_objective_s
        elif (
            feasible_finite
            and result.resolved
            and not result.has_incomplete_penalty
            and result.open_orders == 0
            and len(result.order_ids) > 0
        ):
            pred_obj = result.score
        else:
            pred_obj = None

        classification = result.classification
        if result.timed_out:
            classification = "TIMEOUT"
        elif not feasible_finite:
            classification = "INFEASIBLE"
        elif result.open_orders > 0 or result.has_incomplete_penalty or not result.resolved:
            classification = "UNRESOLVABLE"

        entry = dict(
            evaluation=self.evaluations,
            generation=generation,
            operator=operator,
            score=result.score if feasible_finite else None,
            predicted_objective_s=pred_obj,
            classification=classification,
            feasible=feasible_finite,
            resolved=feasible_finite and classification in {"RESOLVED_IN_HORIZON", "RESOLVED_BY_COMPLETION_RULE", "EMPTY_COHORT"},
            has_incomplete_penalty=result.has_incomplete_penalty or (feasible_finite and classification == "UNRESOLVABLE"),
            duplicate=is_duplicate,
            timed_out=result.timed_out,
            schedule_feasible=result.schedule_feasible,
            rollout_feasible=result.rollout_feasible,
            infeasibility_reason=result.infeasibility_reason,
            completed_in_horizon=result.completed_in_horizon,
            completed_by_completion_rule=result.completed_by_completion_rule,
            delayed_tasks=result.delayed_tasks,
            advanced_tasks=result.advanced_tasks,
            unscheduled_tasks=result.unscheduled_tasks,
            estimated_mean_completion_s=result.estimated_mean_completion_s,
            open_orders=result.open_orders,
            preparation=list(plan.preparation),
            conveyor=list(plan.conveyor),
        )
        if wolf_index is not None:
            entry["wolf_index"] = wolf_index
        self.candidates.append(entry)
        return result

    def _validate_live_schedule(self, plan: Priorities) -> bool:
        try:
            schedule = ScheduleBuilder.build(self.ctx.engine, plan)
            return bool(schedule.feasible)
        except (AssertionError, ValueError):
            return False

    def select_safe_plan(self) -> tuple[Priorities, float | None, bool, str | None]:
        """Return (plan, score, fallback, fallback_reason) with independent physical validation."""
        if len(self.ctx.task_ids) == 0:
            return Priorities((), ()), 0.0, False, None

        if math.isfinite(self.best_score) and self._validate_live_schedule(self.best_plan):
            selected = self.best_plan
            if self.ctx.conveyor_only and selected.preparation != self.ctx.baseline.preparation:
                raise AssertionError("B3 (gwo_conveyor) returned non-FIFO preparation priorities")
            return selected, self.best_score, False, None

        # Safe fallback: independently validate baseline, secondary seed, then previous plan.
        fallback_reason = (
            "time_limit_exceeded"
            if self.timed_out and not math.isfinite(self.best_score)
            else "incumbent_schedule_infeasible"
            if math.isfinite(self.best_score)
            else "no_feasible_candidate"
        )
        fallback_candidates: list[Priorities] = [self.ctx.baseline]
        if self.ctx.secondary_seed is not None and self.ctx.secondary_seed != self.ctx.baseline:
            fallback_candidates.append(self.ctx.secondary_seed)
        if self.ctx.previous not in fallback_candidates:
            fallback_candidates.append(self.ctx.previous)

        for cand in fallback_candidates:
            projected = self.project(cand)
            if self._validate_live_schedule(projected):
                cached = self.eval_cache.get(projected)
                cached_score = cached.score if (cached and cached.feasible and math.isfinite(cached.score)) else None
                return projected, cached_score, True, fallback_reason

        # Even if every candidate exceeds reservation horizon (e.g. long belt stop), return projected baseline.
        return self.project(self.ctx.baseline), None, True, fallback_reason

    def build_stats(self, fallback: bool, fallback_reason: str | None) -> EvaluationStats:
        feasible_scores = [
            c["score"] for c in self.candidates if c["feasible"] and c["score"] is not None
        ]
        resolved_objectives = [
            c["predicted_objective_s"]
            for c in self.candidates
            if c.get("predicted_objective_s") is not None
        ]
        resolved_count = sum(1 for c in self.candidates if c.get("resolved"))
        unresolvable_count = sum(1 for c in self.candidates if c.get("classification") == "UNRESOLVABLE")
        timed_out_count = sum(1 for c in self.candidates if c.get("classification") == "TIMEOUT")
        infeasible_physical_count = sum(1 for c in self.candidates if c.get("classification") == "INFEASIBLE")
        feasible_count = len(feasible_scores)
        infeasible_count = self.evaluations - feasible_count
        feasible_ratio = (feasible_count / self.evaluations) if self.evaluations > 0 else None
        unique_count = len(self.eval_cache)
        if feasible_scores:
            best = min(feasible_scores)
            worst = max(feasible_scores)
            mean = sum(feasible_scores) / feasible_count
            median = statistics.median(feasible_scores)
            std = statistics.pstdev(feasible_scores) if feasible_count > 1 else 0.0
        else:
            best = worst = mean = median = std = None
        return EvaluationStats(
            evaluations=self.evaluations,
            rollout_evaluations=self.rollout_evaluations,
            feasible_candidates=feasible_count,
            infeasible_candidates=infeasible_count,
            feasible_ratio=feasible_ratio,
            unique_candidates=unique_count,
            duplicate_candidates=self.duplicate_candidates,
            best_score=best,
            worst_feasible_score=worst,
            mean_feasible_score=mean,
            median_feasible_score=median,
            std_feasible_score=std,
            resolved_candidates=resolved_count,
            unresolvable_candidates=unresolvable_count,
            infeasible_physical_candidates=infeasible_physical_count,
            timed_out_candidates=timed_out_count,
            best_predicted_objective_s=min(resolved_objectives) if resolved_objectives else None,
            timed_out=self.timed_out,
            fallback=fallback,
            fallback_reason=fallback_reason,
        )

    def finalize(
        self,
        *,
        algorithm: str,
        algorithm_variant: str,
        population_size: int | None = None,
        configured_population_size: int | None = None,
        generations: int = 0,
    ) -> SearchResult:
        plan, score, fallback, fallback_reason = self.select_safe_plan()
        stats = self.build_stats(fallback, fallback_reason)
        selected_eval = self.eval_cache.get(plan)
        if len(self.ctx.evaluator.order_ids) == 0:
            pred_obj = None
            obj_class = "EMPTY_COHORT"
        elif selected_eval is not None and selected_eval.feasible and math.isfinite(selected_eval.score):
            if selected_eval.predicted_objective_s is not None:
                pred_obj = selected_eval.predicted_objective_s
            elif selected_eval.resolved and not selected_eval.has_incomplete_penalty and selected_eval.open_orders == 0:
                pred_obj = selected_eval.score
            else:
                pred_obj = None
            obj_class = (
                "UNRESOLVABLE"
                if (selected_eval.open_orders > 0 or selected_eval.has_incomplete_penalty or not selected_eval.resolved)
                else selected_eval.classification
            )
        else:
            pred_obj = None
            obj_class = "TIMEOUT" if self.timed_out else "FALLBACK"
        return SearchResult(
            plan=plan,
            score=score,
            evaluations=self.evaluations,
            compute_ms=(perf_counter() - self.ctx.started_perf) * 1000.0,
            cohort=list(self.ctx.evaluator.order_ids),
            candidates=self.candidates,
            fallback=fallback,
            algorithm=algorithm,
            algorithm_variant=algorithm_variant,
            population_size=population_size,
            configured_population_size=configured_population_size,
            generations=generations,
            timed_out=self.timed_out,
            fallback_reason=fallback_reason,
            convergence=self.convergence,
            stats=stats,
            predicted_objective_s=pred_obj,
            objective_classification=obj_class,
            planning_horizon_s=getattr(self.ctx.evaluator, "planning_horizon_s", 0.0),
            completion_rule=getattr(self.ctx.evaluator, "completion_rule_name", "fifo"),
        )


class Optimizer(ABC):
    """Pluggable discrete scheduling optimizer interface decoupled from physical simulation."""

    name: str
    variant: str

    @abstractmethod
    def optimize(self, ctx: OptimizationContext) -> SearchResult:
        """Optimize Priorities(preparation, conveyor) within ctx.budget and ctx.time_limit_ms."""
