"""Headless multi-seed, multi-load paired policy comparison runner for WareTwin.

Examples:
    python simulator/experiments/run_compare.py --policies B1 B2 B3 P1 B2g P1g --loads calm high extreme --seeds 30 --duration-s 1800 --gwo-budget-mode iterations --gwo-iterations 4 --gwo-population 10
    python simulator/experiments/run_compare.py --policies B1 B2 --quick
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from datetime import datetime
import json
import math
import os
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

LOAD_PRESETS: dict[str, float] = {
    "calm": 25.0,
    "high": 20.0,
    "extreme": 8.0,
}

# Exact two-tailed Student-t critical values for 95% confidence intervals (alpha = 0.05)
_T_CRIT_95: dict[int, float] = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571,
    6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
    11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131,
    16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086,
    25: 2.060, 29: 2.045, 30: 2.042,
}

MAIN_SUMMARY_METRICS: tuple[str, ...] = (
    "mean_completion_s",
    "all_orders_mean_s",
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
    "total_evaluations",
    "affected_mean_completion_s",
    "affected_late_rate",
    "recovery_time_s",
    "accumulated_delay_s",
    "plan_changes",
    "repair_count",
)

H3_PAIR_METRICS: tuple[str, ...] = (
    "affected_mean_completion_s",
    "accumulated_delay_s",
    "recovery_time_s",
    "mean_completion_s",
    "all_orders_mean_s",
    "affected_late_rate",
    "plan_changes",
)

# Per-process cached immutable topology for multiprocessing workers
_WORKER_TOPO: WarehouseTopology | None = None


def _get_worker_topology() -> WarehouseTopology:
    global _WORKER_TOPO
    if _WORKER_TOPO is None:
        _WORKER_TOPO = WarehouseTopology()
    return _WORKER_TOPO


def _execute_single_run(spec: dict[str, Any]) -> dict[str, Any]:
    """Top-level picklable worker executing one deterministic (load, seed, policy) run."""
    topo = _get_worker_topology()
    cfg = SimConfig(
        tick_s=float(spec["tick_s"]),
        arrival_interval_s=float(spec["arrival_interval_s"]),
        max_open_orders=int(spec["max_open_orders"]),
        seed=int(spec["seed"]),
        policy=str(spec["policy"]),
        robot_rule=str(spec["robot_rule"]),
        gwo_population=int(spec["gwo_population"]),
        gwo_iterations=int(spec["gwo_iterations"]),
        gwo_time_budget_s=float(spec["gwo_time_budget_s"]),
        gwo_budget_mode=str(spec["gwo_budget_mode"]),
        gwo_max_evaluations=spec["gwo_max_evaluations"],
        gwo_max_orders_in_plan=int(spec["gwo_max_orders_in_plan"]),
        gwo_horizon_s=float(spec["gwo_horizon_s"]),
        replan_interval_s=float(spec["replan_interval_s"]),
        starvation_guard_s=spec["starvation_guard_s"],
        disruption_scenario=spec["disruption_scenario"],
    )
    sim = WarehouseSimulator(topo, cfg)
    t0 = perf_counter()
    sim.step(int(spec["total_ticks"]))
    run_wall_s = perf_counter() - t0

    eff_warmup_s = float(spec["eff_warmup_s"])
    metrics = compute_metrics(sim, warmup_s=eff_warmup_s)
    post_warmup_comp = [
        (o.completed_s - o.arrival_s)
        for o in sim.orders.values()
        if (o.arrival_s > eff_warmup_s if eff_warmup_s > 0.0 else True)
        and o.status == "COMPLETED"
        and o.completed_s is not None
    ]
    order_stream = [
        (o.arrival_s, tuple(sim.items[iid].zone_id for iid in o.item_ids))
        for o in sim.orders.values()
    ]
    disruption_stream = [
        (ev["time_s"], ev["kind"], ev["target"], ev["duration_s"])
        for ev in sim.injected_disruptions
    ]
    return {
        "load_name": str(spec["load_name"]),
        "arrival_interval_s": float(spec["arrival_interval_s"]),
        "seed": int(spec["seed"]),
        "policy": str(spec["policy"]),
        "run_wall_s": round(run_wall_s, 3),
        "metrics": metrics,
        "post_warmup_comp": post_warmup_comp,
        "order_stream": order_stream,
        "disruption_stream": disruption_stream,
    }


def _t_critical_95(df: int) -> float:
    if df <= 0:
        return 0.0
    if df in _T_CRIT_95:
        return _T_CRIT_95[df]
    if df > 30:
        return 1.96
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
    load_label: str | None = None,
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    data = [completion_samples.get(p, []) or [0.0] for p in policies]
    fig, ax = plt.subplots(figsize=(max(6.8, 1.55 * len(policies)), 4.8), dpi=150)

    ax.boxplot(
        data,
        tick_labels=policies,
        patch_artist=True,
        showmeans=True,
        meanprops={
            "marker": "D",
            "markerfacecolor": "#ef4444",
            "markeredgecolor": "#7f1d1d",
            "markersize": 5,
        },
        boxprops={"facecolor": "#38bdf8", "alpha": 0.45, "edgecolor": "#0f172a"},
        medianprops={"color": "#0f172a", "linewidth": 1.6},
        whiskerprops={"color": "#334155"},
        capprops={"color": "#334155"},
    )

    for idx, pol in enumerate(policies, start=1):
        means = seed_means.get(pol, [])
        if means:
            ax.scatter(
                [idx] * len(means),
                means,
                color="#1d4ed8",
                alpha=0.65,
                s=20,
                zorder=3,
                label="Seed mean" if idx == 1 else None,
            )

    title_suffix = f" — {load_label}" if load_label else ""
    ax.set_title(f"Order Completion Time by Policy ({n_seeds} seeds, {int(duration_s)} s){title_suffix}")
    ax.set_xlabel("Decision Policy")
    ax.set_ylabel("Order Completion Time (s)")
    ax.grid(axis="y", linestyle="--", alpha=0.45)
    if any(seed_means.get(p) for p in policies):
        ax.legend(loc="upper right", frameon=True)

    fig.tight_layout()
    fig.savefig(out_path)
    plt.close(fig)


def _summarize_load(
    *,
    load_name: str,
    arrival_interval_s: float,
    load_dir: Path,
    policies: list[str],
    seed_list: list[int],
    results_for_load: list[dict[str, Any]],
    duration_s: float,
    print_table: bool,
) -> list[dict[str, Any]]:
    """Verify CRN pairing and write runs.csv, summary.csv, and completion_boxplot.png for one load."""
    load_dir.mkdir(parents=True, exist_ok=True)
    policy_order = {p: i for i, p in enumerate(policies)}
    ordered = sorted(results_for_load, key=lambda r: (r["seed"], policy_order[r["policy"]]))

    # Check common random numbers: every policy for a seed must see the exact same (arrival_s, zones)
    # and the exact same disruption schedule.
    streams_by_seed: dict[int, dict[str, list[tuple[float, tuple[str, ...]]]]] = {}
    disruptions_by_seed: dict[int, dict[str, list[tuple[float, str, str | None, float]]]] = {}
    for res in ordered:
        streams_by_seed.setdefault(res["seed"], {})[res["policy"]] = res["order_stream"]
        disruptions_by_seed.setdefault(res["seed"], {})[res["policy"]] = res["disruption_stream"]

    crn_ok_by_seed: dict[int, bool] = {}
    disrupt_ok_by_seed: dict[int, bool] = {}
    for seed in seed_list:
        pol_streams = streams_by_seed.get(seed, {})
        unique_streams = {tuple(s) for s in pol_streams.values()}
        ok = len(unique_streams) <= 1
        crn_ok_by_seed[seed] = ok
        if not ok:
            counts = {p: len(s) for p, s in pol_streams.items()}
            print(
                f"WARNING: CRN order-stream mismatch on load={load_name} seed={seed}: order counts={counts}",
                file=sys.stderr,
            )

        pol_dis = disruptions_by_seed.get(seed, {})
        unique_dis = {tuple(d) for d in pol_dis.values()}
        d_ok = len(unique_dis) <= 1
        disrupt_ok_by_seed[seed] = d_ok
        if not d_ok:
            print(
                f"WARNING: Disruption-schedule mismatch on load={load_name} seed={seed}",
                file=sys.stderr,
            )

    run_rows: list[dict[str, Any]] = []
    completion_samples: dict[str, list[float]] = {p: [] for p in policies}
    seed_means: dict[str, list[float]] = {p: [] for p in policies}

    for res in ordered:
        row: dict[str, Any] = {
            "load": load_name,
            "arrival_interval_s": arrival_interval_s,
            "seed": res["seed"],
            "policy": res["policy"],
            "crn_paired": crn_ok_by_seed[res["seed"]],
            "disruptions_paired": disrupt_ok_by_seed[res["seed"]],
            "run_wall_s": res["run_wall_s"],
            **res["metrics"],
        }
        run_rows.append(row)
        completion_samples[res["policy"]].extend(res["post_warmup_comp"])
        if res["metrics"]["mean_completion_s"] is not None:
            seed_means[res["policy"]].append(float(res["metrics"]["mean_completion_s"]))

    runs_csv = load_dir / "runs.csv"
    run_fieldnames = list(run_rows[0].keys()) if run_rows else ["seed", "policy"]
    with runs_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=run_fieldnames)
        writer.writeheader()
        writer.writerows(run_rows)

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
                    "load": load_name,
                    "arrival_interval_s": arrival_interval_s,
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

    summary_csv = load_dir / "summary.csv"
    summary_fields = list(summary_rows[0].keys()) if summary_rows else ["policy", "metric"]
    with summary_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=summary_fields)
        writer.writeheader()
        writer.writerows(summary_rows)

    load_label = f"{load_name} (arrival={arrival_interval_s:g}s)"
    _write_boxplot(
        load_dir / "completion_boxplot.png",
        policies,
        completion_samples,
        seed_means,
        duration_s,
        len(seed_list),
        load_label=load_label,
    )

    if print_table:
        crn_all_ok = all(crn_ok_by_seed.values())
        dis_all_ok = all(disrupt_ok_by_seed.values())
        _print_console_table(policies, summary_rows, load_dir, load_label, crn_all_ok, dis_all_ok)

    # Dedicated paired H3 comparison P1 - P1r whenever both are present
    if "P1" in policies and "P1r" in policies:
        h3_rows: list[dict[str, Any]] = []
        for metric_name in H3_PAIR_METRICS:
            p1_vals: list[float] = []
            p1r_vals: list[float] = []
            diffs: list[float] = []
            for seed in seed_list:
                r_p1 = by_policy_seed.get(("P1", seed))
                r_p1r = by_policy_seed.get(("P1r", seed))
                if (
                    r_p1
                    and r_p1r
                    and r_p1.get(metric_name) is not None
                    and r_p1r.get(metric_name) is not None
                ):
                    v1 = float(r_p1[metric_name])
                    v2 = float(r_p1r[metric_name])
                    p1_vals.append(v1)
                    p1r_vals.append(v2)
                    diffs.append(v1 - v2)
            mu1, h1, _, _ = mean_and_ci95(p1_vals)
            mu2, h2, _, _ = mean_and_ci95(p1r_vals)
            d_mu, d_h, d_lo, d_hi = mean_and_ci95(diffs)
            wp = wilcoxon_pvalue(diffs) if diffs else "n/a"
            h3_rows.append(
                {
                    "load": load_name,
                    "metric": metric_name,
                    "n_seeds": len(diffs),
                    "P1_mean": _fmt_num(mu1),
                    "P1_ci95_half": _fmt_num(h1),
                    "P1r_mean": _fmt_num(mu2),
                    "P1r_ci95_half": _fmt_num(h2),
                    "diff_P1_minus_P1r_mean": _fmt_num(d_mu),
                    "diff_ci95_half": _fmt_num(d_h),
                    "diff_ci95_low": _fmt_num(d_lo),
                    "diff_ci95_high": _fmt_num(d_hi),
                    "wilcoxon_p": wp,
                }
            )
        p1_vs_p1r_csv = load_dir / "p1_vs_p1r.csv"
        with p1_vs_p1r_csv.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(h3_rows[0].keys()))
            writer.writeheader()
            writer.writerows(h3_rows)
        if print_table:
            _print_h3_pair_table(h3_rows, load_label)

    return summary_rows


def run_comparison(
    *,
    policies: list[str],
    loads: list[str] | None = None,
    seeds: int = 5,
    base_seed: int = 2026,
    duration_s: float = 1800.0,
    warmup_s: float = 120.0,
    arrival_interval_s: float = 14.0,
    max_open_orders: int = 500,
    robot_rule: str = "earliest_finish",
    out_root: Path = Path("results"),
    gwo_population: int = 10,
    gwo_iterations: int = 12,
    gwo_time_budget_s: float = 1.5,
    gwo_budget_mode: str = "iterations",
    gwo_max_evaluations: int | None = None,
    gwo_max_orders_in_plan: int = 40,
    gwo_horizon_s: float = 120.0,
    replan_interval_s: float = 30.0,
    starvation_guard_s: float | None = None,
    disruptions: str = "none",
    jobs: int | None = None,
    print_table: bool = True,
) -> Path:
    """Execute headless paired comparison across loads, seeds, & policies and save artifacts."""
    for p in policies:
        if p not in POLICIES:
            raise ValueError(f"Unknown policy '{p}'. Available: {', '.join(POLICIES.keys())}")
    if gwo_budget_mode not in ("wall", "iterations"):
        raise ValueError(f"Unknown gwo_budget_mode '{gwo_budget_mode}'. Expected 'wall' or 'iterations'.")
    if disruptions not in ("none", "standard"):
        raise ValueError(f"Unknown disruptions '{disruptions}'. Expected 'none' or 'standard'.")
    disruption_scenario: str | None = None if disruptions == "none" else disruptions

    multi_load_mode = loads is not None and len(loads) > 0
    if multi_load_mode:
        load_entries: list[tuple[str, float]] = []
        assert loads is not None
        for name in loads:
            if name not in LOAD_PRESETS:
                raise ValueError(f"Unknown load preset '{name}'. Available: {', '.join(LOAD_PRESETS.keys())}")
            load_entries.append((name, LOAD_PRESETS[name]))
    else:
        load_entries = [(f"custom_{arrival_interval_s:g}s", arrival_interval_s)]

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(out_root) / f"compare_{ts}"
    suffix = 1
    while out_dir.exists():
        out_dir = Path(out_root) / f"compare_{ts}_{suffix}"
        suffix += 1
    out_dir.mkdir(parents=True, exist_ok=True)

    seed_list = [base_seed + i for i in range(seeds)]
    tick_s = 0.2
    total_ticks = max(1, int(round(duration_s / tick_s)))
    eff_warmup_s = min(warmup_s, duration_s * 0.25) if duration_s <= warmup_s else warmup_s
    eff_jobs = max(1, jobs if jobs is not None else max(1, (os.cpu_count() or 2) - 1))

    work_specs: list[dict[str, Any]] = []
    for load_name, arr_s in load_entries:
        for seed in seed_list:
            for policy in policies:
                work_specs.append(
                    {
                        "load_name": load_name,
                        "arrival_interval_s": arr_s,
                        "seed": seed,
                        "policy": policy,
                        "tick_s": tick_s,
                        "total_ticks": total_ticks,
                        "eff_warmup_s": eff_warmup_s,
                        "max_open_orders": max_open_orders,
                        "robot_rule": robot_rule,
                        "gwo_population": gwo_population,
                        "gwo_iterations": gwo_iterations,
                        "gwo_time_budget_s": gwo_time_budget_s,
                        "gwo_budget_mode": gwo_budget_mode,
                        "gwo_max_evaluations": gwo_max_evaluations,
                        "gwo_max_orders_in_plan": gwo_max_orders_in_plan,
                        "gwo_horizon_s": gwo_horizon_s,
                        "replan_interval_s": replan_interval_s,
                        "starvation_guard_s": starvation_guard_s,
                        "disruption_scenario": disruption_scenario,
                    }
                )

    t0_all = perf_counter()
    if eff_jobs == 1 or len(work_specs) <= 1:
        raw_results = [_execute_single_run(spec) for spec in work_specs]
    else:
        workers = min(eff_jobs, len(work_specs))
        with ProcessPoolExecutor(max_workers=workers) as pool:
            raw_results = list(pool.map(_execute_single_run, work_specs))
    total_wall_s = round(perf_counter() - t0_all, 3)

    by_load: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in load_entries}
    for res in raw_results:
        by_load[res["load_name"]].append(res)

    all_summary_rows: list[dict[str, Any]] = []
    for load_name, arr_s in load_entries:
        target_dir = (out_dir / load_name) if multi_load_mode else out_dir
        load_summary = _summarize_load(
            load_name=load_name,
            arrival_interval_s=arr_s,
            load_dir=target_dir,
            policies=policies,
            seed_list=seed_list,
            results_for_load=by_load[load_name],
            duration_s=duration_s,
            print_table=print_table,
        )
        all_summary_rows.extend(load_summary)

    if multi_load_mode and all_summary_rows:
        summary_all_csv = out_dir / "summary_all.csv"
        fields = list(all_summary_rows[0].keys())
        with summary_all_csv.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields)
            writer.writeheader()
            writer.writerows(all_summary_rows)

    config_payload = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "policies": policies,
        "loads": {name: arr_s for name, arr_s in load_entries},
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
        "gwo_budget_mode": gwo_budget_mode,
        "gwo_max_evaluations": gwo_max_evaluations,
        "gwo_max_orders_in_plan": gwo_max_orders_in_plan,
        "gwo_horizon_s": gwo_horizon_s,
        "replan_interval_s": replan_interval_s,
        "starvation_guard_s": starvation_guard_s,
        "disruptions": disruptions,
        "jobs": eff_jobs,
        "total_wall_s": total_wall_s,
    }
    (out_dir / "config.json").write_text(json.dumps(config_payload, indent=2), encoding="utf-8")

    if print_table:
        print(f"\nAll comparison outputs written to: {out_dir.resolve()} (total wall: {total_wall_s:.1f}s, jobs={eff_jobs})")

    return out_dir


def _print_console_table(
    policies: list[str],
    summary_rows: list[dict[str, Any]],
    load_dir: Path,
    load_label: str,
    crn_all_ok: bool,
    dis_all_ok: bool = True,
) -> None:
    lookup = {(r["policy"], r["metric"]): r for r in summary_rows}
    header = (
        f"{'Policy':<7} {'MeanComp(s)':>15} {'DiffVsB1(s)':>15} {'WilcP':>8} "
        f"{'P95(s)':>9} {'OpenEnd':>8} {'Thrpt(/h)':>10} {'LateRate':>9} "
        f"{'PlanWall(ms)':>13} {'Evals':>8}"
    )
    print(
        f"\n=== Load: {load_label} | CRN paired: {'OK' if crn_all_ok else 'MISMATCH'} "
        f"| Disruptions paired: {'OK' if dis_all_ok else 'MISMATCH'} ==="
    )
    print("=" * len(header))
    print(header)
    print("-" * len(header))
    for pol in policies:
        mc = lookup[(pol, "mean_completion_s")]
        p95 = lookup[(pol, "p95_completion_s")]
        op = lookup[(pol, "open_at_end")]
        th = lookup[(pol, "throughput_per_hour")]
        lr = lookup[(pol, "late_rate")]
        pw = lookup[(pol, "mean_decision_wall_ms")]
        ev = lookup[(pol, "total_evaluations")]
        mc_str = f"{mc['mean']}±{mc['ci95_half']}" if mc["mean"] else "n/a"
        diff_str = (
            f"{mc['diff_vs_B1_mean']}±{mc['diff_vs_B1_ci95_half']}"
            if mc["diff_vs_B1_mean"] not in ("", "n/a")
            else "n/a"
        )
        wp = str(mc["wilcoxon_p_vs_B1"])
        print(
            f"{pol:<7} {mc_str:>15} {diff_str:>15} {wp:>8} "
            f"{p95['mean'] or 'n/a':>9} {op['mean'] or 'n/a':>8} {th['mean'] or 'n/a':>10} "
            f"{lr['mean'] or 'n/a':>9} {pw['mean'] or '0.0':>13} {ev['mean'] or '0.0':>8}"
        )
    print("=" * len(header))
    print(f"Load outputs: {load_dir.resolve()}")


def _print_h3_pair_table(h3_rows: list[dict[str, Any]], load_label: str) -> None:
    header = (
        f"{'Metric':<28} {'P1':>16} {'P1r':>16} {'Diff (P1-P1r)':>18} {'Wilcoxon p':>11}"
    )
    print(f"\n--- H3 Paired Comparison (P1 - P1r) | {load_label} ---")
    print(header)
    print("-" * len(header))
    for r in h3_rows:
        p1_s = f"{r['P1_mean']}±{r['P1_ci95_half']}" if r["P1_mean"] else "n/a"
        p1r_s = f"{r['P1r_mean']}±{r['P1r_ci95_half']}" if r["P1r_mean"] else "n/a"
        diff_s = (
            f"{r['diff_P1_minus_P1r_mean']}±{r['diff_ci95_half']}"
            if r["diff_P1_minus_P1r_mean"]
            else "n/a"
        )
        print(f"{r['metric']:<28} {p1_s:>16} {p1r_s:>16} {diff_s:>18} {str(r['wilcoxon_p']):>11}")
    print("-" * len(header))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    default_jobs = max(1, (os.cpu_count() or 2) - 1)
    parser = argparse.ArgumentParser(
        description="Headless paired comparison runner for WareTwin decision policies."
    )
    parser.add_argument(
        "--policies",
        nargs="+",
        default=["B1", "B2", "B3", "P1"],
        help="Policies to evaluate (default: B1 B2 B3 P1).",
    )
    parser.add_argument(
        "--loads",
        "--load",
        dest="loads",
        nargs="+",
        choices=list(LOAD_PRESETS.keys()),
        default=None,
        help="Load presets to evaluate: calm (25s), high (20s), extreme (8s). May pass multiple.",
    )
    parser.add_argument("--seeds", type=int, default=5, help="Number of paired seeds (default: 5).")
    parser.add_argument("--base-seed", type=int, default=2026, help="First seed value (default: 2026).")
    parser.add_argument("--duration-s", type=float, default=1800.0, help="Simulation horizon in seconds (default: 1800).")
    parser.add_argument("--warmup-s", type=float, default=120.0, help="Warmup duration in seconds (default: 120).")
    parser.add_argument("--arrival-interval-s", type=float, default=14.0, help="Order arrival interval when --loads is not set (default: 14).")
    parser.add_argument("--max-open-orders", type=int, default=500, help="Open-order cap (default: 500 for unthrottled CRN).")
    parser.add_argument("--robot-rule", default="earliest_finish", choices=["earliest_finish", "first_idle"])
    parser.add_argument("--out", type=Path, default=Path("results"), help="Output directory root (default: results/).")
    parser.add_argument("--gwo-population", type=int, default=10)
    parser.add_argument("--gwo-iterations", type=int, default=12)
    parser.add_argument("--gwo-time-budget-s", type=float, default=1.5)
    parser.add_argument(
        "--gwo-budget-mode",
        choices=["wall", "iterations"],
        default="iterations",
        help="GWO stopping mode: 'iterations' (deterministic, default for experiments) or 'wall'.",
    )
    parser.add_argument("--gwo-max-evaluations", type=int, default=None)
    parser.add_argument("--gwo-max-orders-in-plan", type=int, default=40)
    parser.add_argument("--gwo-horizon-s", type=float, default=120.0)
    parser.add_argument("--replan-interval-s", type=float, default=30.0)
    parser.add_argument("--starvation-guard-s", type=float, default=None)
    parser.add_argument(
        "--disruptions",
        choices=["none", "standard"],
        default="none",
        help="Disruption scenario: 'none' (default) or 'standard' (600s belt, 900s 2 robots, 1200s packer).",
    )
    parser.add_argument("--jobs", type=int, default=default_jobs, help=f"Parallel worker processes (default: {default_jobs}).")
    parser.add_argument("--quick", action="store_true", help="Smoke-test mode: 2 seeds, 600 s.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> Path:
    args = parse_args(argv)
    seeds = 2 if args.quick else args.seeds
    duration_s = 600.0 if args.quick else args.duration_s
    return run_comparison(
        policies=args.policies,
        loads=args.loads,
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
        gwo_budget_mode=args.gwo_budget_mode,
        gwo_max_evaluations=args.gwo_max_evaluations,
        gwo_max_orders_in_plan=args.gwo_max_orders_in_plan,
        gwo_horizon_s=args.gwo_horizon_s,
        replan_interval_s=args.replan_interval_s,
        starvation_guard_s=args.starvation_guard_s,
        disruptions=args.disruptions,
        jobs=args.jobs,
    )


if __name__ == "__main__":
    main()
