"""Abstract interface for WareTwin decision policies.

A policy only orders candidate tasks (preparation) and ready carriers (belt release).
Physical feasibility checks (zone buffer capacity, safe belt headway, whole-order
consolidation admission, and complete-order packing) always remain inside the engine.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from engine import SimCarrier, SimTask, WarehouseSimulator

_CandidateT = TypeVar("_CandidateT", "SimTask", "SimCarrier")


def apply_starvation_guard(
    sim: WarehouseSimulator,
    candidates: list[_CandidateT],
    *,
    guard_s: float | None = None,
) -> list[_CandidateT]:
    """Promote tasks/carriers whose order age reaches ``starvation_guard_s`` ahead of all others.

    Starving candidates are ordered oldest-first by ``(order.arrival_s, order.id)``,
    preserving the policy's relative ordering among ties and among non-starving items.
    When the effective guard threshold is ``None``, ``candidates`` is returned unchanged.
    """
    threshold = guard_s if guard_s is not None else sim.cfg.starvation_guard_s
    if threshold is None or len(candidates) <= 1:
        return candidates

    now_s = sim.time_s
    starving: list[tuple[float, str, int, _CandidateT]] = []
    normal: list[_CandidateT] = []
    for idx, cand in enumerate(candidates):
        order = sim.orders[cand.order_id]
        if (now_s - order.arrival_s) >= threshold - 1e-9:
            starving.append((order.arrival_s, order.id, idx, cand))
        else:
            normal.append(cand)

    if not starving:
        return candidates

    starving.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [entry[3] for entry in starving] + normal


class DecisionPolicy(ABC):
    """Base class for all preparation and conveyor-release ordering policies."""

    name: str = "base"
    default_starvation_guard_s: float | None = None

    def effective_starvation_guard_s(self, sim: WarehouseSimulator) -> float | None:
        """Return active starvation-guard threshold (config overrides policy default)."""
        if sim.cfg.starvation_guard_s is not None:
            return sim.cfg.starvation_guard_s
        return self.default_starvation_guard_s

    def on_tick(self, sim: WarehouseSimulator, now_s: float) -> None:
        """Optional hook called once per simulation tick before robot stepping."""
        return None

    @abstractmethod
    def prioritize_tasks(
        self,
        sim: WarehouseSimulator,
        zone_id: str,
        queued_tasks: list[SimTask],
    ) -> list[SimTask]:
        """Return queued tasks for ``zone_id`` ordered by dispatch priority."""

    @abstractmethod
    def prioritize_releases(
        self,
        sim: WarehouseSimulator,
        ready_carriers: list[SimCarrier],
    ) -> list[SimCarrier]:
        """Return READY carriers ordered by conveyor-release priority."""
