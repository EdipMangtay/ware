from __future__ import annotations
from dataclasses import dataclass, asdict
import math

from warehouse_core.domain.config import Config

VALID_DECISION_STATES = frozenset({
    "PLANNED",
    "COMMITTED",
    "EXECUTING",
    "COMPLETED",
    "INVALIDATED",
    "REVISED",
})


def _point_key(position_m: float) -> str:
    text = f"{round(position_m, 9):.9f}".rstrip("0").rstrip(".")
    return f"M{text or '0'}"


@dataclass
class Reservation:
    task_id: str
    order_id: str
    zone_id: str
    entry_s: float
    exit_s: float
    crossings: dict[str, float]
    committed: bool = False
    status: str = "PLANNED"
    reason: str = ""


class ReservationBook:
    def __init__(self, config: Config, *, _precomputed: tuple | None = None):
        self.config = config
        self.entries: dict[str, Reservation] = {}
        if _precomputed is not None:
            self._headway_s, self._exit_key, self._step, self._zone_offsets, self._zone_exit_offset = _precomputed
        else:
            belt_speed = config.belt_speed_mps
            self._headway_s: float = (config.carrier_length_m + config.safe_gap_m) / belt_speed
            self._exit_key: str = _point_key(config.belt_length_m)
            self._step: float = config.tick_s
            zone_offsets: dict[str, tuple[tuple[str, float], ...]] = {}
            zone_exit_offset: dict[str, float] = {}
            all_entries = [z.entry_m for z in config.zones]
            for z in config.zones:
                start = z.entry_m
                points = sorted({p for p in all_entries if p >= start} | {config.belt_length_m})
                zone_offsets[z.id] = tuple((_point_key(p), (p - start) / belt_speed) for p in points)
                zone_exit_offset[z.id] = (config.belt_length_m - start) / belt_speed
            self._zone_offsets = zone_offsets
            self._zone_exit_offset = zone_exit_offset

    @property
    def headway_s(self) -> float:
        return self._headway_s

    @staticmethod
    def point_key(position_m: float) -> str:
        return _point_key(position_m)

    def crossings(self, zone_id: str, entry_s: float) -> dict[str, float]:
        return {pt: round(entry_s + off, 9) for pt, off in self._zone_offsets[zone_id]}

    def discrete_exit_s(self, crossings: dict[str, float], min_time_s: float) -> float:
        """Actual fixed-timestep arrival tick at belt_length_m, handling non-grid-aligned exits."""
        step = self._step
        continuous_exit = crossings[self._exit_key]
        quantized = math.ceil((continuous_exit - 1e-9) / step) * step
        # A carrier entering on a tick takes at least one tick to advance and reach the exit.
        return round(max(min_time_s + step, quantized), 9)

    def find_slot(
        self,
        task_id: str,
        zone_id: str,
        earliest_s: float,
        now: float,
        *,
        max_entry_s: float | None = None,
        exclude_task_ids: set[str] | None = None,
    ) -> tuple[float, float, dict[str, float]] | None:
        """Pure query: find earliest conflict-free (entry_s, exit_s, crossings) without mutating entries."""
        step = self._step
        headway = self._headway_s
        headway_tol = headway - 1e-8
        candidate = round(math.ceil((max(now, earliest_s) - 1e-9) / step) * step, 9)
        limit = now + self.config.reservation_horizon_s
        if max_entry_s is not None:
            limit = min(limit, max_entry_s)
        if exclude_task_ids:
            peers = [r for tid, r in self.entries.items() if tid != task_id and tid not in exclude_task_ids]
        else:
            peers = [r for tid, r in self.entries.items() if tid != task_id]
        offsets = self._zone_offsets[zone_id]
        exit_off = self._zone_exit_offset[zone_id]
        if not peers:
            if candidate <= limit + 1e-9:
                crossings = {pt: round(candidate + off, 9) for pt, off in offsets}
                exit_s = self.discrete_exit_s(crossings, candidate)
                return candidate, exit_s, crossings
            return None
        while candidate <= limit + 1e-9:
            cont_exit = round(candidate + exit_off, 9)
            quant_exit = math.ceil((cont_exit - 1e-9) / step) * step
            exit_s = round(max(candidate + step, quant_exit), 9)
            shift = 0.0
            for peer in peers:
                peer_crossings = peer.crossings
                for pt, off in offsets:
                    peer_t = peer_crossings.get(pt)
                    if peer_t is not None:
                        gap = round(candidate + off, 9) - peer_t
                        if abs(gap) < headway_tol:
                            s_val = headway - gap
                            if s_val > shift:
                                shift = s_val
                # Enforce fixed-timestep exit clearance even when continuous exit is non-grid-aligned.
                exit_gap = exit_s - peer.exit_s
                if abs(exit_gap) < headway_tol:
                    s_val = headway - exit_gap
                    if s_val > shift:
                        shift = s_val
            if shift <= 1e-8:
                crossings = {pt: round(candidate + off, 9) for pt, off in offsets}
                return candidate, exit_s, crossings
            next_candidate = round(math.ceil((candidate + shift - 1e-9) / step) * step, 9)
            candidate = next_candidate if next_candidate > candidate + 1e-9 else round(candidate + step, 9)
        return None

    def reserve(
        self,
        task_id: str,
        order_id: str,
        zone_id: str,
        earliest_s: float,
        has_destination: bool,
        now: float,
        *,
        status: str = "PLANNED",
        committed: bool = False,
        reason: str = "",
    ) -> Reservation | None:
        # No mutation until *every* downstream merge and discrete exit clearance pass.
        if not has_destination:
            return None
        slot = self.find_slot(task_id, zone_id, earliest_s, now)
        if slot is None:
            return None
        entry_s, exit_s, crossings = slot
        result = Reservation(
            task_id=task_id,
            order_id=order_id,
            zone_id=zone_id,
            entry_s=entry_s,
            exit_s=exit_s,
            crossings=crossings,
            committed=committed or status in {"COMMITTED", "EXECUTING", "COMPLETED"},
            status=status,
            reason=reason,
        )
        self.entries[task_id] = result
        return result

    def clone(self) -> ReservationBook:
        copy_book = ReservationBook(
            self.config,
            _precomputed=(
                self._headway_s,
                self._exit_key,
                self._step,
                self._zone_offsets,
                self._zone_exit_offset,
            ),
        )
        entries = copy_book.entries
        for tid, r in self.entries.items():
            entries[tid] = Reservation(
                task_id=r.task_id,
                order_id=r.order_id,
                zone_id=r.zone_id,
                entry_s=r.entry_s,
                exit_s=r.exit_s,
                crossings=dict(r.crossings),
                committed=r.committed,
                status=r.status,
                reason=r.reason,
            )
        return copy_book

    def cancel(self, task_id: str) -> Reservation | None:
        return self.entries.pop(task_id, None)

    def dump(self) -> list[dict]:
        return [asdict(r) for r in sorted(self.entries.values(), key=lambda r: (r.entry_s, r.task_id))]
