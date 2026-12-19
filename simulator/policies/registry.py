"""Policy registry and factory."""
from __future__ import annotations

from typing import Any

from policies.base import DecisionPolicy
from policies.fifo import FifoPolicy
from policies.order_oriented import B2GuardedPolicy, OrderOrientedPolicy
from policies.planned import (
    B3ReleaseGwoPolicy,
    P1GuardedGwoPolicy,
    P1IntegratedGwoPolicy,
    P1RepairGwoPolicy,
)

POLICIES: dict[str, type[DecisionPolicy]] = {
    "B1": FifoPolicy,
    "B2": OrderOrientedPolicy,
    "B2g": B2GuardedPolicy,
    "B3": B3ReleaseGwoPolicy,
    "P1": P1IntegratedGwoPolicy,
    "P1g": P1GuardedGwoPolicy,
    "P1r": P1RepairGwoPolicy,
}


def make_policy(name: str, **kwargs: Any) -> DecisionPolicy:
    """Instantiate a registered decision policy by name."""
    cls = POLICIES.get(name)
    if cls is None:
        available = ", ".join(POLICIES.keys())
        raise ValueError(f"Unknown policy '{name}'. Available policies: {available}")
    return cls(**kwargs)
