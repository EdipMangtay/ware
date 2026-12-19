"""B1 FIFO baseline decision policy."""
from __future__ import annotations

from typing import TYPE_CHECKING

from policies.base import DecisionPolicy, apply_starvation_guard

if TYPE_CHECKING:
    from engine import SimCarrier, SimTask, WarehouseSimulator


class FifoPolicy(DecisionPolicy):
    """B1: First-In, First-Out ordering for both pick tasks and belt releases."""

    name: str = "B1"

    def prioritize_tasks(
        self,
        sim: WarehouseSimulator,
        zone_id: str,
        queued_tasks: list[SimTask],
    ) -> list[SimTask]:
        return apply_starvation_guard(
            sim, list(queued_tasks), guard_s=self.effective_starvation_guard_s(sim)
        )

    def prioritize_releases(
        self,
        sim: WarehouseSimulator,
        ready_carriers: list[SimCarrier],
    ) -> list[SimCarrier]:
        return apply_starvation_guard(
            sim, list(ready_carriers), guard_s=self.effective_starvation_guard_s(sim)
        )
