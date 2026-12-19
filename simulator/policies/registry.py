"""Policy registry and factory."""
from __future__ import annotations

from typing import Any

from policies.base import DecisionPolicy
from policies.fifo import FifoPolicy
from policies.order_oriented import OrderOrientedPolicy

POLICIES: dict[str, type[DecisionPolicy]] = {
    "B1": FifoPolicy,
    "B2": OrderOrientedPolicy,
}


def make_policy(name: str, **kwargs: Any) -> DecisionPolicy:
    """Instantiate a registered decision policy by name."""
    cls = POLICIES.get(name)
    if cls is None:
        available = ", ".join(POLICIES.keys())
        raise ValueError(f"Unknown policy '{name}'. Available policies: {available}")
    return cls(**kwargs)
