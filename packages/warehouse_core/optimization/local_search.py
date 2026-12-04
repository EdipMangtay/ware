"""Modular Integrated Local Search optimizer (B4) on the shared Priorities representation."""
from __future__ import annotations
import math

from .base import EvaluationTracker, OptimizationContext, Optimizer, SearchResult
from .representation import Priorities, apply_neighborhood

# 3x3 Latin square over {relocation, insertion, swap} x {preparation, conveyor, joint}:
# every 3 moves touch all 3 neighborhoods and all 3 scopes; every 9 moves cover all pairs.
LOCAL_SEARCH_SCHEDULE: tuple[tuple[str, str], ...] = (
    ("relocation", "preparation"),
    ("insertion", "conveyor"),
    ("swap", "joint"),
    ("relocation", "conveyor"),
    ("insertion", "joint"),
    ("swap", "preparation"),
    ("relocation", "joint"),
    ("insertion", "preparation"),
    ("swap", "conveyor"),
)


class IntegratedLocalSearchOptimizer(Optimizer):
    """B4 optimizer exploring relocation, insertion, and swap neighborhoods on Priorities."""

    name = "local_search"
    variant = "latin_square_neighborhood_ls"

    def __init__(self, dedup_retries: int = 6):
        if type(dedup_retries) is not int or dedup_retries < 1:
            raise ValueError("dedup_retries must be a positive integer")
        self.dedup_retries = dedup_retries

    def optimize(self, ctx: OptimizationContext) -> SearchResult:
        tracker = EvaluationTracker(ctx)
        ids = ctx.task_ids
        n = len(ids)

        if n == 0:
            return tracker.finalize(
                algorithm=self.name,
                algorithm_variant=self.variant,
                population_size=None,
                configured_population_size=None,
                generations=0,
            )

        if n == 1:
            if tracker.available():
                res = tracker.evaluate(ctx.baseline, "seed:single_task", generation=0)
                score_val = res.score if (res.feasible and math.isfinite(res.score)) else None
                tracker.convergence.append(
                    dict(
                        generation=0,
                        phase="init",
                        evaluations=tracker.evaluations,
                        a=None,
                        best_score=score_val,
                        feasible_in_generation=1 if score_val is not None else 0,
                        evaluated_in_generation=1,
                        unique_candidates=len(tracker.eval_cache),
                        duplicate_candidates=tracker.duplicate_candidates,
                    )
                )
            return tracker.finalize(
                algorithm=self.name,
                algorithm_variant=self.variant,
                population_size=None,
                configured_population_size=None,
                generations=0,
            )

        seed_specs: list[tuple[Priorities, str]] = [(ctx.previous, "seed:previous")]
        if ctx.baseline != ctx.previous:
            seed_specs.append((ctx.baseline, "seed:baseline"))
        if ctx.secondary_seed is not None and ctx.secondary_seed not in {ctx.previous, ctx.baseline}:
            seed_specs.append((ctx.secondary_seed, "seed:reference"))

        init_feasible = 0
        init_evals = 0
        for seed_plan, op_label in seed_specs:
            if not tracker.available():
                break
            res = tracker.evaluate(tracker.project(seed_plan), op_label, generation=0)
            init_evals += 1
            if res.feasible and math.isfinite(res.score):
                init_feasible += 1

        if init_evals:
            tracker.convergence.append(
                dict(
                    generation=0,
                    phase="init",
                    evaluations=tracker.evaluations,
                    a=None,
                    best_score=tracker.best_score if math.isfinite(tracker.best_score) else None,
                    feasible_in_generation=init_feasible,
                    evaluated_in_generation=init_evals,
                    unique_candidates=len(tracker.eval_cache),
                    duplicate_candidates=tracker.duplicate_candidates,
                )
            )

        move_step = 0
        rng = ctx.rng
        while tracker.available():
            op, scope = LOCAL_SEARCH_SCHEDULE[move_step % len(LOCAL_SEARCH_SCHEDULE)]
            incumbent = tracker.best_plan if math.isfinite(tracker.best_score) else ctx.baseline
            candidate = incumbent
            for _ in range(self.dedup_retries):
                trial = apply_neighborhood(incumbent, op, scope, rng)
                candidate = trial
                if trial not in tracker.eval_cache:
                    break
            res = tracker.evaluate(candidate, f"local_search:{op}:{scope}", generation=move_step + 1)
            move_step += 1
            tracker.convergence.append(
                dict(
                    generation=move_step,
                    phase="neighbor",
                    evaluations=tracker.evaluations,
                    a=None,
                    best_score=tracker.best_score if math.isfinite(tracker.best_score) else None,
                    feasible_in_generation=1 if (res.feasible and math.isfinite(res.score)) else 0,
                    evaluated_in_generation=1,
                    unique_candidates=len(tracker.eval_cache),
                    duplicate_candidates=tracker.duplicate_candidates,
                )
            )

        return tracker.finalize(
            algorithm=self.name,
            algorithm_variant=self.variant,
            population_size=None,
            configured_population_size=None,
            generations=move_step,
        )
