"""Separated physical and historical duration estimators (zero optimization coupling)."""
from __future__ import annotations
from dataclasses import dataclass, field
import math
from typing import Protocol

from warehouse_core.domain.config import Config
from .metrics import PredictionErrorTracker


def quantize(seconds: float, config: Config) -> float:
    return max(config.tick_s, math.ceil((seconds - 1e-9) / config.tick_s) * config.tick_s)


def _zone_cfg(zone_id: str, config: Config):
    for z in config.zones:
        if z.id == zone_id:
            return z
    raise ValueError(f"unknown zone_id for duration prediction: {zone_id!r}")


class DurationPredictor(Protocol):
    name: str
    errors: PredictionErrorTracker

    def travel_to_pick_seconds(self, zone_id: str, start_distance_m: float, config: Config, *, pick_distance_m: float | None = None) -> float: ...
    def pick_seconds(self, zone_id: str, config: Config) -> float: ...
    def carry_seconds(self, zone_id: str, config: Config, *, pick_distance_m: float | None = None) -> float: ...
    def drop_seconds(self, zone_id: str, config: Config) -> float: ...
    def preparation_seconds(self, zone_id: str, start_distance_m: float, config: Config, *, pick_distance_m: float | None = None) -> float: ...
    def conveyor_seconds(self, zone_id: str, config: Config) -> float: ...
    def packing_seconds(self, item_count: int, config: Config) -> float: ...

    def observe_pick(
        self,
        zone_id: str,
        elapsed_s: float,
        predicted_s: float | None = None,
        *,
        time_s: float | None = None,
        item_id: str | None = None,
    ) -> None: ...

    def observe_preparation(
        self,
        zone_id: str,
        elapsed_s: float,
        predicted_s: float,
        *,
        time_s: float | None = None,
        task_id: str | None = None,
    ) -> None: ...

    def observe_conveyor(
        self,
        zone_id: str,
        elapsed_s: float,
        predicted_s: float,
        *,
        time_s: float | None = None,
        carrier_id: str | None = None,
    ) -> None: ...

    def observe_packing(
        self,
        item_count: int,
        elapsed_s: float,
        predicted_s: float,
        *,
        time_s: float | None = None,
        order_id: str | None = None,
    ) -> None: ...

    def error_summary(self) -> dict: ...


@dataclass
class PhysicalPredictor:
    """Physics-only duration estimator from layout geometry, speed, and nominal process times.

    Never adapts parameters from realized observations, but records MAE/RMSE prediction errors
    against real execution completions for empirical comparison against historical estimators.
    """

    name: str = "physical"
    errors: PredictionErrorTracker = field(default_factory=PredictionErrorTracker)

    def travel_to_pick_seconds(
        self,
        zone_id: str,
        start_distance_m: float,
        config: Config,
        *,
        pick_distance_m: float | None = None,
    ) -> float:
        zone = _zone_cfg(zone_id, config)
        dist = zone.pick_distance_m if pick_distance_m is None else pick_distance_m
        return max(0.0, dist - start_distance_m) / config.robot_speed_mps

    def pick_seconds(self, zone_id: str, config: Config) -> float:
        _zone_cfg(zone_id, config)
        return config.pick_s

    def carry_seconds(
        self,
        zone_id: str,
        config: Config,
        *,
        pick_distance_m: float | None = None,
    ) -> float:
        zone = _zone_cfg(zone_id, config)
        dist = zone.pick_distance_m if pick_distance_m is None else pick_distance_m
        return dist / config.robot_speed_mps

    def drop_seconds(self, zone_id: str, config: Config) -> float:
        _zone_cfg(zone_id, config)
        return config.drop_s

    def preparation_seconds(
        self,
        zone_id: str,
        start_distance_m: float,
        config: Config,
        *,
        pick_distance_m: float | None = None,
    ) -> float:
        return round(
            quantize(config.tick_s, config)
            + quantize(self.travel_to_pick_seconds(zone_id, start_distance_m, config, pick_distance_m=pick_distance_m), config)
            + quantize(self.pick_seconds(zone_id, config), config)
            + quantize(self.carry_seconds(zone_id, config, pick_distance_m=pick_distance_m), config)
            + quantize(self.drop_seconds(zone_id, config), config),
            9,
        )

    def conveyor_seconds(self, zone_id: str, config: Config) -> float:
        zone = _zone_cfg(zone_id, config)
        raw = (config.belt_length_m - zone.entry_m) / config.belt_speed_mps
        return quantize(raw, config)

    def packing_seconds(self, item_count: int, config: Config) -> float:
        if item_count < 1:
            raise ValueError("item_count must be positive")
        return quantize(config.packing_s + item_count * config.packing_per_item_s, config)

    def observe_pick(
        self,
        zone_id: str,
        elapsed_s: float,
        predicted_s: float | None = None,
        *,
        time_s: float | None = None,
        item_id: str | None = None,
    ) -> None:
        if predicted_s is not None:
            self.errors.record(
                stage="pick",
                key=zone_id,
                predicted_s=predicted_s,
                actual_s=elapsed_s,
                time_s=time_s,
                entity_id=item_id,
            )

    def observe_preparation(
        self,
        zone_id: str,
        elapsed_s: float,
        predicted_s: float,
        *,
        time_s: float | None = None,
        task_id: str | None = None,
    ) -> None:
        self.errors.record(
            stage="preparation",
            key=zone_id,
            predicted_s=predicted_s,
            actual_s=elapsed_s,
            time_s=time_s,
            entity_id=task_id,
        )

    def observe_conveyor(
        self,
        zone_id: str,
        elapsed_s: float,
        predicted_s: float,
        *,
        time_s: float | None = None,
        carrier_id: str | None = None,
    ) -> None:
        self.errors.record(
            stage="conveyor",
            key=zone_id,
            predicted_s=predicted_s,
            actual_s=elapsed_s,
            time_s=time_s,
            entity_id=carrier_id,
        )

    def observe_packing(
        self,
        item_count: int,
        elapsed_s: float,
        predicted_s: float,
        *,
        time_s: float | None = None,
        order_id: str | None = None,
    ) -> None:
        self.errors.record(
            stage="packing",
            key=f"items:{item_count}",
            predicted_s=predicted_s,
            actual_s=elapsed_s,
            time_s=time_s,
            entity_id=order_id,
        )

    def error_summary(self) -> dict:
        return dict(predictor=self.name, **self.errors.summary())


@dataclass
class HistoricalPredictor(PhysicalPredictor):
    """Online Bayesian-shrunk historical observed-duration estimator.

    Updated strictly after real completed processing observations become available.
    At zero observations, equals the physical nominal estimate; never reads future scenarios
    or hidden realized processing durations.
    """

    name: str = "historical"
    prior_weight: float = 3.0
    samples: dict[str, tuple[float, int]] = field(default_factory=dict)

    def __post_init__(self):
        if isinstance(self.prior_weight, bool) or not math.isfinite(self.prior_weight) or self.prior_weight < 0:
            raise ValueError("prior_weight must be finite and nonnegative")

    def pick_seconds(self, zone_id: str, config: Config) -> float:
        _zone_cfg(zone_id, config)
        total, n = self.samples.get(zone_id, (0.0, 0))
        denom = n + self.prior_weight
        if denom <= 0:
            return config.pick_s
        return (total + self.prior_weight * config.pick_s) / denom

    def observe_pick(
        self,
        zone_id: str,
        elapsed_s: float,
        predicted_s: float | None = None,
        *,
        time_s: float | None = None,
        item_id: str | None = None,
    ) -> None:
        # Record pre-update prediction error BEFORE incorporating the new observation (zero leakage).
        super().observe_pick(zone_id, elapsed_s, predicted_s=predicted_s, time_s=time_s, item_id=item_id)
        total, n = self.samples.get(zone_id, (0.0, 0))
        self.samples[zone_id] = (total + elapsed_s, n + 1)

    def error_summary(self) -> dict:
        summary = super().error_summary()
        summary["prior_weight"] = self.prior_weight
        summary["observed_pick_counts"] = {z: n for z, (_, n) in sorted(self.samples.items())}
        return summary


PREDICTORS: tuple[str, ...] = ("physical", "historical")


def create_predictor(name: str = "historical", *, prior_weight: float = 3.0) -> PhysicalPredictor:
    if name == "physical":
        return PhysicalPredictor()
    if name == "historical":
        return HistoricalPredictor(prior_weight=prior_weight)
    raise ValueError(f"unknown predictor: {name!r}; expected one of {PREDICTORS}")
