"""Benchmark evaluations/sec of build_schedule after 600 s of B1 simulation."""
from __future__ import annotations

from pathlib import Path
import sys
from time import perf_counter

REPO_ROOT = Path(__file__).resolve().parents[1]
SIM_DIR = REPO_ROOT / "simulator"
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from engine import SimConfig, WarehouseSimulator
from planning import build_schedule, default_sequences
from topology import WarehouseTopology


def main() -> None:
    topo = WarehouseTopology()
    sim = WarehouseSimulator(topo, SimConfig(policy="B1", seed=2026))
    sim.step(3000)  # 600 s at tick_s = 0.2 s

    prep, rel = default_sequences(sim, rule="B1")
    # Warm-up
    sample = build_schedule(sim, prep, rel, horizon_s=120.0, lookahead_tick_s=0.4)

    n_evals = 25
    t0 = perf_counter()
    for _ in range(n_evals):
        res = build_schedule(sim, prep, rel, horizon_s=120.0, lookahead_tick_s=0.4)
        assert res.feasible
    elapsed_s = perf_counter() - t0
    ms_per_eval = (elapsed_s / n_evals) * 1000.0
    evals_per_sec = n_evals / elapsed_s

    print(
        f"Benchmark (after 600s B1, open_orders={len([o for o in sim.orders.values() if o.status != 'COMPLETED'])}, "
        f"horizon=120s, lookahead_tick=0.4s):"
    )
    print(f"  Evaluations run : {n_evals}")
    print(f"  Mean time / eval: {ms_per_eval:.2f} ms")
    print(f"  Throughput      : {evals_per_sec:.2f} evals/sec")
    print(f"  Sample J(X, t)  : {sample.J:.2f} s (completed_in_horizon={len(sample.completed_in_horizon)})")


if __name__ == "__main__":
    main()
