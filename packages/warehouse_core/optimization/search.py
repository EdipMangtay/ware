"""Modular search dispatcher and pluggable optimizer registry."""
from __future__ import annotations
from time import perf_counter

from .base import EvaluationStats, OptimizationContext, Optimizer, SearchResult
from .evaluation import CandidateEvaluator
from .gwo import GreyWolfOptimizer
from .local_search import IntegratedLocalSearchOptimizer, LOCAL_SEARCH_SCHEDULE
from .representation import Priorities

OPTIMIZERS: dict[str, Optimizer] = {
    "gwo_conveyor": GreyWolfOptimizer(),
    "local_search": IntegratedLocalSearchOptimizer(),
    "gwo_integrated": GreyWolfOptimizer(),
}


def register_optimizer(policy_id: str, optimizer: Optimizer) -> None:
    """Register an alternative optimizer for a policy without modifying physical simulation."""
    if not isinstance(optimizer, Optimizer):
        raise TypeError("optimizer must implement Optimizer")
    OPTIMIZERS[policy_id] = optimizer


def get_optimizer(policy_id: str) -> Optimizer:
    optimizer = OPTIMIZERS.get(policy_id)
    if optimizer is None:
        raise ValueError(f"no search optimizer registered for policy {policy_id!r}")
    return optimizer


def search(
    engine,
    baseline: Priorities,
    secondary_seed: Priorities | None = None,
    *,
    population_size: int | None = None,
    planning_horizon_s: float | None = None,
    optimizer: Optimizer | None = None,
) -> SearchResult:
    started = perf_counter()
    evaluator = CandidateEvaluator(engine, planning_horizon_s=planning_horizon_s)
    ids = list(baseline.preparation)
    conveyor_only = engine.policy == "gwo_conveyor"
    fixed_prep = baseline.preparation if conveyor_only else None

    def project(plan: Priorities) -> Priorities:
        adapted = plan.adapt(ids)
        return Priorities(baseline.preparation, adapted.conveyor) if conveyor_only else adapted

    previous = project(engine.plan)
    projected_secondary = project(secondary_seed) if secondary_seed is not None else None
    configured_pop = (
        population_size
        if population_size is not None
        else getattr(engine, "population_size", getattr(engine, "gwo_population_size", None))
    )

    ctx = OptimizationContext(
        engine=engine,
        evaluator=evaluator,
        task_ids=ids,
        baseline=baseline,
        previous=previous,
        secondary_seed=projected_secondary,
        conveyor_only=conveyor_only,
        fixed_preparation=fixed_prep,
        budget=engine.search_budget,
        time_limit_ms=engine.time_limit_ms,
        population_size=configured_pop,
        rng=engine.search_rng,
        started_perf=started,
    )
    active_optimizer = optimizer if optimizer is not None else get_optimizer(engine.policy)
    return active_optimizer.optimize(ctx)


__all__ = [
    "EvaluationStats",
    "GreyWolfOptimizer",
    "IntegratedLocalSearchOptimizer",
    "LOCAL_SEARCH_SCHEDULE",
    "OPTIMIZERS",
    "OptimizationContext",
    "Optimizer",
    "SearchResult",
    "get_optimizer",
    "register_optimizer",
    "search",
]
