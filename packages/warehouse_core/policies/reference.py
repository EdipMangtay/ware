from warehouse_core.domain.models import State, is_item_arrived
from warehouse_core.optimization.representation import Priorities


def fifo(state: State, now: float) -> Priorities:
    """B1 (FIFO): rank non-delivered tasks by order arrival time with stable ID tie-breaking."""
    del now
    ids = tuple(
        sorted(
            (t.id for t in state.tasks.values() if t.status != "DELIVERED"),
            key=lambda tid: (
                state.orders[state.tasks[tid].order_id].arrival_s,
                state.tasks[tid].order_id,
                tid,
            ),
        )
    )
    return Priorities(ids, ids)


def order_aware(state: State, now: float) -> Priorities:
    """B2 (Order-Oriented Heuristic): prioritize the last missing component of an order;
    resolve ties by target completion time (due_s), arrival order (arrival_s), then stable ID."""
    del now
    missing = {
        o.id: sum(not is_item_arrived(state.items[i].location) for i in o.item_ids)
        for o in state.orders.values()
    }
    eligible = (t.id for t in state.tasks.values() if t.status != "DELIVERED")
    ids = tuple(
        sorted(
            eligible,
            key=lambda tid: (
                missing[state.tasks[tid].order_id] != 1,
                state.orders[state.tasks[tid].order_id].due_s,
                state.orders[state.tasks[tid].order_id].arrival_s,
                state.tasks[tid].order_id,
                tid,
            ),
        )
    )
    return Priorities(ids, ids)

