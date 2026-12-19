"""B2 Order-Oriented ("last missing item first") decision policy."""
from __future__ import annotations

from typing import TYPE_CHECKING

from policies.base import DecisionPolicy, apply_starvation_guard

if TYPE_CHECKING:
    from engine import SimCarrier, SimTask, WarehouseSimulator

_DONE_OR_IN_TRANSIT_LOCATIONS = ("ON_BELT", "CONSOLIDATION", "PACKAGE")


def _remaining_items(sim: WarehouseSimulator, order_id: str) -> int:
    """Count items of ``order_id`` not yet on the belt, in consolidation/packing, or consumed."""
    order = sim.orders[order_id]
    return sum(
        1
        for iid in order.item_ids
        if sim.items[iid].location not in _DONE_OR_IN_TRANSIT_LOCATIONS
    )


class OrderOrientedPolicy(DecisionPolicy):
    """B2: Prioritize orders with the fewest remaining items, then due time, then arrival."""

    name: str = "B2"

    def prioritize_tasks(
        self,
        sim: WarehouseSimulator,
        zone_id: str,
        queued_tasks: list[SimTask],
    ) -> list[SimTask]:
        ordered = sorted(
            queued_tasks,
            key=lambda t: (
                _remaining_items(sim, t.order_id),
                sim.orders[t.order_id].due_s,
                sim.orders[t.order_id].arrival_s,
                t.id,
            ),
        )
        return apply_starvation_guard(
            sim, ordered, guard_s=self.effective_starvation_guard_s(sim)
        )

    def prioritize_releases(
        self,
        sim: WarehouseSimulator,
        ready_carriers: list[SimCarrier],
    ) -> list[SimCarrier]:
        ordered = sorted(
            ready_carriers,
            key=lambda c: (
                _remaining_items(sim, c.order_id),
                sim.orders[c.order_id].due_s,
                sim.orders[c.order_id].arrival_s,
                c.id,
            ),
        )
        return apply_starvation_guard(
            sim, ordered, guard_s=self.effective_starvation_guard_s(sim)
        )


class B2GuardedPolicy(OrderOrientedPolicy):
    """B2g: Order-oriented policy with a 300 s starvation guard by default."""

    name: str = "B2g"
    default_starvation_guard_s: float | None = 300.0
