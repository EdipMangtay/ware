"""Tests for headless comparison runner and simulation/wall-clock metrics."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import sys

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from engine import SimCarrier, SimConfig, WarehouseSimulator
from experiments.metrics import compute_metrics
from experiments.run_compare import main as run_compare_main
from planning import build_schedule, collect_decision_ids, default_sequences, run_gwo
from policies import POLICIES, SequencePolicy, make_policy
from topology import WarehouseTopology

EXPECTED_RUN_COLUMNS = {
    "load",
    "arrival_interval_s",
    "seed",
    "policy",
    "crn_paired",
    "run_wall_s",
    "warmup_s",
    "sim_time_s",
    "generated",
    "completed",
    "open_at_end",
    "open_at_end_mean_age_s",
    "mean_completion_s",
    "median_completion_s",
    "p95_completion_s",
    "late_rate",
    "throughput_per_hour",
    "mean_consolidation_wait_s",
    "mean_buffer_wait_s",
    "plan_count",
    "plans_accepted",
    "total_evaluations",
    "mean_decision_wall_ms",
    "total_decision_wall_ms",
}


def test_compute_metrics_excludes_warmup_and_separates_wall_clock():
    topo = WarehouseTopology()
    sim = WarehouseSimulator(topo, SimConfig(policy="B1", seed=2026))
    sim.step(3000)  # 600 s

    m = compute_metrics(sim, warmup_s=120.0)
    post_warmup = [o for o in sim.orders.values() if o.arrival_s > 120.0]
    assert m["generated"] == len(post_warmup)
    assert m["completed"] + m["open_at_end"] == m["generated"]
    assert m["completed"] >= 1
    assert m["mean_completion_s"] is not None and m["mean_completion_s"] > 0
    assert m["median_completion_s"] is not None
    assert m["p95_completion_s"] is not None and m["p95_completion_s"] >= m["median_completion_s"]
    assert m["throughput_per_hour"] > 0
    assert m["mean_buffer_wait_s"] is not None and m["mean_buffer_wait_s"] >= 0
    assert m["mean_consolidation_wait_s"] is not None and m["mean_consolidation_wait_s"] >= 0
    assert m["mean_decision_wall_ms"] == 0.0
    assert m["plans_accepted"] == 0


def test_run_compare_quick_creates_all_four_artifacts(tmp_path: Path):
    out_dir = run_compare_main(
        ["--policies", "B1", "B2", "--quick", "--out", str(tmp_path)]
    )
    assert out_dir.is_dir()

    runs_csv = out_dir / "runs.csv"
    summary_csv = out_dir / "summary.csv"
    config_json = out_dir / "config.json"
    boxplot_png = out_dir / "completion_boxplot.png"

    assert runs_csv.is_file()
    assert summary_csv.is_file()
    assert config_json.is_file()
    assert boxplot_png.is_file()
    assert boxplot_png.stat().st_size > 1000

    with runs_csv.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 4  # 2 seeds x 2 policies
    assert EXPECTED_RUN_COLUMNS.issubset(set(rows[0].keys()))
    assert {r["policy"] for r in rows} == {"B1", "B2"}

    with summary_csv.open("r", encoding="utf-8", newline="") as fh:
        summary_rows = list(csv.DictReader(fh))
    assert len(summary_rows) > 0
    assert {"policy", "metric", "mean", "ci95_low", "ci95_high", "diff_vs_B1_mean", "wilcoxon_p_vs_B1"}.issubset(
        set(summary_rows[0].keys())
    )

    cfg = json.loads(config_json.read_text(encoding="utf-8"))
    assert cfg["policies"] == ["B1", "B2"]
    assert len(cfg["seeds"]) == 2
    assert cfg["duration_s"] == 600.0
    assert cfg["max_open_orders"] == 500
    assert cfg["gwo_budget_mode"] == "iterations"
    assert "python_version" in cfg
    assert "platform" in cfg
    assert "timestamp" in cfg


def test_gwo_iterations_mode_reproducible_metrics_and_evaluations():
    """Two identical headless P1 runs (seed 2026, 600 s, iterations mode) match exactly."""
    topo = WarehouseTopology()
    cfg = SimConfig(
        policy="P1",
        robot_rule="earliest_finish",
        seed=2026,
        max_open_orders=500,
        gwo_budget_mode="iterations",
        gwo_population=6,
        gwo_iterations=3,
        gwo_horizon_s=100.0,
        replan_interval_s=90.0,
    )
    sim1 = WarehouseSimulator(topo, cfg)
    sim2 = WarehouseSimulator(topo, cfg)
    sim1.step(3000)  # 600 s
    sim2.step(3000)

    m1 = compute_metrics(sim1, warmup_s=120.0)
    m2 = compute_metrics(sim2, warmup_s=120.0)

    assert m1["total_evaluations"] > 0
    assert m1["total_evaluations"] == m2["total_evaluations"]
    for key in m1:
        if "wall_ms" in key:
            continue
        assert m1[key] == m2[key], f"Mismatch in metric {key}: {m1[key]} vs {m2[key]}"


def test_gwo_max_evaluations_and_max_orders_in_plan():
    topo = WarehouseTopology()
    sim = WarehouseSimulator(
        topo,
        SimConfig(auto_orders=False, initial_orders=False, seed=2026),
    )
    for i in range(10):
        sim.time_s = float(i * 5.0)
        sim.add_order(["Z1", "Z2"])

    task_ids, item_ids = collect_decision_ids(sim, max_orders_in_plan=3)
    oldest_three = {"O0001", "O0002", "O0003"}
    assert {sim.tasks[tid].order_id for tid in task_ids} == oldest_three
    assert {sim.items[iid].order_id for iid in item_ids} == oldest_three

    res = run_gwo(
        sim,
        search_prep=True,
        population_size=10,
        max_iterations=10,
        budget_mode="iterations",
        max_evaluations=5,
        max_orders_in_plan=3,
        horizon_s=80.0,
    )
    assert res.best_plan.feasible
    assert res.evaluations <= 5


def test_starvation_guard_promotes_old_orders_and_preserves_prediction_parity():
    """Starvation guard promotes aged orders first across all policies & SequencePolicy."""
    assert "B2g" in POLICIES and "P1g" in POLICIES

    topo = WarehouseTopology()
    sim = WarehouseSimulator(
        topo,
        SimConfig(
            policy="B2",
            auto_orders=False,
            initial_orders=False,
            starvation_guard_s=100.0,
            seed=2026,
        ),
    )
    # Old order (arrival 0.0, 3 remaining items)
    o_old = sim.add_order(["Z1", "Z2", "Z3"], due_after_s=500.0)
    # Newer order (arrival 50.0, only 1 remaining item -> normally beats o_old under B2!)
    sim.time_s = 50.0
    o_new = sim.add_order(["Z1", "Z2"], due_after_s=120.0)
    sim.items[o_new.item_ids[1]].location = "CONSOLIDATION"

    # At t = 90.0 (age of o_old = 90 < 100): B2 puts o_new first
    sim.time_s = 90.0
    z1_tasks = [sim.tasks[f"T:{o_old.item_ids[0]}"], sim.tasks[f"T:{o_new.item_ids[0]}"]]
    b2 = make_policy("B2")
    assert [t.order_id for t in b2.prioritize_tasks(sim, "Z1", z1_tasks)] == [o_new.id, o_old.id]

    # At t = 100.0 (age of o_old == 100 >= guard): o_old is moved first in B2, P1, and SequencePolicy
    sim.time_s = 100.0
    seq = SequencePolicy(
        prep_priority=[z1_tasks[1].id, z1_tasks[0].id],
        release_priority=[o_new.item_ids[0], o_old.item_ids[0]],
    )
    p1 = make_policy("P1")
    for pol in (b2, p1, seq):
        ordered_t = pol.prioritize_tasks(sim, "Z1", z1_tasks)
        assert ordered_t[0].order_id == o_old.id

    carriers = [
        SimCarrier(id=f"C:{o_new.item_ids[0]}", item_id=o_new.item_ids[0], order_id=o_new.id, zone_id="Z1", task_id=f"T:{o_new.item_ids[0]}"),
        SimCarrier(id=f"C:{o_old.item_ids[0]}", item_id=o_old.item_ids[0], order_id=o_old.id, zone_id="Z1", task_id=f"T:{o_old.item_ids[0]}"),
    ]
    for pol in (b2, p1, seq):
        ordered_c = pol.prioritize_releases(sim, carriers)
        assert ordered_c[0].order_id == o_old.id

    # Verify B2g and P1g activate 300 s guard automatically on SimConfig
    sim_b2g = WarehouseSimulator(topo, SimConfig(policy="B2g", auto_orders=False, initial_orders=False))
    sim_p1g = WarehouseSimulator(topo, SimConfig(policy="P1g", auto_orders=False, initial_orders=False))
    assert sim_b2g.cfg.starvation_guard_s == 300.0
    assert sim_p1g.cfg.starvation_guard_s == 300.0

    # Prediction == execution holds with starvation guard active
    sim_pred = WarehouseSimulator(
        topo,
        SimConfig(
            policy="B1",
            robot_rule="earliest_finish",
            auto_orders=False,
            initial_orders=False,
            starvation_guard_s=20.0,
            seed=2026,
        ),
    )
    sim_pred.add_order(["Z1", "Z2"])
    sim_pred.add_order(["Z3", "Z4"])
    sim_pred.step(120)  # advance 24 s so orders cross the 20 s starvation guard
    sim_pred.add_order(["Z1", "Z3"])
    sim_pred.add_order(["Z2", "Z4"])

    horizon_s = 260.0
    prep, rel = default_sequences(sim_pred, rule="B1")
    plan = build_schedule(sim_pred, prep, rel, horizon_s=horizon_s, lookahead_tick_s=sim_pred.cfg.tick_s)
    assert plan.feasible is True
    assert len(plan.completed_in_horizon) >= 2

    sim_pred.step(int(round(horizon_s / sim_pred.cfg.tick_s)))
    for oid in plan.completed_in_horizon:
        assert plan.predicted_completion[oid] == sim_pred.orders[oid].completed_s


def test_parallel_runner_jobs_matches_single_process_and_multi_load(tmp_path: Path):
    """--jobs 2 produces identical non-wall metrics to --jobs 1, and --loads writes summary_all.csv."""
    out1 = run_compare_main(
        ["--policies", "B1", "B2g", "--loads", "calm", "high", "--quick", "--jobs", "1", "--out", str(tmp_path / "j1")]
    )
    out2 = run_compare_main(
        ["--policies", "B1", "B2g", "--loads", "calm", "high", "--quick", "--jobs", "2", "--out", str(tmp_path / "j2")]
    )

    assert (out1 / "summary_all.csv").is_file()
    assert (out2 / "summary_all.csv").is_file()
    for load in ("calm", "high"):
        assert (out1 / load / "runs.csv").is_file()
        assert (out1 / load / "summary.csv").is_file()
        assert (out1 / load / "completion_boxplot.png").is_file()

        with (out1 / load / "runs.csv").open("r", encoding="utf-8", newline="") as f1, (
            out2 / load / "runs.csv"
        ).open("r", encoding="utf-8", newline="") as f2:
            rows1 = list(csv.DictReader(f1))
            rows2 = list(csv.DictReader(f2))
        assert len(rows1) == len(rows2) == 4
        for r1, r2 in zip(rows1, rows2):
            assert r1["crn_paired"] == "True"
            assert r2["crn_paired"] == "True"
            for col in r1:
                if "wall" in col:
                    continue
                assert r1[col] == r2[col], f"Mismatch in {load}/{col}: {r1[col]} vs {r2[col]}"

