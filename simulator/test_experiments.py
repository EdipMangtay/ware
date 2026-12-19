"""Tests for headless comparison runner and simulation/wall-clock metrics."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import sys

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from engine import SimConfig, WarehouseSimulator
from experiments.metrics import compute_metrics
from experiments.run_compare import main as run_compare_main
from topology import WarehouseTopology

EXPECTED_RUN_COLUMNS = {
    "seed",
    "policy",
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
    assert "python_version" in cfg
    assert "platform" in cfg
    assert "timestamp" in cfg
