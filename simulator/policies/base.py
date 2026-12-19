"""Abstract interface for WareTwin decision policies.

A policy only orders candidate tasks (preparation) and ready carriers (belt release).
Physical feasibility checks (zone buffer capacity, safe belt headway, whole-order
consolidation admission, and complete-order packing) always remain inside the engine.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine import SimCarrier, SimTask, WarehouseSimulator


class DecisionPolicy(ABC):
    """Base class for all preparation and conveyor-release ordering policies."""

    name: str = "base"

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
