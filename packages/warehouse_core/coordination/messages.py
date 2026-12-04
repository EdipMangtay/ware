"""Typed observation, plan, and execution-feedback messages for hierarchical coordination.

Logical flow (Project Proposal Table 2):
    Zone Agents -> Global State Aggregation -> Global Coordinator
    -> Selected Decision Policy -> Schedule Builder -> Physical Validation
    -> Approved Plan -> Zone Agents & Shared Resources -> Execution -> State Feedback

All observation messages contain ONLY observable state at a consistent simulation
instant (tick, time_s). Private future arrivals, future interruptions, and hidden
realized pick durations are strictly excluded.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class RobotObservation:
    robot_id: str
    zone_id: str
    lane: int
    distance_m: float
    position: tuple[float, float, float]
    state: str
    eligible: bool
    battery_suitable: bool
    jobs_since_charge: int
    battery_tasks_limit: int
    charging: bool
    failed: bool
    failed_until_s: float | None
    active_task_id: str | None
    expected_available_s: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ZoneObservation:
    zone_id: str
    observation_revision: int
    time_s: float
    tick: int
    entry_m: float
    pick_distance_m: float
    robot_ids: tuple[str, ...]
    robots: tuple[RobotObservation, ...]
    eligible_robots: int
    active_tasks: tuple[str, ...]
    queued_tasks: tuple[str, ...]
    prepared_items: tuple[str, ...]
    estimated_preparation_times: dict[str, float]
    local_buffer_capacity: int
    actual_buffer_occupancy: int
    reserved_buffer_capacity: int
    failed_resources: tuple[str, ...]
    local_workload: int
    deferred_tasks: tuple[dict[str, str], ...]
    local_constraints: dict[str, Any]

    def to_snapshot_dict(self) -> dict[str, Any]:
        """Backward-compatible ZoneSnapshot representation for wire contract v2.0."""
        return dict(
            id=self.zone_id,
            queued=len(self.queued_tasks),
            local_claims=self.reserved_buffer_capacity,
            buffer_occupancy=self.actual_buffer_occupancy,
            buffer_slots=self.local_buffer_capacity,
            robot_ids=list(self.robot_ids),
            eligible_robots=self.eligible_robots,
            ready_estimates=dict(self.estimated_preparation_times),
        )

    def to_dict(self) -> dict[str, Any]:
        return dict(
            zone_id=self.zone_id,
            observation_revision=self.observation_revision,
            time_s=self.time_s,
            tick=self.tick,
            entry_m=self.entry_m,
            pick_distance_m=self.pick_distance_m,
            robot_ids=list(self.robot_ids),
            robots=[r.to_dict() for r in self.robots],
            eligible_robots=self.eligible_robots,
            active_tasks=list(self.active_tasks),
            queued_tasks=list(self.queued_tasks),
            prepared_items=list(self.prepared_items),
            estimated_preparation_times=dict(self.estimated_preparation_times),
            local_buffer_capacity=self.local_buffer_capacity,
            actual_buffer_occupancy=self.actual_buffer_occupancy,
            reserved_buffer_capacity=self.reserved_buffer_capacity,
            failed_resources=list(self.failed_resources),
            local_workload=self.local_workload,
            deferred_tasks=[dict(d) for d in self.deferred_tasks],
            local_constraints=dict(self.local_constraints),
        )


@dataclass(frozen=True)
class ZoneExecutionFeedback:
    zone_id: str
    time_s: float
    tick: int
    plan_version: int | None
    accepted_tasks: tuple[dict[str, Any], ...]
    deferred_tasks: tuple[dict[str, Any], ...]
    charging_started: tuple[str, ...]
    active_interruptions: tuple[str, ...]
    completed_ready_tasks: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return dict(
            zone_id=self.zone_id,
            time_s=self.time_s,
            tick=self.tick,
            plan_version=self.plan_version,
            accepted_tasks=[dict(x) for x in self.accepted_tasks],
            deferred_tasks=[dict(x) for x in self.deferred_tasks],
            charging_started=list(self.charging_started),
            active_interruptions=list(self.active_interruptions),
            completed_ready_tasks=list(self.completed_ready_tasks),
        )


@dataclass(frozen=True)
class GlobalObservation:
    observation_revision: int
    time_s: float
    tick: int
    plan_version: int
    zone_observations: dict[str, ZoneObservation]
    known_orders: tuple[dict[str, Any], ...]
    missing_components: dict[str, tuple[str, ...]]
    item_locations: dict[str, str]
    conveyor_state: dict[str, Any]
    carrier_positions: tuple[dict[str, Any], ...]
    merge_availability: dict[str, dict[str, Any]]
    active_reservations: tuple[dict[str, Any], ...]
    consolidation_state: dict[str, Any]
    packing_stations: tuple[dict[str, Any], ...]
    packing_queue: tuple[str, ...]
    active_interruptions: dict[str, Any]
    preserved_commitments: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return dict(
            observation_revision=self.observation_revision,
            time_s=self.time_s,
            tick=self.tick,
            plan_version=self.plan_version,
            zone_observations={zid: z.to_dict() for zid, z in self.zone_observations.items()},
            known_orders=[dict(o) for o in self.known_orders],
            missing_components={oid: list(items) for oid, items in self.missing_components.items()},
            item_locations=dict(self.item_locations),
            conveyor_state=dict(self.conveyor_state),
            carrier_positions=[dict(c) for c in self.carrier_positions],
            merge_availability={zid: dict(m) for zid, m in self.merge_availability.items()},
            active_reservations=[dict(r) for r in self.active_reservations],
            consolidation_state=dict(self.consolidation_state),
            packing_stations=[dict(p) for p in self.packing_stations],
            packing_queue=list(self.packing_queue),
            active_interruptions=dict(self.active_interruptions),
            preserved_commitments=[dict(p) for p in self.preserved_commitments],
        )


@dataclass(frozen=True)
class CoordinatorCycleRecord:
    cycle_id: int
    time_s: float
    tick: int
    observation_revision: int
    plan_version: int
    previous_plan_version: int
    policy: str
    policy_code: str
    interruption_mode: str
    trigger: str
    triggers: tuple[str, ...]
    replanned: bool
    response_type: str
    decision_id: str | None
    input_zone_ids: tuple[str, ...]
    approved_preparation_order: tuple[str, ...]
    approved_conveyor_order: tuple[str, ...]
    admitted_orders: tuple[str, ...]
    candidate_evaluations: int
    predicted_objective_s: float | None
    compute_ms: float
    reservation_revisions_cumulative: int
    preserved_commitments_count: int
    invalidated_reservations_count: int
    active_constraints: dict[str, Any]
    zone_feedback: dict[str, ZoneExecutionFeedback]

    def to_dict(self) -> dict[str, Any]:
        return dict(
            cycle_id=self.cycle_id,
            time_s=self.time_s,
            tick=self.tick,
            observation_revision=self.observation_revision,
            plan_version=self.plan_version,
            previous_plan_version=self.previous_plan_version,
            policy=self.policy,
            policy_code=self.policy_code,
            interruption_mode=self.interruption_mode,
            trigger=self.trigger,
            triggers=list(self.triggers),
            replanned=self.replanned,
            response_type=self.response_type,
            decision_id=self.decision_id,
            input_zone_ids=list(self.input_zone_ids),
            approved_preparation_order=list(self.approved_preparation_order),
            approved_conveyor_order=list(self.approved_conveyor_order),
            admitted_orders=list(self.admitted_orders),
            candidate_evaluations=self.candidate_evaluations,
            predicted_objective_s=self.predicted_objective_s,
            compute_ms=round(self.compute_ms, 3),
            reservation_revisions_cumulative=self.reservation_revisions_cumulative,
            preserved_commitments_count=self.preserved_commitments_count,
            invalidated_reservations_count=self.invalidated_reservations_count,
            active_constraints=dict(self.active_constraints),
            zone_feedback={zid: fb.to_dict() for zid, fb in self.zone_feedback.items()},
        )
