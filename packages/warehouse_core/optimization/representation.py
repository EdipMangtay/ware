from __future__ import annotations
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Priorities:
    preparation: tuple[str, ...]
    conveyor: tuple[str, ...]

    def adapt(self, task_ids: list[str]) -> Priorities:
        valid = set(task_ids)
        def complete(old):
            return tuple(dict.fromkeys([x for x in old if x in valid] + task_ids))
        return Priorities(complete(self.preparation), complete(self.conveyor))


NEIGHBORHOOD_OPERATORS: tuple[str, ...] = ("relocation", "insertion", "swap")
NEIGHBORHOOD_SCOPES: tuple[str, ...] = ("preparation", "conveyor", "joint")


def _validate_task_ids(task_ids: list[str]) -> None:
    if len(set(task_ids)) != len(task_ids):
        raise ValueError("task_ids must be unique")


def _validate_keys(values: list[float], expected: int) -> None:
    if len(values) != expected:
        raise ValueError(f"expected {expected} keys, got {len(values)}")
    for v in values:
        if isinstance(v, bool) or not math.isfinite(v):
            raise ValueError(f"random-key values must be finite numbers, got {v!r}")


def encode_sequence(order: tuple[str, ...], task_ids: list[str]) -> list[float]:
    """Encode a discrete task permutation into strictly interior random keys in (0, 1)."""
    _validate_task_ids(task_ids)
    n = len(task_ids)
    if n == 0:
        return []
    if len(order) != n or set(order) != set(task_ids):
        raise ValueError("order must be a permutation of task_ids")
    ranks = {tid: (i + 0.5) / n for i, tid in enumerate(order)}
    return [ranks[tid] for tid in task_ids]


def decode_sequence(values: list[float], task_ids: list[str]) -> tuple[str, ...]:
    """Deterministically decode a continuous key vector into a task permutation.

    Equal continuous keys break ties deterministically by task_id, then original index.
    """
    _validate_task_ids(task_ids)
    n = len(task_ids)
    _validate_keys(values, n)
    if n == 0:
        return ()
    return tuple(task_ids[i] for i in sorted(range(n), key=lambda i: (values[i], task_ids[i], i)))


def split_keys(
    keys: list[float],
    n: int,
    conveyor_only: bool = False,
) -> tuple[list[float] | None, list[float]]:
    """Split a flat random-key vector into separate (preparation_keys, conveyor_keys) vectors."""
    expected = n if conveyor_only else 2 * n
    _validate_keys(keys, expected)
    if conveyor_only:
        return None, list(keys)
    return list(keys[:n]), list(keys[n:])


def combine_keys(
    preparation_keys: list[float] | None,
    conveyor_keys: list[float],
) -> list[float]:
    """Combine separate preparation and conveyor random-key vectors into one continuous vector."""
    if preparation_keys is None:
        return list(conveyor_keys)
    if len(preparation_keys) != len(conveyor_keys):
        raise ValueError("preparation_keys and conveyor_keys must have equal length")
    return list(preparation_keys) + list(conveyor_keys)


def decode(keys: list[float], task_ids: list[str], fixed_preparation: tuple[str, ...] | None = None) -> Priorities:
    _validate_task_ids(task_ids)
    n = len(task_ids)
    conveyor_only = fixed_preparation is not None
    prep_keys, belt_keys = split_keys(keys, n, conveyor_only=conveyor_only)
    if conveyor_only:
        if len(fixed_preparation) != n or set(fixed_preparation) != set(task_ids):
            raise ValueError("fixed_preparation must be a permutation of task_ids")
        return Priorities(tuple(fixed_preparation), decode_sequence(belt_keys, task_ids))
    return Priorities(decode_sequence(prep_keys, task_ids), decode_sequence(belt_keys, task_ids))


def encode(plan: Priorities, task_ids: list[str], conveyor_only: bool = False) -> list[float]:
    _validate_task_ids(task_ids)
    belt_keys = encode_sequence(plan.conveyor, task_ids)
    if conveyor_only:
        return belt_keys
    prep_keys = encode_sequence(plan.preparation, task_ids)
    return combine_keys(prep_keys, belt_keys)


def swap_sequence(sequence: tuple[str, ...], i: int, j: int) -> tuple[str, ...]:
    """Exchange two elements at distinct positions i and j."""
    n = len(sequence)
    if n < 2 or i == j:
        return sequence
    items = list(sequence)
    items[i], items[j] = items[j], items[i]
    return tuple(items)


def relocate_sequence(sequence: tuple[str, ...], src: int, dst: int) -> tuple[str, ...]:
    """Remove a single element from src and relocate it to index dst, shifting intervening tasks."""
    n = len(sequence)
    if n < 2 or src == dst:
        return sequence
    items = list(sequence)
    moved = items.pop(src)
    items.insert(dst, moved)
    return tuple(items)


def insert_sequence(
    sequence: tuple[str, ...],
    src: int,
    dst: int,
    block_size: int = 2,
) -> tuple[str, ...]:
    """Extract a contiguous task block starting at src and insert it at index dst."""
    n = len(sequence)
    if n < 2:
        return sequence
    k = min(max(1, block_size), n - 1)
    max_pos = n - k
    if not (0 <= src <= max_pos and 0 <= dst <= max_pos) or src == dst:
        return sequence
    items = list(sequence)
    block = items[src : src + k]
    remainder = items[:src] + items[src + k :]
    return tuple(remainder[:dst] + block + remainder[dst:])


def _mutate_sequence(sequence: tuple[str, ...], operator: str, rng) -> tuple[str, ...]:
    n = len(sequence)
    if n < 2:
        return sequence
    if operator == "swap":
        i, j = rng.sample(range(n), 2)
        return swap_sequence(sequence, i, j)
    if operator == "relocation":
        if n >= 3:
            # Prefer non-adjacent relocations (|dst - src| >= 2) so relocation is strictly distinct from adjacent swap.
            pairs = [(src, dst) for src in range(n) for dst in range(n) if abs(dst - src) >= 2]
            src, dst = rng.choice(pairs)
        else:
            src, dst = (0, 1) if rng.random() < 0.5 else (1, 0)
        return relocate_sequence(sequence, src, dst)
    if operator == "insertion":
        k = min(2, n - 1)
        slots = n - k + 1
        src = rng.randrange(slots)
        dst = rng.choice([d for d in range(slots) if d != src])
        return insert_sequence(sequence, src, dst, block_size=k)
    raise ValueError(f"unknown neighborhood operator: {operator!r}")


def apply_neighborhood(plan: Priorities, operator: str, scope: str, rng) -> Priorities:
    """Apply a relocation, insertion, or swap move on preparation, conveyor, or both."""
    if operator not in NEIGHBORHOOD_OPERATORS:
        raise ValueError(f"unknown neighborhood operator: {operator!r}")
    if scope not in NEIGHBORHOOD_SCOPES:
        raise ValueError(f"unknown neighborhood scope: {scope!r}")
    prep = _mutate_sequence(plan.preparation, operator, rng) if scope in {"preparation", "joint"} else plan.preparation
    belt = _mutate_sequence(plan.conveyor, operator, rng) if scope in {"conveyor", "joint"} else plan.conveyor
    return Priorities(prep, belt)

