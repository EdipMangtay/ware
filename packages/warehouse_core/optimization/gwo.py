"""Standard synchronous population-based Grey Wolf Optimizer (Mirjalili et al., 2014)
with elitist alpha/beta/delta preservation for discrete random-key scheduling."""
from __future__ import annotations
from dataclasses import dataclass
import math
from typing import Sequence

from .base import EvaluationTracker, OptimizationContext, Optimizer, SearchResult
from .representation import Priorities, decode, encode, split_keys


@dataclass(frozen=True)
class Wolf:
    keys: tuple[float, ...]
    plan: Priorities
    score: float
    feasible: bool
    index: int = 0
    preparation_keys: tuple[float, ...] | None = None
    conveyor_keys: tuple[float, ...] = ()

    @classmethod
    def from_keys(
        cls,
        keys: Sequence[float],
        n: int,
        conveyor_only: bool,
        plan: Priorities,
        score: float,
        feasible: bool,
        index: int = 0,
    ) -> "Wolf":
        prep, belt = split_keys(list(keys), n, conveyor_only=conveyor_only)
        return cls(
            keys=tuple(keys),
            plan=plan,
            score=score,
            feasible=feasible,
            index=index,
            preparation_keys=tuple(prep) if prep is not None else None,
            conveyor_keys=tuple(belt),
        )


def default_population_size(budget: int) -> int:
    """Choose a balanced default pack size that allows multiple synchronous generations."""
    if budget < 18:
        return max(3, min(4, budget))
    if budget < 36:
        return 6
    return 8


def resolve_population_size(configured: int | None, budget: int) -> int:
    """Resolve effective pack size; never exceeds the available evaluation budget."""
    if configured is not None:
        if type(configured) is not int or configured < 3 or configured > 256:
            raise ValueError("population_size must be an integer between 3 and 256")
        return max(1, min(configured, budget))
    return max(1, min(default_population_size(budget), budget))


def exploration_coefficient(generation: int, max_generations: int) -> float:
    """Standard linear exploration-to-exploitation schedule (Mirjalili et al., 2014, Eq. 3.5):

        a(t) = 2 * (1 - t / max_generations),  t in {0, ..., max_generations - 1}

    Starts at a(0) = 2.0 (exploration: |A| can exceed 1) and decreases strictly monotonically
    to a(T-1) = 2 / T <= 1.0 for T >= 2 (exploitation: |A| <= 1) without collapsing to 0.
    """
    if max_generations < 1:
        raise ValueError("max_generations must be >= 1")
    if generation < 0 or generation >= max_generations:
        raise ValueError(f"generation {generation} out of range [0, {max_generations})")
    return 2.0 * (1.0 - generation / max_generations)


def select_leaders(wolves: Sequence[Wolf]) -> tuple[Wolf | None, Wolf | None, Wolf | None]:
    """Select alpha (best), beta (2nd), and delta (3rd) feasible wolves deterministically.

    Prefers up to 3 distinct decoded scheduling plans so leaders preserve structural diversity;
    if fewer than 3 distinct feasible plans exist, fills remaining leader slots with the best
    remaining feasible wolves having distinct continuous key vectors.
    Infeasible or non-finite wolves are never selected as leaders.
    """
    feasible = [w for w in wolves if w.feasible and math.isfinite(w.score)]
    if not feasible:
        return (None, None, None)

    ranked = sorted(
        feasible,
        key=lambda w: (w.score, w.plan.preparation, w.plan.conveyor, w.keys, w.index),
    )

    chosen: list[Wolf] = []
    seen_plans: set[Priorities] = set()
    for wolf in ranked:
        if wolf.plan not in seen_plans:
            chosen.append(wolf)
            seen_plans.add(wolf.plan)
            if len(chosen) == 3:
                break

    if len(chosen) < 3:
        seen_keys = {w.keys for w in chosen}
        for wolf in ranked:
            if wolf.keys not in seen_keys:
                chosen.append(wolf)
                seen_keys.add(wolf.keys)
                if len(chosen) == 3:
                    break

    while len(chosen) < 3:
        chosen.append(None)
    return (chosen[0], chosen[1], chosen[2])


def update_wolf_position(
    current: Sequence[float],
    leaders: Sequence[Sequence[float]],
    a: float,
    rng,
) -> list[float]:
    """Compute the standard GWO continuous position update clipped to [0.0, 1.0].

    For each coordinate j and each active leader L in {alpha, beta, delta}:
        A = 2 * a * r1 - a
        C = 2 * r2
        D = |C * L[j] - current[j]|
        X_L = L[j] - A * D
        X_new[j] = clip(mean_L(X_L), 0.0, 1.0)
    """
    if not leaders:
        raise ValueError("at least one leader vector is required for GWO position update")
    dimensions = len(current)
    updated: list[float] = []
    num_leaders = len(leaders)
    for j in range(dimensions):
        acc = 0.0
        cur_j = current[j]
        for leader in leaders:
            leader_j = leader[j]
            A = 2.0 * a * rng.random() - a
            C = 2.0 * rng.random()
            D = abs(C * leader_j - cur_j)
            acc += leader_j - A * D
        updated.append(min(1.0, max(0.0, acc / num_leaders)))
    return updated


class GreyWolfOptimizer(Optimizer):
    """Standard synchronous population-based Grey Wolf Optimizer with elitist leaders.

    Replaces the prior asynchronous single-wolf replacement variant so that every wolf in a
    generation updates synchronously against the same frozen (alpha, beta, delta) leaders
    and generation-constant exploration-to-exploitation coefficient a(t).
    """

    name = "gwo"
    variant = "standard_synchronous_elitist_gwo"

    def optimize(self, ctx: OptimizationContext) -> SearchResult:
        tracker = EvaluationTracker(ctx)
        ids = ctx.task_ids
        n = len(ids)

        if n == 0:
            return tracker.finalize(
                algorithm=self.name,
                algorithm_variant=self.variant,
                population_size=0,
                configured_population_size=ctx.population_size,
                generations=0,
            )

        if n == 1:
            # Trivial 1-task cohort: evaluate the sole unique permutation once (if budget/deadline allow).
            if tracker.available():
                res = tracker.evaluate(ctx.baseline, "seed:single_task", generation=0, wolf_index=0)
                score_val = res.score if (res.feasible and math.isfinite(res.score)) else None
                tracker.convergence.append(
                    dict(
                        generation=0,
                        phase="init",
                        evaluations=tracker.evaluations,
                        a=None,
                        alpha_score=score_val,
                        beta_score=None,
                        delta_score=None,
                        best_score=score_val,
                        generation_best_score=score_val,
                        generation_mean_score=score_val,
                        feasible_in_generation=1 if score_val is not None else 0,
                        evaluated_in_generation=1,
                        unique_candidates=len(tracker.eval_cache),
                        duplicate_candidates=tracker.duplicate_candidates,
                    )
                )
            return tracker.finalize(
                algorithm=self.name,
                algorithm_variant=self.variant,
                population_size=1,
                configured_population_size=ctx.population_size,
                generations=0,
            )

        dimensions = n if ctx.conveyor_only else 2 * n
        pop_size = resolve_population_size(ctx.population_size, ctx.budget)
        rng = ctx.rng

        # Persistent archive of all evaluated wolves so elitist (alpha, beta, delta) never regress.
        archive: list[Wolf] = []
        pack: list[list[float]] = []

        def record_convergence(
            generation: int,
            phase: str,
            a_val: float | None,
            gen_wolves: list[Wolf],
        ) -> None:
            alpha, beta, delta = select_leaders(archive)
            gen_feasible = [w.score for w in gen_wolves if w.feasible and math.isfinite(w.score)]
            tracker.convergence.append(
                dict(
                    generation=generation,
                    phase=phase,
                    evaluations=tracker.evaluations,
                    a=round(a_val, 6) if a_val is not None else None,
                    alpha_score=alpha.score if alpha is not None else None,
                    beta_score=beta.score if beta is not None else None,
                    delta_score=delta.score if delta is not None else None,
                    best_score=tracker.best_score if math.isfinite(tracker.best_score) else None,
                    generation_best_score=min(gen_feasible) if gen_feasible else None,
                    generation_mean_score=(sum(gen_feasible) / len(gen_feasible)) if gen_feasible else None,
                    feasible_in_generation=len(gen_feasible),
                    evaluated_in_generation=len(gen_wolves),
                    unique_candidates=len(tracker.eval_cache),
                    duplicate_candidates=tracker.duplicate_candidates,
                )
            )

        # ------------------------------------------------------------------
        # Generation 0: Initialization (previous plan + heuristics + random)
        # ------------------------------------------------------------------
        init_wolves: list[Wolf] = []
        seed_specs: list[tuple[Priorities, str]] = [(ctx.previous, "seed:previous")]
        if ctx.baseline != ctx.previous:
            seed_specs.append((ctx.baseline, "seed:baseline"))
        if ctx.secondary_seed is not None and ctx.secondary_seed not in {ctx.previous, ctx.baseline}:
            seed_specs.append((ctx.secondary_seed, "seed:reference"))

        for seed_plan, op_label in seed_specs:
            if not tracker.available():
                break
            projected = tracker.project(seed_plan)
            keys = encode(projected, ids, conveyor_only=ctx.conveyor_only)
            wolf_idx = len(pack)
            res = tracker.evaluate(projected, op_label, generation=0, wolf_index=wolf_idx)
            wolf = Wolf.from_keys(
                keys=keys,
                n=n,
                conveyor_only=ctx.conveyor_only,
                plan=projected,
                score=res.score,
                feasible=res.feasible and math.isfinite(res.score),
                index=wolf_idx,
            )
            init_wolves.append(wolf)
            archive.append(wolf)
            if len(pack) < pop_size:
                pack.append(keys)

        while tracker.available() and len(pack) < pop_size:
            wolf_idx = len(pack)
            keys = [rng.random() for _ in range(dimensions)]
            plan = decode(keys, ids, ctx.fixed_preparation)
            res = tracker.evaluate(plan, "gwo:init_random", generation=0, wolf_index=wolf_idx)
            wolf = Wolf.from_keys(
                keys=keys,
                n=n,
                conveyor_only=ctx.conveyor_only,
                plan=plan,
                score=res.score,
                feasible=res.feasible and math.isfinite(res.score),
                index=wolf_idx,
            )
            init_wolves.append(wolf)
            archive.append(wolf)
            pack.append(keys)

        if init_wolves:
            record_convergence(0, "init", None, init_wolves)

        # ------------------------------------------------------------------
        # Synchronous Population-Based GWO Generations (t = 1 .. T_max)
        # ------------------------------------------------------------------
        remaining_evals = max(0, ctx.budget - tracker.evaluations)
        effective_pop = len(pack)
        max_generations = math.ceil(remaining_evals / effective_pop) if (remaining_evals > 0 and effective_pop > 0) else 0
        completed_generations = 0
        gwo_op = "gwo:conveyor" if ctx.conveyor_only else "gwo:integrated"

        for gen_idx in range(max_generations):
            if not tracker.available():
                break

            # Freeze generation leaders (alpha, beta, delta) and pack positions synchronously.
            alpha, beta, delta = select_leaders(archive)
            leader_vectors = [list(w.keys) for w in (alpha, beta, delta) if w is not None]
            a_val = exploration_coefficient(gen_idx, max_generations)
            frozen_pack = [list(pos) for pos in pack]
            next_pack = [list(pos) for pos in pack]
            gen_wolves: list[Wolf] = []

            for wolf_idx, current_pos in enumerate(frozen_pack):
                if not tracker.available():
                    break
                if leader_vectors:
                    trial_keys = update_wolf_position(current_pos, leader_vectors, a_val, rng)
                    op = gwo_op
                else:
                    # Zero feasible leaders exist yet: explore uniformly to discover feasibility.
                    trial_keys = [rng.random() for _ in range(dimensions)]
                    op = "gwo:explore_infeasible"
                plan = decode(trial_keys, ids, ctx.fixed_preparation)
                res = tracker.evaluate(plan, op, generation=gen_idx + 1, wolf_index=wolf_idx)
                is_ok = res.feasible and math.isfinite(res.score)
                wolf = Wolf.from_keys(
                    keys=trial_keys,
                    n=n,
                    conveyor_only=ctx.conveyor_only,
                    plan=plan,
                    score=res.score,
                    feasible=is_ok,
                    index=wolf_idx,
                )
                gen_wolves.append(wolf)
                if is_ok:
                    next_pack[wolf_idx] = trial_keys
                else:
                    # Re-anchor infeasible wolf cleanly without altering persistent elite leaders.
                    next_pack[wolf_idx] = [rng.random() for _ in range(dimensions)]

            if not gen_wolves:
                break

            # Synchronous population & elite archive update at generation boundary.
            pack = next_pack
            archive.extend(gen_wolves)
            completed_generations += 1
            record_convergence(completed_generations, "generation", a_val, gen_wolves)

        return tracker.finalize(
            algorithm=self.name,
            algorithm_variant=self.variant,
            population_size=effective_pop,
            configured_population_size=ctx.population_size,
            generations=completed_generations,
        )
