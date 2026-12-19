"""Headless multi-seed policy comparison runner for WareTwin.

Example:
    python simulator/experiments/run_compare.py --policies B1 B2 B3 P1 --seeds 5 --duration-s 1800
    python simulator/experiments/run_compare.py --policies B1 B2 --quick
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import platform
import sys
from time import perf_counter
from typing import Any

SIM_DIR = Path(__file__).resolve().parents[1]
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from engine import SimConfig, WarehouseSimulator
from experiments.metrics import compute_metrics
from policies import POLICIES
from topology import WarehouseTopology

# Exact two-tailed Student-t critical values for 95% confidence intervals (alpha = 0.05)
_T_CRIT_95: dict[int, float] = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571,
    6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
    11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131,
    16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086,
    25: 2.060, 30: 2.042,
}

MAIN_SUMMARY_METRICS: tuple[str, ...] = (
    "mean_completion_s",
    "median_completion_s",
    "p95_completion_s",
    "late_rate",
    "throughput_per_hour",
    "open_at_end",
    "open_at_end_mean_age_s",
    "mean_consolidation_wait_s",
    "mean_buffer_wait_s",
    "mean_decision_wall_ms",
    "plans_accepted",
)


def _t_critical_95(df: int) -> float:
    if df <= 0:
        return 0.0
    if df in _T_CRIT_95:
        return _T_CRIT_95[df]
    if df > 30:
        return 1.96
    # Linear interpolation between nearest tabulated degrees of freedom
    keys = sorted(_T_CRIT_95.keys())
    for lo, hi in zip(keys, keys[1:]):
        if lo < df < hi:
            w = (df - lo) / (hi - lo)
            return _T_CRIT_95[lo] * (1.0 - w) + _T_CRIT_95[hi] * w
    return 1.96


def mean_and_ci95(values: list[float]) -> tuple[float | None, float | None, float | None, float | None]:
    """Return ``(mean, ci95_half, ci95_low, ci95_high)`` for ``values``."""
    n = len(values)
    if n == 0:
        return None, None, None, None
    mu = sum(values) / n
    if n == 1:
        return mu, 0.0, mu, mu
    var = sum((x - mu) ** 2 for x in values) / (n - 1)
    se = math.sqrt(var / n)
    half = _t_critical_95(n - 1) * se
    return mu, half, mu - half, mu + half


def wilcoxon_pvalue(diffs: list[float]) -> float | str:
    """Return Wilcoxon signed-rank p-value when scipy is installed, else ``'n/a'``."""
    try:
        from scipy.stats import wilcoxon  # type: ignore[import-not-found]
    except ImportError:
        return "n/a"
    non_zero = [d for d in diffs if abs(d) > 1e-12]
    if not non_zero:
        return "n/a"
    try:
        stat = wilcoxon(diffs)
        p_val = float(stat.pvalue)
        return round(p_val, 6) if math.isfinite(p_val) else "n/a"
    except Exception:
        return "n/a"


def _fmt_num(val: float | str | None, digits: int = 3) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    return f"{val:.{digits}f}"


def _write_boxplot(
    out_path: Path,
    policies: list[str],
    completion_samples: dict[str, list[float]],
    seed_means: dict[str, list[float]],
    duration_s: float,
    n_seeds: int,
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    data = [completion_samples.get(p, []) or [0.0] for p in policies]
    fig, ax = plt.subplots(figsize=(max(6.5, 1.7 * len(policies)), 4.8), dpi=150)

    ax.boxplot(
        data,
        tick_labels=policies,
        patch_artist=True,
        showmeans=True,
        meanprops={"marker": "D", "markerfacecolor": "#ef4444", "markeredgecolor": "#7f1d1d", "markersize": 5},
        boxprops={"facecolor": "#38bdf8", "alpha": 0.45, "edgecolor": "#0f172a"},
        medianprops={"color": "#0f172a", "linewidth": 1.6},
        whiskerprops={"color": "#334155"},
        capprops={"color": "#334155"},
    )

    # Overlay per-seed means as subtle markers
    for idx, pol in enumerate(policies, start=1):
        means = seed_means.get(pol, [])
        if means:
            ax.scatter([idx] * len(means), means, color="#1d4ed8", alpha=0.75, s=22, zorder=3, label="Seed mean" if idx == 1 else None)

    ax.set_title(f"Order Completion Time by Policy ({n_seeds} seeds, {int(duration_s)} s horizon)")
    ax.set_xlabel("Decision Policy")
    ax.set_ylabel("Order Completion Time (s)")
    ax.grid(axis="y", linestyle="--", alpha=0.45)
    if any(seed_means.get(p) for p in policies):
        ax.legend(loc="upper right", frameon=True)

    fig.tight_layout()
    fig.savefig(out_path)
    plt.close(fig)


def run_comparison(
    *,
    policies: list[str],
    seeds: int = 5,
    base_seed: int = 2026,
    duration_s: float = 1800.0,
    warmup_s: float = 120.0,
    arrival_interval_s: float = 14.0,
    max_open_orders: int = 18,
    robot_rule: str = "earliest_finish",
    out_root: Path = Path("results"),
    gwo_population: int = 10,
    gwo_iterations: int = 12,
    gwo_time_budget_s: float = 1.5,
    gwo_horizon_s: float = 120.0,
    replan_interval_s: float = 30.0,
    print_table: bool = True,
) -> Path:
    """Execute headless paired comparison across seeds & policies and save artifacts."""
    for p in policies:
        if p not in POLICIES:
            raise ValueError(f"Unknown policy '{p}'. Available: {', '.join(POLICIES.keys())}")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(out_root) / f"compare_{ts}"
    # Avoid directory collision if two runs happen within the same second
    suffix = 1
    while out_dir.exists():
        out_dir = Path(out_root) / f"compare_{ts}_{suffix}"
        suffix += 1
    out_dir.mkdir(parents=True, exist_ok=True)

    topo = WarehouseTopology()
    seed_list = [base_seed + i for i in range(seeds)]
    tick_s = 0.2
    total_ticks = max(1, int(round(duration_s / tick_s)))
    eff_warmup_s = min(warmup_s, duration_s * 0.25) if duration_s <= warmup_s else warmup_s

    run_rows: list[dict[str, Any]] = []
    completion_samples: dict[str, list[float]] = {p: [] for p in policies}
    seed_means: dict[str, list[float]] = {p: [] for p in policies}

    for seed in seed_list:
        for policy in policies:
            cfg = SimConfig(
                tick_s=tick_s,
                arrival_interval_s=arrival_interval_s,
                max_open_orders=max_open_orders,
                seed=seed,
                policy=policy,
                robot_rule=robot_rule,
                gwo_population=gwo_population,
                gwo_iterations=gwo_iterations,
                gwo_time_budget_s=gwo_time_budget_s,
                gwo_horizon_s=gwo_horizon_s,
                replan_interval_s=replan_interval_s,
            )
            sim = WarehouseSimulator(topo, cfg)
            t0 = perf_counter()
            sim.step(total_ticks)
            run_wall_s = perf_counter() - t0

            metrics = compute_metrics(sim, warmup_s=eff_warmup_s)
            row: dict[str, Any] = {
                "seed": seed,
                "policy": policy,
                "run_wall_s": round(run_wall_s, 3),
                **metrics,
            }
            run_rows.append(row)

            # Collect individual completed-order completion times (post-warmup) for boxplot
            post_warmup_comp = [
                (o.completed_s - o.arrival_s)
                for o in sim.orders.values()
                if (o.arrival_s > eff_warmup_s if eff_warmup_s > 0 else True)
                and o.status == "COMPLETED"
                and o.completed_s is not None
            ]
            completion_samples[policy].extend(post_warmup_comp)
            if metrics["mean_completion_s"] is not None:
                seed_means[policy].append(float(metrics["mean_completion_s"]))

    # 1. Write runs.csv
    runs_csv = out_dir / "runs.csv"
    run_fieldnames = list(run_rows[0].keys()) if run_rows else ["seed", "policy"]
    with runs_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=run_fieldnames)
        writer.writeheader()
        writer.writerows(run_rows)

    # 2. Compute summary.csv (mean, 95% CI, paired difference vs B1 with 95% CI, Wilcoxon p)
    by_policy_seed: dict[tuple[str, int], dict[str, Any]] = {
        (str(r["policy"]), int(r["seed"])): r for r in run_rows
    }
    has_b1 = "B1" in policies

    summary_rows: list[dict[str, Any]] = []
    for pol in policies:
        pol_rows = [r for r in run_rows if r["policy"] == pol]
        for metric_name in MAIN_SUMMARY_METRICS:
            vals = [float(r[metric_name]) for r in pol_rows if r.get(metric_name) is not None]
            mu, half, lo, hi = mean_and_ci95(vals)

            diff_mu: float | None = None
            diff_half: float | None = None
            diff_lo: float | None = None
            diff_hi: float | None = None
            wilcoxon_p: float | str = "n/a"

            if has_b1 and pol != "B1":
                diffs: list[float] = []
                for seed in seed_list:
                    r_p = by_policy_seed.get((pol, seed))
                    r_b1 = by_policy_seed.get(("B1", seed))
                    if r_p and r_b1 and r_p.get(metric_name) is not None and r_b1.get(metric_name) is not None:
                        diffs.append(float(r_p[metric_name]) - float(r_b1[metric_name]))
                if diffs:
                    diff_mu, diff_half, diff_lo, diff_hi = mean_and_ci95(diffs)
                    wilcoxon_p = wilcoxon_pvalue(diffs)

            summary_rows.append(
                {
                    "policy": pol,
                    "metric": metric_name,
                    "n_seeds": len(vals),
                    "mean": _fmt_num(mu),
                    "ci95_half": _fmt_num(half),
                    "ci95_low": _fmt_num(lo),
                    "ci95_high": _fmt_num(hi),
                    "diff_vs_B1_mean": _fmt_num(diff_mu) if has_b1 and pol != "B1" else ("0.000" if pol == "B1" else "n/a"),
                    "diff_vs_B1_ci95_half": _fmt_num(diff_half) if has_b1 and pol != "B1" else ("0.000" if pol == "B1" else "n/a"),
                    "diff_vs_B1_ci95_low": _fmt_num(diff_lo) if has_b1 and pol != "B1" else ("0.000" if pol == "B1" else "n/a"),
                    "diff_vs_B1_ci95_high": _fmt_num(diff_hi) if has_b1 and pol != "B1" else ("0.000" if pol == "B1" else "n/a"),
                    "wilcoxon_p_vs_B1": wilcoxon_p,
                }
            )

    summary_csv = out_dir / "summary.csv"
    summary_fields = list(summary_rows[0].keys()) if summary_rows else ["policy", "metric"]
    with summary_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=summary_fields)
        writer.writeheader()
        writer.writerows(summary_rows)

    # 3. Write config.json (git-independent environment + experiment metadata)
    config_payload = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "policies": policies,
        "seeds": seed_list,
        "base_seed": base_seed,
        "duration_s": duration_s,
        "warmup_s": eff_warmup_s,
        "tick_s": tick_s,
        "arrival_interval_s": arrival_interval_s,
        "max_open_orders": max_open_orders,
        "robot_rule": robot_rule,
        "gwo_population": gwo_population,
        "gwo_iterations": gwo_iterations,
        "gwo_time_budget_s": gwo_time_budget_s,
        "gwo_horizon_s": gwo_horizon_s,
        "replan_interval_s": replan_interval_s,
    }
    (out_dir / "config.json").write_text(json.dumps(config_payload, indent=2), encoding="utf-8")

    # 4. Write completion_boxplot.png
    _write_boxplot(
        out_dir / "completion_boxplot.png",
        policies,
        completion_samples,
        seed_means,
        duration_s,
        seeds,
    )

    if print_table:
        _print_console_table(policies, summary_rows, out_dir)

    return out_dir


def _print_console_table(
    policies: list[str],
    summary_rows: list[dict[str, Any]],
    out_dir: Path,
) -> None:
    lookup = {(r["policy"], r["metric"]): r for r in summary_rows}
    header = (
        f"{'Policy':<8} {'MeanComp(s)':>14} {'DiffVsB1(s)':>14} {'P95(s)':>10} "
        f"{'OpenEnd':>9} {'Thrpt(/h)':>10} {'LateRate':>9} {'PlanWall(ms)':>13} {'Accepted':>9}"
    )
    print("\n" + "=" * len(header))
    print(header)
    print("-" * len(header))
    for pol in policies:
        mc = lookup[(pol, "mean_completion_s")]
        p95 = lookup[(pol, "p95_completion_s")]
        op = lookup[(pol, "open_at_end")]
        th = lookup[(pol, "throughput_per_hour")]
        lr = lookup[(pol, "late_rate")]
        pw = lookup[(pol, "mean_decision_wall_ms")]
        pa = lookup[(pol, "plans_accepted")]
        mc_str = f"{mc['mean']}±{mc['ci95_half']}" if mc["mean"] else "n/a"
        diff_str = f"{mc['diff_vs_B1_mean']}±{mc['diff_vs_B1_ci95_half']}" if mc["diff_vs_B1_mean"] not in ("", "n/a") else "n/a"
        print(
            f"{pol:<8} {mc_str:>14} {diff_str:>14} {p95['mean'] or 'n/a':>10} "
            f"{op['mean'] or 'n/a':>9} {th['mean'] or 'n/a':>10} {lr['mean'] or 'n/a':>9} "
            f"{pw['mean'] or '0.0':>13} {pa['mean'] or '0.0':>9}"
        )
    print("=" * len(header))
    print(f"Results written to: {out_dir.resolve()}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Headless paired comparison runner for WareTwin decision policies."
    )
    parser.add_argument(
        "--policies",
        nargs="+",
        default=["B1", "B2", "B3", "P1"],
        help="Policies to evaluate (default: B1 B2 B3 P1).",
    )
    parser.add_argument("--seeds", type=int, default=5, help="Number of paired seeds (default: 5).")
    parser.add_argument("--base-seed", type=int, default=2026, help="First seed value (default: 2026).")
    parser.add_argument("--duration-s", type=float, default=1800.0, help="Simulation horizon in seconds (default: 1800).")
    parser.add_argument("--warmup-s", type=float, default=120.0, help="Warmup duration in seconds (default: 120).")
    parser.add_argument("--arrival-interval-s", type=float, default=14.0, help="Order arrival interval in seconds (default: 14).")
    parser.add_argument("--max-open-orders", type=int, default=18, help="Open-order cap (default: 18).")
    parser.add_argument("--robot-rule", default="earliest_finish", choices=["earliest_finish", "first_idle"])
    parser.add_argument("--out", type=Path, default=Path("results"), help="Output directory root (default: results/).")
    parser.add_argument("--gwo-population", type=int, default=10)
    parser.add_argument("--gwo-iterations", type=int, default=12)
    parser.add_argument("--gwo-time-budget-s", type=float, default=1.5)
    parser.add_argument("--gwo-horizon-s", type=float, default=120.0)
    parser.add_argument("--replan-interval-s", type=float, default=30.0)
    parser.add_argument("--quick", action="store_true", help="Smoke-test mode: 2 seeds, 600 s.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> Path:
    args = parse_args(argv)
    seeds = 2 if args.quick else args.seeds
    duration_s = 600.0 if args.quick else args.duration_s
    return run_comparison(
        policies=args.policies,
        seeds=seeds,
        base_seed=args.base_seed,
        duration_s=duration_s,
        warmup_s=args.warmup_s,
        arrival_interval_s=args.arrival_interval_s,
        max_open_orders=args.max_open_orders,
        robot_rule=args.robot_rule,
        out_root=args.out,
        gwo_population=args.gwo_population,
        gwo_iterations=args.gwo_iterations,
        gwo_time_budget_s=args.gwo_time_budget_s,
        gwo_horizon_s=args.gwo_horizon_s,
        replan_interval_s=args.replan_interval_s,
    )


if __name__ == "__main__":
    main()
