"""Multi-Core Parallel Scientific Experiment Engine (ProcessPoolExecutor).

Uses the workstation's full CPU core count (up to 14 cores on Intel Core Ultra 5 245KF)
to execute reproducible, paired multi-seed comparisons across B1, B2, B3, B4, P1, and
H3 simple-repair on the exact same external scenarios and seeds, computing means,
medians, p95, and 95% confidence intervals per Capstone Proposal Section 4.6-4.7.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from io import StringIO
import json
import math
import os
from pathlib import Path
import statistics
import sys
import threading
import time
from typing import Any
import uuid

DESKTOP_ROOT = Path(__file__).resolve().parents[1]
PACKAGES_DIR = DESKTOP_ROOT / "packages"
BACKEND_DIR = DESKTOP_ROOT / "backend"


def _worker_run_single(task: dict[str, Any]) -> dict[str, Any]:
    """Top-level picklable worker executed across independent CPU cores."""
    for p in (str(PACKAGES_DIR), str(BACKEND_DIR), str(DESKTOP_ROOT)):
        if p not in sys.path:
            sys.path.insert(0, p)

    from diagnostics import build_scenario_with_stress, resolve_scenario_path
    from warehouse_core.simulation.engine import Simulation

    t0 = time.perf_counter()
    scenario_path = resolve_scenario_path(DESKTOP_ROOT, task["scenario"])
    if scenario_path is None:
        raise ValueError(f"Unknown scenario: {task['scenario']}")

    scenario = build_scenario_with_stress(
        scenario_path,
        int(task["seed"]),
        warehouse_profile=task["warehouse_profile"],
    )
    sim = Simulation(
        scenario,
        policy=task["policy"],
        algorithm_seed=int(task["algorithm_seed"]),
        search_budget=int(task["search_budget"]),
        time_limit_ms=task.get("time_limit_ms"),
        population_size=task.get("population_size"),
        interruption_mode=task.get("interruption_mode", "replanning"),
        predictor=task.get("predictor", "physical"),
    )
    sim.run()
    wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    snap = sim.snapshot()
    m = snap["metrics"]
    return {
        "arm_id": task["arm_id"],
        "policy": task["policy"],
        "policy_code": snap.get("policy_code", task["policy"]),
        "interruption_mode": task.get("interruption_mode", "replanning"),
        "seed": int(task["seed"]),
        "algorithm_seed": int(task["algorithm_seed"]),
        "scenario": task["scenario"],
        "warehouse_profile": task["warehouse_profile"],
        "wall_ms": wall_ms,
        "sim_time_s": round(float(m.get("time_s", sim.now)), 2),
        "arrived_orders": int(m.get("arrived_orders", 0)),
        "completed_orders": int(m.get("completed_orders", 0)),
        "open_orders": int(m.get("open_orders", 0)),
        "mean_completion_s": m.get("mean_completion_s"),
        "median_completion_s": m.get("median_completion_s"),
        "p95_completion_s": m.get("p95_completion_s"),
        "target_miss_rate": m.get("target_miss_rate"),
        "completed_per_sim_hour": m.get("completed_orders_per_sim_hour"),
        "mean_local_buffer_wait_s": m.get("mean_local_buffer_wait_s"),
        "mean_consolidation_wait_s": m.get("mean_consolidation_wait_s"),
        "mean_packing_queue_wait_s": m.get("mean_packing_queue_wait_s"),
        "mean_decision_ms": round(float(m.get("mean_decision_ms", 0.0)), 3),
        "p95_decision_ms": m.get("p95_decision_ms"),
        "reservation_misses": int(m.get("reservation_misses", 0)),
        "reservation_revisions": int(m.get("reservation_revisions", 0)),
        "plan_changes": int(m.get("plan_changes", 0)),
        "evaluations": int(m.get("evaluations", 0)),
    }


def _ci95_half_width(values: list[float]) -> float | None:
    n = len(values)
    if n < 2:
        return None
    sd = statistics.stdev(values)
    # t-critical 95% two-tailed lookup for small samples, 1.96 for n >= 30
    t_table = {
        2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365,
        9: 2.306, 10: 2.262, 12: 2.201, 15: 2.145, 20: 2.093, 25: 2.064, 30: 2.045,
    }
    t_crit = 1.96
    for k in sorted(t_table):
        if n <= k:
            t_crit = t_table[k]
            break
    return round(t_crit * sd / math.sqrt(n), 3)


def _summarize_experiment(runs: list[dict[str, Any]], arms: list[dict[str, str]]) -> dict[str, Any]:
    by_arm: dict[str, list[dict[str, Any]]] = {a["arm_id"]: [] for a in arms}
    for r in runs:
        by_arm.setdefault(r["arm_id"], []).append(r)

    summary_arms = []
    for a in arms:
        aid = a["arm_id"]
        arm_runs = sorted(by_arm.get(aid, []), key=lambda x: x["seed"])
        comp = [float(r["mean_completion_s"]) for r in arm_runs if r.get("mean_completion_s") is not None]
        p95s = [float(r["p95_completion_s"]) for r in arm_runs if r.get("p95_completion_s") is not None]
        sla = [float(r["target_miss_rate"]) * 100.0 for r in arm_runs if r.get("target_miss_rate") is not None]
        decs = [float(r["mean_decision_ms"]) for r in arm_runs if r.get("mean_decision_ms") is not None]
        cons_w = [float(r["mean_consolidation_wait_s"]) for r in arm_runs if r.get("mean_consolidation_wait_s") is not None]
        buf_w = [float(r["mean_local_buffer_wait_s"]) for r in arm_runs if r.get("mean_local_buffer_wait_s") is not None]
        open_tot = sum(int(r["open_orders"]) for r in arm_runs)
        comp_tot = sum(int(r["completed_orders"]) for r in arm_runs)

        summary_arms.append(
            {
                "arm_id": aid,
                "label": a["label"],
                "policy": a["policy"],
                "interruption_mode": a["interruption_mode"],
                "n_runs": len(arm_runs),
                "mean_completion_s": round(statistics.mean(comp), 2) if comp else None,
                "median_completion_s": round(statistics.median(comp), 2) if comp else None,
                "ci95_completion_s": _ci95_half_width(comp),
                "p95_completion_s": round(statistics.mean(p95s), 2) if p95s else None,
                "target_miss_pct": round(statistics.mean(sla), 2) if sla else None,
                "mean_decision_ms": round(statistics.mean(decs), 2) if decs else None,
                "mean_consolidation_wait_s": round(statistics.mean(cons_w), 2) if cons_w else None,
                "mean_buffer_wait_s": round(statistics.mean(buf_w), 2) if buf_w else None,
                "completed_orders_total": comp_tot,
                "open_orders_total": open_tot,
            }
        )

    # Paired comparisons (H1: P1 vs B3, H2: P1 vs B4/B2, Baseline: P1 vs B1, H3: P1 vs P1-simple_repair)
    paired_pairs = [
        ("P1_vs_B1", "P1 (Integrated GWO) vs B1 (FIFO)", "gwo_integrated:replanning", "fifo:replanning"),
        ("P1_vs_B2", "H2: P1 (Integrated GWO) vs B2 (Order-Aware)", "gwo_integrated:replanning", "order_aware:replanning"),
        ("P1_vs_B3", "H1: P1 (Integrated GWO) vs B3 (Conveyor GWO)", "gwo_integrated:replanning", "gwo_conveyor:replanning"),
        ("P1_vs_B4", "H2: P1 (Integrated GWO) vs B4 (Local Search)", "gwo_integrated:replanning", "local_search:replanning"),
        ("H3_Replan_vs_Repair", "H3: P1 Replanning vs P1 Simple Repair", "gwo_integrated:replanning", "gwo_integrated:simple_repair"),
    ]
    paired = []
    for key, title, a_id, b_id in paired_pairs:
        a_map = {r["seed"]: r["mean_completion_s"] for r in by_arm.get(a_id, []) if r.get("mean_completion_s") is not None}
        b_map = {r["seed"]: r["mean_completion_s"] for r in by_arm.get(b_id, []) if r.get("mean_completion_s") is not None}
        common = sorted(set(a_map) & set(b_map))
        if not common:
            continue
        diffs = [float(a_map[s]) - float(b_map[s]) for s in common]
        b_vals = [float(b_map[s]) for s in common]
        mean_diff = statistics.mean(diffs)
        pct_change = (mean_diff / max(1e-6, statistics.mean(b_vals))) * 100.0
        wins = sum(1 for d in diffs if d < -1e-6)
        paired.append(
            {
                "id": key,
                "title": title,
                "n_pairs": len(common),
                "mean_diff_s": round(mean_diff, 3),
                "median_diff_s": round(statistics.median(diffs), 3),
                "ci95_diff_s": _ci95_half_width(diffs),
                "pct_change": round(pct_change, 2),
                "p1_wins": wins,
                "note": "Negative diff means primary method completes orders faster.",
            }
        )

    return {"arms": summary_arms, "paired_comparisons": paired}


class ParallelExperimentManager:
    def __init__(self) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self.max_workers = max(1, min(os.cpu_count() or 4, 14))

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._public_view(j) for j in reversed(list(self._jobs.values()))]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(job_id)
            return self._public_view(j) if j else None

    def _public_view(self, job: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def start_experiment(
        self,
        *,
        scenario: str,
        warehouse_profile: str = "large_warehouse_v1",
        policies: list[str] | None = None,
        include_h3_repair: bool = True,
        seeds: int = 5,
        seed_start: int = 1001,
        search_budget: int = 12,
        workers: int | None = None,
    ) -> dict[str, Any]:
        selected_policies = policies or ["fifo", "order_aware", "gwo_conveyor", "local_search", "gwo_integrated"]
        n_seeds = max(1, min(30, int(seeds)))
        n_workers = max(1, min(self.max_workers, int(workers or self.max_workers)))

        label_map = {
            "fifo": "B1 · FIFO",
            "order_aware": "B2 · Order-Aware",
            "gwo_conveyor": "B3 · Conveyor GWO",
            "local_search": "B4 · Integrated Local Search",
            "gwo_integrated": "P1 · Integrated GWO",
        }
        arms = [
            {
                "arm_id": f"{p}:replanning",
                "label": label_map.get(p, p),
                "policy": p,
                "interruption_mode": "replanning",
            }
            for p in selected_policies
        ]
        if include_h3_repair and "gwo_integrated" in selected_policies:
            arms.append(
                {
                    "arm_id": "gwo_integrated:simple_repair",
                    "label": "P1 · Simple Repair (H3)",
                    "policy": "gwo_integrated",
                    "interruption_mode": "simple_repair",
                }
            )

        tasks = []
        for s_idx in range(n_seeds):
            seed = int(seed_start) + s_idx
            for arm in arms:
                tasks.append(
                    {
                        "arm_id": arm["arm_id"],
                        "policy": arm["policy"],
                        "interruption_mode": arm["interruption_mode"],
                        "scenario": scenario,
                        "warehouse_profile": warehouse_profile,
                        "seed": seed,
                        "algorithm_seed": 7000 + s_idx,
                        "search_budget": int(search_budget),
                        "population_size": 4,
                    }
                )

        job_id = uuid.uuid4().hex[:10]
        job = {
            "job_id": job_id,
            "status": "running",
            "scenario": scenario,
            "warehouse_profile": warehouse_profile,
            "seeds": n_seeds,
            "seed_start": seed_start,
            "search_budget": search_budget,
            "workers": n_workers,
            "total_runs": len(tasks),
            "completed_runs": 0,
            "elapsed_s": 0.0,
            "cumulative_cpu_s": 0.0,
            "parallel_speedup_x": 1.0,
            "arms": arms,
            "runs": [],
            "summary": None,
            "error": None,
            "created_at": time.time(),
        }
        with self._lock:
            self._jobs[job_id] = job

        thread = threading.Thread(target=self._run_job_thread, args=(job_id, tasks, arms, n_workers), daemon=True)
        thread.start()
        return self._public_view(job)

    def _run_job_thread(
        self, job_id: str, tasks: list[dict[str, Any]], arms: list[dict[str, str]], n_workers: int
    ) -> None:
        t0 = time.perf_counter()
        runs: list[dict[str, Any]] = []
        try:
            existing_pp = os.environ.get("PYTHONPATH", "")
            needed = os.pathsep.join([str(BACKEND_DIR), str(PACKAGES_DIR), str(DESKTOP_ROOT)])
            if str(BACKEND_DIR) not in existing_pp:
                os.environ["PYTHONPATH"] = f"{needed}{os.pathsep}{existing_pp}" if existing_pp else needed
            with ProcessPoolExecutor(max_workers=n_workers) as pool:
                futures = [pool.submit(_worker_run_single, task) for task in tasks]
                for fut in as_completed(futures):
                    res = fut.result()
                    runs.append(res)
                    elapsed = max(0.001, time.perf_counter() - t0)
                    cum_cpu = sum(r["wall_ms"] for r in runs) / 1000.0
                    with self._lock:
                        job = self._jobs[job_id]
                        job["runs"] = list(runs)
                        job["completed_runs"] = len(runs)
                        job["elapsed_s"] = round(elapsed, 2)
                        job["cumulative_cpu_s"] = round(cum_cpu, 2)
                        job["parallel_speedup_x"] = round(cum_cpu / elapsed, 2)
                        job["summary"] = _summarize_experiment(runs, arms)

            with self._lock:
                job = self._jobs[job_id]
                job["status"] = "completed"
                job["elapsed_s"] = round(time.perf_counter() - t0, 2)
                job["summary"] = _summarize_experiment(runs, arms)
        except Exception as exc:
            with self._lock:
                job = self._jobs[job_id]
                job["status"] = "failed"
                job["error"] = f"{type(exc).__name__}: {exc}"
                job["elapsed_s"] = round(time.perf_counter() - t0, 2)

    def export_job(self, job_id: str, fmt: str) -> tuple[bytes, str, str]:
        job = self.get_job(job_id)
        if not job:
            raise KeyError("unknown experiment job")
        if fmt == "json":
            return (
                json.dumps(job, indent=2).encode("utf-8"),
                "application/json",
                f"waretwin-experiment-{job_id}.json",
            )
        if fmt == "csv":
            buf = StringIO()
            runs = job.get("runs", [])
            if runs:
                writer = csv.DictWriter(buf, fieldnames=list(runs[0].keys()))
                writer.writeheader()
                writer.writerows(runs)
            return (
                buf.getvalue().encode("utf-8"),
                "text/csv; charset=utf-8",
                f"waretwin-experiment-{job_id}.csv",
            )
        raise ValueError(f"unsupported export format: {fmt}")
