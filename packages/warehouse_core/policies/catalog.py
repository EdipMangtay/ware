from __future__ import annotations
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class PolicySpec:
    """Canonical metadata for each experimental decision policy (Proposal Table 3)."""

    id: str
    code: str
    name: str
    short_name: str
    description: str
    preparation_scope: str
    conveyor_scope: str
    uses_search: bool
    modifies_preparation: bool
    modifies_conveyor: bool

    def to_dict(self) -> dict:
        return asdict(self)


POLICY_SPECS: tuple[PolicySpec, ...] = (
    PolicySpec(
        id="fifo",
        code="B1",
        name="B1 — FIFO",
        short_name="FIFO",
        description=(
            "Selects eligible preparation and conveyor tasks by order arrival time "
            "with stable ID tie-breaking via the shared ScheduleBuilder."
        ),
        preparation_scope="fifo",
        conveyor_scope="fifo",
        uses_search=False,
        modifies_preparation=False,
        modifies_conveyor=False,
    ),
    PolicySpec(
        id="order_aware",
        code="B2",
        name="B2 — Order-Oriented Heuristic",
        short_name="Order-Oriented",
        description=(
            "Prioritizes the last missing component of an order; resolves ties by "
            "target completion time (due_s), arrival order, then stable ID via the shared ScheduleBuilder."
        ),
        preparation_scope="order_aware",
        conveyor_scope="order_aware",
        uses_search=False,
        modifies_preparation=False,
        modifies_conveyor=False,
    ),
    PolicySpec(
        id="gwo_conveyor",
        code="B3",
        name="B3 — GWO with Fixed Preparation",
        short_name="GWO Conveyor-Only",
        description=(
            "Keeps FIFO preparation priorities fixed and optimizes only conveyor-entry priorities "
            "using Grey Wolf Optimizer over one continuous random-key sequence via the shared ScheduleBuilder."
        ),
        preparation_scope="fifo_fixed",
        conveyor_scope="gwo_random_keys",
        uses_search=True,
        modifies_preparation=False,
        modifies_conveyor=True,
    ),
    PolicySpec(
        id="local_search",
        code="B4",
        name="B4 — Integrated Local Search",
        short_name="Integrated Local Search",
        description=(
            "Jointly optimizes preparation and conveyor-entry priorities through relocation, "
            "insertion, and swap neighborhoods on the common Priorities representation via the shared ScheduleBuilder."
        ),
        preparation_scope="local_search",
        conveyor_scope="local_search",
        uses_search=True,
        modifies_preparation=True,
        modifies_conveyor=True,
    ),
    PolicySpec(
        id="gwo_integrated",
        code="P1",
        name="P1 — Integrated GWO",
        short_name="Integrated GWO",
        description=(
            "Jointly optimizes preparation and conveyor-entry priorities using Grey Wolf Optimizer "
            "over two continuous random-key sequences via the shared ScheduleBuilder."
        ),
        preparation_scope="gwo_random_keys",
        conveyor_scope="gwo_random_keys",
        uses_search=True,
        modifies_preparation=True,
        modifies_conveyor=True,
    ),
)

POLICIES: tuple[str, ...] = tuple(spec.id for spec in POLICY_SPECS)
POLICY_CODES: tuple[str, ...] = tuple(spec.code for spec in POLICY_SPECS)
POLICY_BY_ID: dict[str, PolicySpec] = {spec.id: spec for spec in POLICY_SPECS}
POLICY_BY_CODE: dict[str, PolicySpec] = {spec.code: spec for spec in POLICY_SPECS}


@dataclass(frozen=True)
class InterruptionModeSpec:
    """Canonical metadata for Hypothesis H3 interruption management modes."""

    id: str
    name: str
    short_name: str
    description: str

    def to_dict(self) -> dict:
        return asdict(self)


INTERRUPTION_MODE_SPECS: tuple[InterruptionModeSpec, ...] = (
    InterruptionModeSpec(
        id="replanning",
        name="Full State-Preserving Replanning",
        short_name="Replanning",
        description=(
            "Preserves physical state and valid near-term commitments while rerunning "
            "rolling-horizon optimization and integrated scheduling upon interruptions and delays."
        ),
    ),
    InterruptionModeSpec(
        id="simple_repair",
        name="Simple Reservation-Shift Repair (H3 Baseline)",
        short_name="Simple Repair",
        description=(
            "Keeps ordinary planning identical outside interruptions, but responds to interruptions "
            "and delays by preserving valid decisions and shifting only invalid reservations to the "
            "earliest physically feasible opportunities without rerunning joint optimization."
        ),
    ),
)

INTERRUPTION_MODES: tuple[str, ...] = tuple(spec.id for spec in INTERRUPTION_MODE_SPECS)
INTERRUPTION_MODE_BY_ID: dict[str, InterruptionModeSpec] = {spec.id: spec for spec in INTERRUPTION_MODE_SPECS}


def get_policy_spec(policy_id: str) -> PolicySpec:
    spec = POLICY_BY_ID.get(policy_id)
    if spec is None:
        raise ValueError(f"unknown policy: {policy_id!r}")
    return spec


def get_interruption_mode_spec(mode_id: str) -> InterruptionModeSpec:
    spec = INTERRUPTION_MODE_BY_ID.get(mode_id)
    if spec is None:
        raise ValueError(f"unknown interruption_mode: {mode_id!r}")
    return spec
