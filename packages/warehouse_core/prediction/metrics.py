"""Prediction error metrics (MAE, RMSE, bias, percentiles, MAPE) strictly separated from optimization."""
from __future__ import annotations
from dataclasses import dataclass, field
import math


def _percentile95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def summarize_errors(records: list[tuple[float, float]]) -> dict:
    """Compute MAE, RMSE, signed bias, max/p95 abs error, and MAPE from (predicted, actual) pairs."""
    n = len(records)
    if n == 0:
        return dict(
            count=0,
            mae_s=None,
            rmse_s=None,
            bias_s=None,
            max_abs_error_s=None,
            p95_abs_error_s=None,
            mape=None,
            mean_predicted_s=None,
            mean_actual_s=None,
        )
    signed = [pred - actual for pred, actual in records]
    abs_err = [abs(e) for e in signed]
    sq_err = [e * e for e in signed]
    pct_err = [abs(pred - actual) / actual for pred, actual in records if actual > 1e-9]
    return dict(
        count=n,
        mae_s=sum(abs_err) / n,
        rmse_s=math.sqrt(sum(sq_err) / n),
        bias_s=sum(signed) / n,
        max_abs_error_s=max(abs_err),
        p95_abs_error_s=_percentile95(abs_err),
        mape=(sum(pct_err) / len(pct_err)) if pct_err else None,
        mean_predicted_s=sum(p for p, _ in records) / n,
        mean_actual_s=sum(a for _, a in records) / n,
    )


@dataclass
class PredictionErrorTracker:
    """Tracks real-execution prediction vs realized durations without touching candidate rollouts."""

    records: list[dict] = field(default_factory=list)

    def record(
        self,
        *,
        stage: str,
        key: str,
        predicted_s: float,
        actual_s: float,
        time_s: float | None = None,
        entity_id: str | None = None,
    ) -> None:
        if not (math.isfinite(predicted_s) and math.isfinite(actual_s)):
            return
        err = predicted_s - actual_s
        self.records.append(
            dict(
                stage=stage,
                key=key,
                predicted_s=round(predicted_s, 9),
                actual_s=round(actual_s, 9),
                error_s=round(err, 9),
                abs_error_s=round(abs(err), 9),
                time_s=time_s,
                entity_id=entity_id,
            )
        )

    def summary(self) -> dict:
        all_pairs = [(r["predicted_s"], r["actual_s"]) for r in self.records]
        by_stage: dict[str, list[tuple[float, float]]] = {}
        pick_by_zone: dict[str, list[tuple[float, float]]] = {}
        for r in self.records:
            pair = (r["predicted_s"], r["actual_s"])
            by_stage.setdefault(r["stage"], []).append(pair)
            if r["stage"] == "pick":
                pick_by_zone.setdefault(r["key"], []).append(pair)
        return dict(
            overall=summarize_errors(all_pairs),
            by_stage={stage: summarize_errors(pairs) for stage, pairs in sorted(by_stage.items())},
            pick_by_zone={zone: summarize_errors(pairs) for zone, pairs in sorted(pick_by_zone.items())},
        )
