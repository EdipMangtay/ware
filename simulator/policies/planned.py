"""Rolling-horizon GWO decision policies: B3 (release-only) and P1 (integrated)."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from policies.base import DecisionPolicy, apply_starvation_guard

if TYPE_CHECKING:
    from engine import SimCarrier, SimTask, WarehouseSimulator
    from planning.gwo import GwoResult


class PlannedGwoPolicy(DecisionPolicy):
    """Rolling-horizon GWO policy with state commitment, event triggers, and incumbent fallback.

    Commitment: tasks already ASSIGNED/PICKED and carriers already ON_BELT are never
    re-planned; GWO optimizes only QUEUED tasks (when ``search_prep=True``) and
    items not yet on the belt.

    Execution modes:
      - Headless runs (tests, experiments): ``defer_planning=False`` (default), so
        ``on_tick`` runs GWO synchronously and deterministically using ``sim.planner_rng``.
      - Real-time server (``SimRuntime``): ``defer_planning=True``, so the 20 ms async
        loop dispatches ``compute_plan`` on a cloned state via ``asyncio.to_thread``
        and calls ``apply_plan`` when ready without stalling WebSocket frames.
    """

    name: str = "P1"

    def __init__(
        self,
        *,
        search_prep: bool = True,
        replan_interval_s: float = 30.0,
        population: int = 10,
        iterations: int = 12,
        time_budget_s: float = 1.5,
        budget_mode: str = "wall",
        max_evaluations: int | None = None,
        max_orders_in_plan: int = 40,
        horizon_s: float = 120.0,
        lookahead_tick_s: float = 0.4,
        name: str | None = None,
    ) -> None:
        self.search_prep: bool = search_prep
        self.name = name if name is not None else ("P1" if search_prep else "B3")
        self.replan_interval_s: float = replan_interval_s
        self.population: int = population
        self.iterations: int = iterations
        self.time_budget_s: float = time_budget_s
        self.budget_mode: str = budget_mode
        self.max_evaluations: int | None = max_evaluations
        self.max_orders_in_plan: int = max_orders_in_plan
        self.horizon_s: float = horizon_s
        self.lookahead_tick_s: float = lookahead_tick_s

        self.defer_planning: bool = False
        self.has_plan: bool = False
        self.current_prep: list[str] = []
        self.current_release: list[str] = []
        self._prep_rank: dict[str, int] = {}
        self._release_rank: dict[str, int] = {}

        self.last_plan_time_s: float | None = None
        self.last_order_count: int = 0
        self.last_disruption_sig: tuple[bool, tuple[str, ...], tuple[str, ...]] | None = None
        self.last_plan_summary: dict[str, Any] | None = None

    @staticmethod
    def _disruption_signature(
        sim: WarehouseSimulator, now_s: float
    ) -> tuple[bool, tuple[str, ...], tuple[str, ...]]:
        failed_robots = tuple(sorted(r.id for r in sim.robots.values() if r.state == "FAILED"))
        failed_packers = tuple(
            sorted(
                p.id
                for p in sim.packing
                if p.failed_until_s is not None and now_s < p.failed_until_s
            )
        )
        return (sim.belt_stopped, failed_robots, failed_packers)

    def replan_trigger(self, sim: WarehouseSimulator, now_s: float) -> str | None:
        """Return trigger reason if re-planning is due at ``now_s``, else ``None``."""
        has_open = any(o.status != "COMPLETED" for o in sim.orders.values())
        if not has_open:
            return None

        sig = self._disruption_signature(sim, now_s)
        if self.last_plan_time_s is None:
            return "initial"
        if sig != self.last_disruption_sig:
            return "disruption"
        if (len(sim.orders) - self.last_order_count) >= 3:
            return "new_orders"
        if (now_s - self.last_plan_time_s) >= self.replan_interval_s - 1e-9:
            return "periodic"
        return None

    def compute_plan(self, sim: WarehouseSimulator) -> GwoResult:
        """Run GWO against ``sim`` (may run synchronously or in a worker thread on a clone)."""
        from planning.gwo import run_gwo

        return run_gwo(
            sim,
            search_prep=self.search_prep,
            population_size=self.population,
            max_iterations=self.iterations,
            time_budget_s=self.time_budget_s,
            budget_mode=self.budget_mode,
            max_evaluations=self.max_evaluations,
            max_orders_in_plan=self.max_orders_in_plan,
            horizon_s=self.horizon_s,
            lookahead_tick_s=self.lookahead_tick_s,
            incumbent_prep=self.current_prep if self.has_plan else None,
            incumbent_release=self.current_release if self.has_plan else None,
        )

    def apply_plan(self, sim: WarehouseSimulator, res: GwoResult, trigger: str) -> dict[str, Any]:
        """Apply ``res`` if strictly better than the re-evaluated incumbent, else keep fallback."""
        j_incumbent = res.seed_J.get("incumbent")
        if j_incumbent is None:
            accepted = bool(res.best_plan.feasible)
        else:
            accepted = bool(res.best_plan.feasible and res.best_J < j_incumbent - 1e-9)

        changed_task_positions = 0
        changed_release_positions = 0

        if accepted:
            if self.search_prep:
                old_prep_default = len(self._prep_rank)
                old_prep_order = sorted(
                    res.task_ids, key=lambda tid: self._prep_rank.get(tid, old_prep_default)
                )
                changed_task_positions = sum(
                    1 for a, b in zip(old_prep_order, res.best_prep) if a != b
                )
                self.current_prep = list(res.best_prep)
                self._prep_rank = {tid: idx for idx, tid in enumerate(self.current_prep)}
            else:
                self.current_prep = []
                self._prep_rank = {}

            old_rel_default = len(self._release_rank)
            old_rel_order = sorted(
                res.item_ids, key=lambda iid: self._release_rank.get(iid, old_rel_default)
            )
            changed_release_positions = sum(
                1 for a, b in zip(old_rel_order, res.best_release) if a != b
            )
            self.current_release = list(res.best_release)
            self._release_rank = {iid: idx for idx, iid in enumerate(self.current_release)}
            self.has_plan = True

        self.last_plan_time_s = sim.time_s
        self.last_order_count = len(sim.orders)
        self.last_disruption_sig = self._disruption_signature(sim, sim.time_s)

        def _fmt(val: float | None) -> float | None:
            if val is None or not math.isfinite(val):
                return None
            return round(val, 3)

        summary: dict[str, Any] = {
            "J_best": _fmt(res.best_J),
            "J_incumbent": _fmt(j_incumbent),
            "J_B1": _fmt(res.seed_J.get("B1")),
            "J_B2": _fmt(res.seed_J.get("B2")),
            "accepted": accepted,
            "evaluations": res.evaluations,
            "iterations": res.iterations,
            "wall_ms": res.wall_ms,
            "changed_task_positions": changed_task_positions,
            "changed_release_positions": changed_release_positions,
            "trigger": trigger,
            "time_s": round(sim.time_s, 3),
        }
        self.last_plan_summary = summary
        sim.log_decision("plan", summary)
        return summary

    def on_tick(self, sim: WarehouseSimulator, now_s: float) -> None:
        if self.defer_planning:
            return
        trigger = self.replan_trigger(sim, now_s)
        if trigger is None:
            return
        res = self.compute_plan(sim)
        self.apply_plan(sim, res, trigger)

    def prioritize_tasks(
        self,
        sim: WarehouseSimulator,
        zone_id: str,
        queued_tasks: list[SimTask],
    ) -> list[SimTask]:
        if not self.search_prep or not self._prep_rank or len(queued_tasks) <= 1:
            ordered = list(queued_tasks)
        else:
            rank = self._prep_rank
            default = len(rank)
            ordered = sorted(queued_tasks, key=lambda t: rank.get(t.id, default))
        return apply_starvation_guard(
            sim, ordered, guard_s=self.effective_starvation_guard_s(sim)
        )

    def prioritize_releases(
        self,
        sim: WarehouseSimulator,
        ready_carriers: list[SimCarrier],
    ) -> list[SimCarrier]:
        if not self._release_rank or len(ready_carriers) <= 1:
            ordered = list(ready_carriers)
        else:
            rank = self._release_rank
            default = len(rank)
            ordered = sorted(ready_carriers, key=lambda c: rank.get(c.item_id, default))
        return apply_starvation_guard(
            sim, ordered, guard_s=self.effective_starvation_guard_s(sim)
        )


class B3ReleaseGwoPolicy(PlannedGwoPolicy):
    """B3: GWO optimizing conveyor-release priorities only with FIFO preparation."""

    name: str = "B3"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.pop("search_prep", None)
        kwargs.pop("name", None)
        super().__init__(search_prep=False, name="B3", **kwargs)


class P1IntegratedGwoPolicy(PlannedGwoPolicy):
    """P1: Integrated GWO optimizing preparation and conveyor-release priorities jointly."""

    name: str = "P1"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.pop("search_prep", None)
        kwargs.pop("name", None)
        super().__init__(search_prep=True, name="P1", **kwargs)


class P1GuardedGwoPolicy(PlannedGwoPolicy):
    """P1g: Integrated GWO with a 300 s starvation guard by default."""

    name: str = "P1g"
    default_starvation_guard_s: float | None = 300.0

    def __init__(self, **kwargs: Any) -> None:
        kwargs.pop("search_prep", None)
        kwargs.pop("name", None)
        super().__init__(search_prep=True, name="P1g", **kwargs)
