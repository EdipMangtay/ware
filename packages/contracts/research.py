from typing import Annotated, Literal, Union, Any
from pydantic import BaseModel, ConfigDict, Field

Policy = Literal["fifo", "order_aware", "gwo_conveyor", "local_search", "gwo_integrated"]
PolicyCode = Literal["B1", "B2", "B3", "B4", "P1"]
InterruptionMode = Literal["replanning", "simple_repair"]
PredictorName = Literal["physical", "historical"]
WarehouseProfile = Literal["benchmark_4zone", "large_warehouse_v1"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class PolicyDescriptor(StrictModel):
    id: Policy
    code: PolicyCode
    name: str
    short_name: str
    description: str
    preparation_scope: str
    conveyor_scope: str
    uses_search: bool
    modifies_preparation: bool
    modifies_conveyor: bool


class InterruptionModeDescriptor(StrictModel):
    id: InterruptionMode
    name: str
    short_name: str
    description: str


class CatalogResponse(StrictModel):
    schema_version: Literal["2.0"] = "2.0"
    policies: list[Policy]
    policy_details: list[PolicyDescriptor]
    interruption_modes: list[InterruptionMode]
    interruption_mode_details: list[InterruptionModeDescriptor]
    predictors: list[PredictorName] = Field(default_factory=lambda: ["physical", "historical"])
    scenarios: list[str]
    warehouse_profiles: list[dict[str, Any]] = Field(default_factory=list)


class ScheduledFault(StrictModel):
    kind: Literal["ROBOT_FAILURE", "BELT_STOP", "PACKING_FAILURE"]
    target: str | None = Field(default=None, max_length=80)
    at_s: float = Field(ge=0.0, le=3600.0)
    duration_s: float = Field(gt=0.0, le=600.0)


class StressConfig(StrictModel):
    """Explicit physical & demand scenario overrides (requires a new session)."""
    order_count: int | None = Field(default=None, ge=1, le=300)
    arrival_interval_s: float | None = Field(default=None, ge=0.5, le=120.0)
    multi_zone_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    zone_weights: list[float] | None = Field(default=None, min_length=4, max_length=4)
    robots_per_zone: int | None = Field(default=None, ge=1, le=16)
    buffer_slots_per_zone: int | None = Field(default=None, ge=1, le=16)
    consolidation_slots: int | None = Field(default=None, ge=4, le=120)
    packing_stations: int | None = Field(default=None, ge=1, le=8)
    charging_capacity: int | None = Field(default=None, ge=1, le=16)
    packing_s: float | None = Field(default=None, ge=1.0, le=60.0)
    belt_speed_mps: float | None = Field(default=None, ge=0.5, le=2.4)
    safe_gap_m: float | None = Field(default=None, ge=0.2, le=3.0)
    preparation_cv: float | None = Field(default=None, ge=0.0, le=0.8)
    scheduled_faults: list[ScheduledFault] | None = Field(default=None, max_length=20)


class CreateSession(StrictModel):
    warehouse_profile: WarehouseProfile | None = None
    scenario: str = Field(default="balanced", pattern=r"^[a-z_]+$")
    scenario_seed: int = 42
    algorithm_seed: int = 7
    policy: Policy = "fifo"
    interruption_mode: InterruptionMode = "replanning"
    predictor: PredictorName = "historical"
    search_budget: int = Field(default=12, ge=1, le=128)
    population_size: int | None = Field(default=None, ge=3, le=256)
    time_limit_ms: float | None = Field(default=None, gt=0, le=2000)
    planning_horizon_s: float | None = Field(default=None, gt=0, le=3600)
    replan_s: float | None = Field(default=None, gt=0, le=600)
    commitment_s: float | None = Field(default=None, ge=0, le=60)
    stress_config: StressConfig | None = None


class CreateArena(StrictModel):
    warehouse_profile: WarehouseProfile | None = None
    scenario: str = Field(default="multi_zone", pattern=r"^[a-z_]+$")
    scenario_seed: int = 1001
    algorithm_seed: int = 7
    interruption_mode: InterruptionMode = "replanning"
    include_simple_repair: bool = True
    predictor: PredictorName = "historical"
    search_budget: int = Field(default=12, ge=1, le=64)
    population_size: int | None = Field(default=4, ge=3, le=64)
    time_limit_ms: float | None = Field(default=None, gt=0, le=2000)
    stress_config: StressConfig | None = None


class SaveCaseRequest(StrictModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9 _-]+$")
    notes: str = Field(default="", max_length=500)


class BatchExperimentRequest(StrictModel):
    warehouse_profile: WarehouseProfile | None = None
    scenario: str = Field(default="multi_zone", pattern=r"^[a-z_]+$")
    policies: list[Policy] = Field(
        default_factory=lambda: ["fifo", "order_aware", "gwo_conveyor", "local_search", "gwo_integrated"],
        min_length=1,
        max_length=5,
    )
    seeds: int = Field(default=5, ge=2, le=30)
    seed_start: int = Field(default=3001, ge=1, le=100000)
    algorithm_seed: int = Field(default=7, ge=1, le=100000)
    search_budget: int = Field(default=12, ge=1, le=64)
    population_size: int | None = Field(default=4, ge=3, le=64)
    interruption_mode: InterruptionMode = "replanning"
    include_simple_repair_h3: bool = False
    predictor: PredictorName = "historical"
    stress_config: StressConfig | None = None
    case_id: str | None = Field(default=None, max_length=100)


class CommandBase(StrictModel):
    command_id: str = Field(min_length=1, max_length=80)


class Play(CommandBase):
    action: Literal["PLAY"]
    speed: float = Field(default=1, ge=0.25, le=20)


class Pause(CommandBase):
    action: Literal["PAUSE"]


class Step(CommandBase):
    action: Literal["STEP"]
    ticks: int = Field(default=1, ge=1, le=200)


class Reset(CommandBase):
    action: Literal["RESET"]


class SetPolicy(CommandBase):
    action: Literal["SET_POLICY"]
    policy: Policy
    interruption_mode: InterruptionMode | None = None


class Inject(CommandBase):
    action: Literal["INJECT"]
    kind: Literal["ROBOT_FAILURE", "BELT_STOP", "PACKING_FAILURE"]
    target: str | None = Field(default=None, max_length=80)
    duration_s: float = Field(default=20, gt=0, le=3600)


class AddOrder(CommandBase):
    action: Literal["ADD_ORDER"]
    order_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    zones: list[str] = Field(min_length=1, max_length=100)
    due_after_s: float = Field(default=120, gt=0, le=86400)


Command = Annotated[Union[Play, Pause, Step, Reset, SetPolicy, Inject, AddOrder], Field(discriminator="action")]


class Snapshot(StrictModel):
    schema_version: Literal["2.0"]
    tick: int
    time_s: float
    tick_s: float
    policy: Policy
    policy_code: PolicyCode
    interruption_mode: InterruptionMode = "replanning"
    predictor: PredictorName = "historical"
    search_budget: int = 12
    population_size: int | None = None
    time_limit_ms: float | None = None
    scenario: str
    scenario_seed: int
    algorithm_seed: int
    config: dict[str, Any]
    orders: list[dict[str, Any]]
    items: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    robots: list[dict[str, Any]]
    carriers: list[dict[str, Any]]
    packages: list[dict[str, Any]]
    packing: list[dict[str, Any]]
    zones: list[dict[str, Any]]
    belt: dict[str, Any]
    consolidation: dict[str, Any]
    reservations: list[dict[str, Any]]
    schedule: dict[str, Any] | None = None
    plan_timeline: list[dict[str, Any]] = Field(default_factory=list)
    reservation_timeline: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]]
    decisions: list[dict[str, Any]]
    metrics: dict[str, Any]
    finished: bool
    topology: dict[str, Any] | None = None


class SessionFrame(StrictModel):
    type: Literal["SNAPSHOT"] = "SNAPSHOT"
    session_id: str
    revision: int
    generation: int
    paused: bool
    speed: float
    error: str | None
    state: Snapshot

