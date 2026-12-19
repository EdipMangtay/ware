"""Grey Wolf Optimizer (Mirjalili et al., 2014) with random-key decoding (Komaki & Kayvanfar, 2015)."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import random
from time import perf_counter

from engine import WarehouseSimulator
from planning.schedule_builder import PlanResult, build_schedule, default_sequences


@dataclass
class GwoResult:
    """Result of one GWO planning call at the current simulator state."""

    best_plan: PlanResult
    best_keys: list[float]
    best_J: float
    seed_J: dict[str, float]
    evaluations: int
    iterations: int
    wall_ms: float
    best_prep: list[str] = field(default_factory=list)
    best_release: list[str] = field(default_factory=list)
    task_ids: list[str] = field(default_factory=list)
    item_ids: list[str] = field(default_factory=list)


def collect_decision_ids(
    sim: WarehouseSimulator,
    *,
    max_orders_in_plan: int | None = None,
) -> tuple[list[str], list[str]]:
    """Return ``(queued_task_ids, releasable_item_ids)`` for open orders O_t.

    When ``max_orders_in_plan`` is set, only the oldest open orders (by arrival time,
    then order id) up to that limit are included in the GWO decision vector; any newer
    open orders are left unlisted so ``SequencePolicy`` / ``PlannedGwoPolicy`` append
    them in FIFO order.
    """
    open_orders = [o for o in sim.orders.values() if o.status != "COMPLETED"]
    if max_orders_in_plan is not None and len(open_orders) > max_orders_in_plan:
        open_orders.sort(key=lambda o: (o.arrival_s, o.id))
        open_orders = open_orders[:max_orders_in_plan]
    open_order_ids = {o.id for o in open_orders}

    task_ids = [
        t.id
        for t in sim.tasks.values()
        if t.order_id in open_order_ids and t.status == "QUEUED"
    ]

    ready_item_ids = [
        c.item_id
        for c in sim.carriers.values()
        if c.order_id in open_order_ids and c.state == "READY"
    ]
    ready_set = set(ready_item_ids)
    other_item_ids = [
        it.id
        for it in sim.items.values()
        if it.order_id in open_order_ids
        and it.id not in ready_set
        and it.location not in ("ON_BELT", "CONSOLIDATION", "PACKAGE")
    ]
    item_ids = ready_item_ids + other_item_ids
    return task_ids, item_ids


def encode_sequence_keys(ids: list[str], preferred_order: list[str]) -> list[float]:
    """Encode ``preferred_order`` as random keys in (0, 1) over ``ids``."""
    n = len(ids)
    if n == 0:
        return []
    rank = {x: idx for idx, x in enumerate(preferred_order)}
    default_rank = len(rank)
    ordered = sorted(range(n), key=lambda i: (rank.get(ids[i], default_rank), i))
    keys = [0.0] * n
    for pos, orig_idx in enumerate(ordered):
        keys[orig_idx] = (pos + 0.5) / n
    return keys


def decode_keys(
    task_ids: list[str],
    item_ids: list[str],
    keys: list[float],
    *,
    search_prep: bool = True,
    fixed_prep: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Decode random-key vector ``X = (p, q)`` by ascending argsort."""
    m = len(task_ids)
    n = len(item_ids)
    if search_prep:
        p = keys[:m]
        prep_order = [task_ids[i] for i in sorted(range(m), key=lambda i: (p[i], i))]
    else:
        prep_order = list(fixed_prep) if fixed_prep is not None else list(task_ids)

    q = keys[m : m + n] if len(keys) >= m + n else keys[:n]
    rel_order = [item_ids[i] for i in sorted(range(n), key=lambda i: (q[i], i))]
    return prep_order, rel_order


def run_gwo(
    sim: WarehouseSimulator,
    *,
    search_prep: bool = True,
    population_size: int = 10,
    max_iterations: int = 12,
    time_budget_s: float = 1.5,
    budget_mode: str = "wall",
    max_evaluations: int | None = None,
    max_orders_in_plan: int = 40,
    horizon_s: float = 120.0,
    lookahead_tick_s: float = 0.4,
    incumbent_prep: list[str] | None = None,
    incumbent_release: list[str] | None = None,
    rng: random.Random | None = None,
) -> GwoResult:
    """Optimize ``(prep_priority, release_priority)`` with standard GWO on a simulator snapshot.

    Budget modes:
      - ``"wall"``: stop at ``max_iterations``, ``max_evaluations`` (if set), or ``time_budget_s``.
      - ``"iterations"``: stop deterministically at ``max_iterations`` (and ``max_evaluations``
        if set); wall-clock time acts only as a high safety cap (>= 60 s).
    """
    if budget_mode not in ("wall", "iterations"):
        raise ValueError(f"Unknown budget_mode '{budget_mode}'. Expected 'wall' or 'iterations'.")

    t0 = perf_counter()
    planner_rng = rng if rng is not None else sim.planner_rng
    pop_n = max(3, int(population_size))
    t_max = max(1, int(max_iterations))
    safety_wall_s = time_budget_s if budget_mode == "wall" else max(60.0, time_budget_s * 40.0)

    # Clamp lookahead tick safely within safe_gap / belt_speed
    max_safe_tick_s = sim.cfg.safe_gap_m / sim.cfg.belt_speed_mps
    eff_tick_s = min(lookahead_tick_s, max_safe_tick_s)

    task_ids, item_ids = collect_decision_ids(sim, max_orders_in_plan=max_orders_in_plan)
    m = len(task_ids)
    n = len(item_ids)
    dim = m + n

    b1_prep, b1_rel = default_sequences(sim, rule="B1")
    b2_prep, b2_rel = default_sequences(sim, rule="B2")

    p_b1 = encode_sequence_keys(task_ids, b1_prep)
    q_b1 = encode_sequence_keys(item_ids, b1_rel)
    p_b2 = p_b1 if not search_prep else encode_sequence_keys(task_ids, b2_prep)
    q_b2 = encode_sequence_keys(item_ids, b2_rel)

    # Memoize deterministic build_schedule evaluations across identical decoded sequences
    eval_cache: dict[tuple[tuple[str, ...], tuple[str, ...]], PlanResult] = {}
    evaluations = 0

    def evaluate_keys(keys: list[float]) -> tuple[PlanResult, list[str], list[str]]:
        nonlocal evaluations
        prep, rel = decode_keys(
            task_ids,
            item_ids,
            keys,
            search_prep=search_prep,
            fixed_prep=task_ids,
        )
        # Preserve exact B1 carrier drop-order when keys reproduce B1 and no READY items are reordered
        cache_key = (tuple(prep), tuple(rel))
        cached = eval_cache.get(cache_key)
        evaluations += 1
        if cached is not None:
            return cached, prep, rel
        plan = build_schedule(
            sim,
            prep,
            rel,
            horizon_s=horizon_s,
            lookahead_tick_s=eff_tick_s,
        )
        eval_cache[cache_key] = plan
        return plan, prep, rel

    # Degenerate case: nothing to schedule or release
    if dim == 0 or (not search_prep and n == 0):
        empty_keys = list(p_b1) + list(q_b1)
        plan, prep, rel = evaluate_keys(empty_keys)
        seed_j: dict[str, float] = {"B1": plan.J, "B2": plan.J}
        if incumbent_prep is not None or incumbent_release is not None:
            seed_j["incumbent"] = plan.J
        return GwoResult(
            best_plan=plan,
            best_keys=empty_keys,
            best_J=plan.J,
            seed_J=seed_j,
            evaluations=evaluations,
            iterations=0,
            wall_ms=round((perf_counter() - t0) * 1000.0, 3),
            best_prep=prep,
            best_release=rel,
            task_ids=task_ids,
            item_ids=item_ids,
        )

    # Build seeded initial population: wolf 0 = B1, wolf 1 = B2, wolf 2 = incumbent (if any), rest random
    seed_wolves: list[tuple[str, list[float]]] = [
        ("B1", list(p_b1) + list(q_b1)),
        ("B2", list(p_b2) + list(q_b2)),
    ]
    if incumbent_prep is not None or incumbent_release is not None:
        p_inc = p_b1 if not search_prep else encode_sequence_keys(task_ids, incumbent_prep or [])
        q_inc = encode_sequence_keys(item_ids, incumbent_release or [])
        seed_wolves.append(("incumbent", list(p_inc) + list(q_inc)))

    population: list[list[float]] = []
    fitness: list[float] = []
    seed_J: dict[str, float] = {}

    best_plan: PlanResult | None = None
    best_keys: list[float] = []
    best_J: float = math.inf
    best_prep: list[str] = []
    best_release: list[str] = []

    # Track top-3 distinct feasible leaders (elitist archive for alpha, beta, delta)
    leaders: list[tuple[float, list[float]]] = []

    def record_candidate(keys: list[float], plan: PlanResult, prep: list[str], rel: list[str]) -> float:
        nonlocal best_plan, best_keys, best_J, best_prep, best_release, leaders
        fit = plan.J if plan.feasible else math.inf
        if plan.feasible:
            if best_plan is None or fit < best_J:
                best_plan = plan
                best_keys = list(keys)
                best_J = fit
                best_prep = list(prep)
                best_release = list(rel)
            leaders.append((fit, list(keys)))
            leaders.sort(key=lambda item: item[0])
            if len(leaders) > 3:
                leaders = leaders[:3]
        return fit

    # Always evaluate deterministic seeds first so a feasible solution is guaranteed
    fallback_plan: PlanResult | None = None
    fallback_keys: list[float] = []
    fallback_prep: list[str] = []
    fallback_rel: list[str] = []
    for label, x_seed in seed_wolves:
        plan, prep, rel = evaluate_keys(x_seed)
        if fallback_plan is None:
            fallback_plan = plan
            fallback_keys = list(x_seed)
            fallback_prep = list(prep)
            fallback_rel = list(rel)
        fit = record_candidate(x_seed, plan, prep, rel)
        seed_J[label] = fit
        population.append(x_seed)
        fitness.append(fit)

    def budget_exhausted() -> bool:
        if max_evaluations is not None and evaluations >= max_evaluations:
            return True
        return (perf_counter() - t0) >= safety_wall_s

    # Fill remaining population slots with uniform random wolves from planner_rng
    while len(population) < pop_n:
        if budget_exhausted():
            break
        if search_prep:
            x_rand = [planner_rng.random() for _ in range(dim)]
        else:
            x_rand = list(p_b1) + [planner_rng.random() for _ in range(n)]
        plan, prep, rel = evaluate_keys(x_rand)
        fit = record_candidate(x_rand, plan, prep, rel)
        population.append(x_rand)
        fitness.append(fit)

    def get_alpha_beta_delta() -> tuple[list[float], list[float], list[float]]:
        if len(leaders) >= 3:
            return leaders[0][1], leaders[1][1], leaders[2][1]
        if len(leaders) == 2:
            return leaders[0][1], leaders[1][1], leaders[1][1]
        if len(leaders) == 1:
            return leaders[0][1], leaders[0][1], leaders[0][1]
        return population[0], population[0], population[0]

    # Standard GWO iterations: a linearly decreases 2 -> 0
    completed_iterations = 0
    start_dim = 0 if search_prep else m

    for k in range(1, t_max + 1):
        if budget_exhausted():
            break
        a = 2.0 - 2.0 * (k / t_max)
        alpha, beta, delta = get_alpha_beta_delta()
        iter_updated = False

        for i in range(len(population)):
            if budget_exhausted():
                break
            x_cur = population[i]
            x_new = list(p_b1) + [0.0] * n if not search_prep else [0.0] * dim

            for j in range(start_dim, dim):
                xj = x_cur[j]

                r1 = planner_rng.random()
                r2 = planner_rng.random()
                a1 = 2.0 * a * r1 - a
                c1 = 2.0 * r2
                y1 = alpha[j] - a1 * abs(c1 * alpha[j] - xj)

                r1 = planner_rng.random()
                r2 = planner_rng.random()
                a2 = 2.0 * a * r1 - a
                c2 = 2.0 * r2
                y2 = beta[j] - a2 * abs(c2 * beta[j] - xj)

                r1 = planner_rng.random()
                r2 = planner_rng.random()
                a3 = 2.0 * a * r1 - a
                c3 = 2.0 * r2
                y3 = delta[j] - a3 * abs(c3 * delta[j] - xj)

                val = (y1 + y2 + y3) / 3.0
                if val < 0.0:
                    val = 0.0
                elif val > 1.0:
                    val = 1.0
                x_new[j] = val

            plan, prep, rel = evaluate_keys(x_new)
            fit = record_candidate(x_new, plan, prep, rel)
            population[i] = x_new
            fitness[i] = fit
            iter_updated = True

        if iter_updated:
            completed_iterations += 1

    if best_plan is None:
        assert fallback_plan is not None
        best_plan = fallback_plan
        best_keys = fallback_keys
        best_J = math.inf
        best_prep = fallback_prep
        best_release = fallback_rel
    wall_ms = (perf_counter() - t0) * 1000.0
    return GwoResult(
        best_plan=best_plan,
        best_keys=best_keys,
        best_J=best_J,
        seed_J=seed_J,
        evaluations=evaluations,
        iterations=completed_iterations,
        wall_ms=round(wall_ms, 3),
        best_prep=best_prep,
        best_release=best_release,
        task_ids=task_ids,
        item_ids=item_ids,
    )
