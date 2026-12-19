"""Sequence-based decision policy driven by explicit task and item priority lists."""
from __future__ import annotations

from typing import TYPE_CHECKING

from policies.base import DecisionPolicy, apply_starvation_guard

if TYPE_CHECKING:
    from engine import SimCarrier, SimTask, WarehouseSimulator


class SequencePolicy(DecisionPolicy):
    """Order queued tasks and READY carriers according to explicit priority sequences."""

    name: str = "SEQUENCE"

    def __init__(self, prep_priority: list[str], release_priority: list[str]) -> None:
        self.prep_priority: list[str] = list(prep_priority)
        self.release_priority: list[str] = list(release_priority)
        self._prep_rank: dict[str, int] = {tid: idx for idx, tid in enumerate(self.prep_priority)}
        self._release_rank: dict[str, int] = {iid: idx for idx, iid in enumerate(self.release_priority)}
        self._prep_default: int = len(self._prep_rank)
        self._release_default: int = len(self._release_rank)

    def prioritize_tasks(
        self,
        sim: WarehouseSimulator,
        zone_id: str,
        queued_tasks: list[SimTask],
    ) -> list[SimTask]:
        if not self._prep_rank or len(queued_tasks) <= 1:
            ordered = list(queued_tasks)
        else:
            rank = self._prep_rank
            default = self._prep_default
            # Python's Timsort is stable, so tasks absent from prep_priority preserve creation order
            ordered = sorted(queued_tasks, key=lambda t: rank.get(t.id, default))
        return apply_starvation_guard(sim, ordered)

    def prioritize_releases(
        self,
        sim: WarehouseSimulator,
        ready_carriers: list[SimCarrier],
    ) -> list[SimCarrier]:
        if not self._release_rank or len(ready_carriers) <= 1:
            ordered = list(ready_carriers)
        else:
            rank = self._release_rank
            default = self._release_default
            # Stable sort appends items absent from release_priority in carrier creation order
            ordered = sorted(ready_carriers, key=lambda c: rank.get(c.item_id, default))
        return apply_starvation_guard(sim, ordered)
