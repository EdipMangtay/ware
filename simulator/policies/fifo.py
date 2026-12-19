"""B1 FIFO baseline decision policy."""
from __future__ import annotations

from typing import TYPE_CHECKING

from policies.base import DecisionPolicy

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
        return list(queued_tasks)

    def prioritize_releases(
        self,
        sim: WarehouseSimulator,
        ready_carriers: list[SimCarrier],
    ) -> list[SimCarrier]:
        return list(ready_carriers)
