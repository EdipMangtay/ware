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
        self.plan_version: int = 0
        self.current_reservations: list[dict[str, Any]] = []

    @staticmethod
    def _disruption_signature(
        sim: WarehouseSimulator, now_s: float
    ) -> tuple[bool, tuple[str, ...], tuple[str, ...]]:
        failed_robots = tuple(
            sorted(
                r.id
                for r in sim.robots.values()
                if r.state == "FAILED" and (r.failed_until_s is None or now_s < r.failed_until_s)
            )
        )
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
            self.current_reservations = [dict(r) for r in res.best_plan.reservations]
            self.plan_version += 1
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
            "plan_version": self.plan_version,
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


class P1RepairGwoPolicy(PlannedGwoPolicy):
    """P1r: H3 repair baseline — same GWO as P1, but repairs incumbent on disruptions instead of re-planning.

    On disruption start or end:
      - Never triggers GWO; instead runs ``repair_plan()`` which keeps the incumbent sequences
        and shifts tasks/carriers whose resource is currently unavailable behind available ones,
        preserving relative order within each partition.
      - Logs a ``decision_log`` entry of kind ``"repair"`` with
        ``{moved_tasks, moved_releases, changed_task_positions, changed_release_positions, trigger}``.
      - Suspends periodic / event-driven GWO re-planning while any disruption is active and for
        ``replan_interval_s`` after a disruption ends so the repaired plan executes during recovery.
    """

    name: str = "P1r"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.pop("search_prep", None)
        kwargs.pop("name", None)
        super().__init__(search_prep=True, name="P1r", **kwargs)
        self._last_disruption_end_s: float | None = None

    @staticmethod
    def _is_disruption_active(
        sig: tuple[bool, tuple[str, ...], tuple[str, ...]]
    ) -> bool:
        belt_stopped, failed_robots, failed_packers = sig
        return bool(belt_stopped or failed_robots or failed_packers)

    def _in_recovery_suspension(
        self,
        sig: tuple[bool, tuple[str, ...], tuple[str, ...]],
        now_s: float,
    ) -> bool:
        if self._is_disruption_active(sig):
            return True
        if (
            self._last_disruption_end_s is not None
            and (now_s - self._last_disruption_end_s) < self.replan_interval_s - 1e-9
        ):
            return True
        return False

    def repair_plan(self, sim: WarehouseSimulator, trigger: str = "disruption") -> dict[str, Any]:
        """Shift tasks/carriers whose resource is unavailable behind available ones, keeping order."""
        now_s = sim.time_s
        open_orders = {o.id: o for o in sim.orders.values() if o.status != "COMPLETED"}

        # Identify zones where ALL robots are currently FAILED
        all_failed_zones: set[str] = set()
        for zid in ("Z1", "Z2", "Z3", "Z4"):
            z_robots = [r for r in sim.robots.values() if r.zone_id == zid]
            if z_robots and all(
                r.state == "FAILED" and (r.failed_until_s is None or now_s < r.failed_until_s)
                for r in z_robots
            ):
                all_failed_zones.add(zid)

        # Identify failed packing stations
        failed_packers = {
            p.id
            for p in sim.packing
            if p.failed_until_s is not None and now_s < p.failed_until_s
        }
        all_packers_failed = bool(sim.packing) and len(failed_packers) == len(sim.packing)

        def order_needs_failed_packer(order_id: str) -> bool:
            if all_packers_failed:
                return True
            order = sim.orders.get(order_id)
            return bool(order and order.packing_station_id in failed_packers)

        # Build current ordered active queued tasks (incumbent order, FIFO fallback for new arrivals)
        queued_tasks = [
            t
            for t in sim.tasks.values()
            if t.order_id in open_orders and t.status == "QUEUED"
        ]
        prep_default = len(self._prep_rank)
        old_prep_tasks = sorted(
            queued_tasks, key=lambda t: self._prep_rank.get(t.id, prep_default)
        )
        old_prep = [t.id for t in old_prep_tasks]

        avail_tasks: list[str] = []
        unavail_tasks: list[str] = []
        unavail_task_set: set[str] = set()
        for t in old_prep_tasks:
            if t.zone_id in all_failed_zones or order_needs_failed_packer(t.order_id):
                unavail_tasks.append(t.id)
                unavail_task_set.add(t.id)
            else:
                avail_tasks.append(t.id)
        repaired_prep = avail_tasks + unavail_tasks

        # Build current ordered active not-yet-on-belt items (incumbent order, FIFO fallback)
        ready_items = [
            c.item_id
            for c in sim.carriers.values()
            if c.order_id in open_orders and c.state == "READY"
        ]
        ready_set = set(ready_items)
        other_items = [
            it.id
            for it in sim.items.values()
            if it.order_id in open_orders
            and it.id not in ready_set
            and it.location not in ("ON_BELT", "CONSOLIDATION", "PACKAGE")
        ]
        active_items = ready_items + other_items
        rel_default = len(self._release_rank)
        old_rel = sorted(active_items, key=lambda iid: self._release_rank.get(iid, rel_default))

        avail_items: list[str] = []
        unavail_items: list[str] = []
        unavail_item_set: set[str] = set()
        belt_stopped = sim.belt_stopped
        for iid in old_rel:
            item = sim.items[iid]
            if belt_stopped or order_needs_failed_packer(item.order_id):
                unavail_items.append(iid)
                unavail_item_set.add(iid)
            else:
                avail_items.append(iid)
        repaired_rel = avail_items + unavail_items

        # Count how many unavailable elements actually shifted behind at least one available element
        last_avail_t = max(
            (idx for idx, tid in enumerate(old_prep) if tid not in unavail_task_set),
            default=-1,
        )
        moved_tasks = sum(
            1 for idx, tid in enumerate(old_prep) if tid in unavail_task_set and idx < last_avail_t
        )
        last_avail_r = max(
            (idx for idx, iid in enumerate(old_rel) if iid not in unavail_item_set),
            default=-1,
        )
        moved_releases = sum(
            1 for idx, iid in enumerate(old_rel) if iid in unavail_item_set and idx < last_avail_r
        )

        changed_task_positions = sum(1 for a, b in zip(old_prep, repaired_prep) if a != b)
        changed_release_positions = sum(1 for a, b in zip(old_rel, repaired_rel) if a != b)

        self.current_prep = repaired_prep
        self._prep_rank = {tid: idx for idx, tid in enumerate(self.current_prep)}
        self.current_release = repaired_rel
        self._release_rank = {iid: idx for idx, iid in enumerate(self.current_release)}
        self.plan_version += 1
        self.has_plan = True

        details: dict[str, Any] = {
            "moved_tasks": moved_tasks,
            "moved_releases": moved_releases,
            "changed_task_positions": changed_task_positions,
            "changed_release_positions": changed_release_positions,
            "trigger": trigger,
            "plan_version": self.plan_version,
            "time_s": round(now_s, 3),
        }
        sim.log_decision("repair", details)
        return details

    def _handle_disruption_transition(self, sim: WarehouseSimulator, now_s: float) -> bool:
        """Detect disruption start/end transitions and run repair_plan instead of GWO."""
        sig = self._disruption_signature(sim, now_s)
        prev = self.last_disruption_sig
        active = self._is_disruption_active(sig)

        if prev is None:
            if not active:
                return False
            self.repair_plan(sim, trigger="disruption_start")
            self.last_disruption_sig = sig
            self.last_order_count = len(sim.orders)
            return True

        if sig == prev:
            return False

        # Detect whether any disruption ended (belt resumed, robot recovered, or packer recovered)
        prev_belt, prev_robots, prev_packers = prev
        cur_belt, cur_robots, cur_packers = sig
        ended_any = (
            (prev_belt and not cur_belt)
            or bool(set(prev_robots) - set(cur_robots))
            or bool(set(prev_packers) - set(cur_packers))
        )
        started_any = (
            (not prev_belt and cur_belt)
            or bool(set(cur_robots) - set(prev_robots))
            or bool(set(cur_packers) - set(prev_packers))
        )
        if ended_any:
            self._last_disruption_end_s = now_s

        if started_any and not ended_any:
            trigger = "disruption_start"
        elif ended_any and not started_any:
            trigger = "disruption_end"
        else:
            trigger = "disruption_change"

        self.repair_plan(sim, trigger=trigger)
        self.last_disruption_sig = sig
        self.last_order_count = len(sim.orders)
        return True

    def replan_trigger(self, sim: WarehouseSimulator, now_s: float) -> str | None:
        """Return GWO trigger if due, NEVER on disruptions and suspended during recovery."""
        has_open = any(o.status != "COMPLETED" for o in sim.orders.values())
        if not has_open:
            return None

        sig = self._disruption_signature(sim, now_s)
        if self._in_recovery_suspension(sig, now_s):
            return None

        if self.last_plan_time_s is None:
            return "initial"
        if (len(sim.orders) - self.last_order_count) >= 3:
            return "new_orders"
        if (now_s - self.last_plan_time_s) >= self.replan_interval_s - 1e-9:
            return "periodic"
        return None

    def on_tick(self, sim: WarehouseSimulator, now_s: float) -> None:
        # Always run fast repair synchronously on disruption transitions (never calls GWO)
        if self._handle_disruption_transition(sim, now_s):
            return
        if self.defer_planning:
            return
        trigger = self.replan_trigger(sim, now_s)
        if trigger is None:
            return
        res = self.compute_plan(sim)
        self.apply_plan(sim, res, trigger)
