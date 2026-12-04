"""Optional NVIDIA Warp CUDA (RTX 5070 sm_120) Batch Evaluation Lab Service.

Executes real GPU-accelerated batched Equation 1 J(X,t) + safe conveyor headway
feasibility evaluation and GWO wolf updates on the local NVIDIA GPU, verifying
strict numerical & feasibility parity against the deterministic CPU reference.

IMPORTANT: The authoritative live simulation (`packages/warehouse_core`) remains
100% deterministic CPU Python; this service powers interactive GPU compute
benchmarking and large-batch surrogate/Monte-Carlo analysis.
"""
from __future__ import annotations

import math
from pathlib import Path
import time
from typing import Any

DESKTOP_ROOT = Path(__file__).resolve().parents[1]
WARP_CACHE_DIR = DESKTOP_ROOT / "results" / "warp_cache"

_KERNELS_READY = False
_WP = None
_NP = None
_OBJ_KERNEL = None
_GWO_KERNEL = None


def _ensure_warp():
    global _KERNELS_READY, _WP, _NP, _OBJ_KERNEL, _GWO_KERNEL
    if _KERNELS_READY:
        return _WP, _NP, _OBJ_KERNEL, _GWO_KERNEL

    import numpy as np  # type: ignore
    import warp as wp  # type: ignore

    WARP_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    wp.config.kernel_cache_dir = str(WARP_CACHE_DIR)
    wp.init()
    if not wp.is_cuda_available():
        raise RuntimeError("NVIDIA CUDA device not available for Warp.")

    @wp.kernel
    def eval_batched_objective_j(
        priority_keys: wp.array2d(dtype=wp.float32),
        item_order_idx: wp.array(dtype=wp.int32),
        item_ready_s: wp.array(dtype=wp.float32),
        item_transit_s: wp.array(dtype=wp.float32),
        order_arrival_s: wp.array(dtype=wp.float32),
        order_pack_s: wp.array(dtype=wp.float32),
        n_items: int,
        n_orders: int,
        headway_s: float,
        out_scores: wp.array(dtype=wp.float32),
        out_violations: wp.array(dtype=wp.int32),
    ):
        cand = wp.tid()
        prev_entry = float(-1.0e9)
        violations = int(0)

        # Rank-ordered evaluation of conveyor entry times and headway check
        for rank in range(n_items):
            best_idx = int(-1)
            for j in range(n_items):
                k = priority_keys[cand, j]
                smaller = int(0)
                for m in range(n_items):
                    km = priority_keys[cand, m]
                    if km < k or (km == k and m < j):
                        smaller += 1
                if smaller == rank:
                    best_idx = j
            if best_idx >= 0:
                entry = float(item_ready_s[best_idx])
                if prev_entry + headway_s > entry:
                    entry = prev_entry + headway_s
                if entry < prev_entry + headway_s - 1.0e-4:
                    violations += 1
                prev_entry = entry

        # Accumulate exact Equation 1 J(X, t) over orders
        sum_c = float(0.0)
        for oid in range(n_orders):
            max_arr = float(0.0)
            prev_e = float(-1.0e9)
            for rank in range(n_items):
                chosen = int(-1)
                for j in range(n_items):
                    k = priority_keys[cand, j]
                    smaller = int(0)
                    for m in range(n_items):
                        km = priority_keys[cand, m]
                        if km < k or (km == k and m < j):
                            smaller += 1
                    if smaller == rank:
                        chosen = j
                if chosen >= 0:
                    e = float(item_ready_s[chosen])
                    if prev_e + headway_s > e:
                        e = prev_e + headway_s
                    prev_e = e
                    if item_order_idx[chosen] == oid:
                        arr = e + float(item_transit_s[chosen])
                        if arr > max_arr:
                            max_arr = arr
            c_hat = max_arr + float(order_pack_s[oid])
            sum_c += c_hat - float(order_arrival_s[oid])

        out_scores[cand] = sum_c / float(max(1, n_orders))
        out_violations[cand] = violations

    @wp.kernel
    def gwo_position_update(
        positions: wp.array2d(dtype=wp.float32),
        alpha: wp.array(dtype=wp.float32),
        beta: wp.array(dtype=wp.float32),
        delta: wp.array(dtype=wp.float32),
        r1a: wp.array2d(dtype=wp.float32),
        r2a: wp.array2d(dtype=wp.float32),
        r1b: wp.array2d(dtype=wp.float32),
        r2b: wp.array2d(dtype=wp.float32),
        r1d: wp.array2d(dtype=wp.float32),
        r2d: wp.array2d(dtype=wp.float32),
        a_coeff: float,
        out_positions: wp.array2d(dtype=wp.float32),
    ):
        w, d = wp.tid()
        x = positions[w, d]
        A1 = 2.0 * a_coeff * r1a[w, d] - a_coeff
        C1 = 2.0 * r2a[w, d]
        X1 = alpha[d] - A1 * wp.abs(C1 * alpha[d] - x)

        A2 = 2.0 * a_coeff * r1b[w, d] - a_coeff
        C2 = 2.0 * r2b[w, d]
        X2 = beta[d] - A2 * wp.abs(C2 * beta[d] - x)

        A3 = 2.0 * a_coeff * r1d[w, d] - a_coeff
        C3 = 2.0 * r2d[w, d]
        X3 = delta[d] - A3 * wp.abs(C3 * delta[d] - x)

        nx = (X1 + X2 + X3) / 3.0
        out_positions[w, d] = wp.clamp(nx, 0.0, 1.0)

    _WP = wp
    _NP = np
    _OBJ_KERNEL = eval_batched_objective_j
    _GWO_KERNEL = gwo_position_update
    _KERNELS_READY = True
    return _WP, _NP, _OBJ_KERNEL, _GWO_KERNEL


def _cpu_reference_objective(
    keys, item_order_idx, item_ready_s, item_transit_s, order_arrival_s, order_pack_s, headway_s
):
    n_cand, n_items = keys.shape
    n_orders = len(order_arrival_s)
    scores = []
    violations = 0
    for c in range(n_cand):
        order_idx_sorted = sorted(range(n_items), key=lambda j: (float(keys[c, j]), j))
        prev_e = -1.0e9
        max_arr = [0.0] * n_orders
        for j in order_idx_sorted:
            e = float(item_ready_s[j])
            if prev_e + headway_s > e:
                e = prev_e + headway_s
            if e < prev_e + headway_s - 1e-4:
                violations += 1
            prev_e = e
            oid = int(item_order_idx[j])
            arr = e + float(item_transit_s[j])
            if arr > max_arr[oid]:
                max_arr[oid] = arr
        j_val = sum((max_arr[o] + float(order_pack_s[o]) - float(order_arrival_s[o])) for o in range(n_orders)) / max(1, n_orders)
        scores.append(j_val)
    return scores, violations


def run_warp_gpu_benchmark(
    snapshot: dict[str, Any] | None = None,
    batch_sizes: list[int] | None = None,
) -> dict[str, Any]:
    """Run real paired CPU vs RTX 5070 NVIDIA Warp GPU benchmarks on the active simulation cohort."""
    wp, np, obj_kernel, gwo_kernel = _ensure_warp()
    device = wp.get_cuda_device(0)
    sizes = batch_sizes or [8, 32, 128, 512, 1024, 2048, 4096]
    sizes = [max(4, min(8192, int(b))) for b in sizes]

    # Extract real open-order cohort from active simulation if available, else realistic 4-zone cohort
    orders_raw = []
    items_raw = []
    headway_s = 1.6
    belt_speed = 2.0
    pack_base = 8.0
    pack_per_item = 2.0
    cohort_source = "Synthetic 4-Zone Fallback Cohort (no open orders in current frame)"

    if snapshot:
        cfg = snapshot.get("config", {})
        belt_speed = max(0.5, float(cfg.get("belt_speed_mps", 2.0)))
        headway_s = (float(cfg.get("carrier_length_m", 1.2)) + float(cfg.get("safe_gap_m", 2.0))) / belt_speed
        pack_base = float(cfg.get("packing_s", 8.0))
        pack_per_item = float(cfg.get("packing_per_item_s", 2.0))
        open_orders = [o for o in snapshot.get("orders", []) if o.get("status") != "COMPLETED"][:12]
        if open_orders:
            order_map = {o["id"]: idx for idx, o in enumerate(open_orders)}
            items_by_id = {it["id"]: it for it in snapshot.get("items", [])}
            tasks_by_item = {t["item_id"]: t for t in snapshot.get("tasks", [])}
            for o in open_orders:
                n_it = max(1, len(o.get("item_ids", [])))
                orders_raw.append((float(o.get("arrival_s", 0.0)), pack_base + pack_per_item * n_it))
            for o in open_orders:
                oid = order_map[o["id"]]
                for item_id in o.get("item_ids", []):
                    if len(items_raw) >= 32:
                        break
                    it = items_by_id.get(item_id, {})
                    t = tasks_by_item.get(item_id, {})
                    now_s = float(snapshot.get("time_s", 0.0))
                    rdy = float(t.get("ready_s") or (now_s + float(t.get("route_distance_m") or 24.0) / max(0.5, float(cfg.get("robot_speed_mps", 2.0))) + 4.0))
                    transit = max(20.0, float(cfg.get("belt_length_m", 523.7)) * 0.45 / belt_speed)
                    items_raw.append((oid, rdy, transit))
            if items_raw:
                cohort_source = f"Live Simulation Session ({snapshot.get('scenario', 'live')} @ t={snapshot.get('time_s', 0)}s)"

    if not orders_raw or not items_raw:
        orders_raw = [(0.0, 14.0), (10.0, 12.0), (20.0, 16.0), (30.0, 12.0), (40.0, 14.0)]
        items_raw = [
            (0, 18.0, 140.0), (0, 24.0, 110.0), (0, 31.0, 88.0),
            (1, 22.0, 125.0), (1, 29.0, 95.0),
            (2, 33.0, 150.0), (2, 37.0, 120.0), (2, 41.0, 76.0), (2, 46.0, 132.0),
            (3, 42.0, 118.0), (3, 48.0, 91.0),
            (4, 51.0, 144.0), (4, 56.0, 102.0), (4, 59.0, 84.0),
        ]

    n_orders = len(orders_raw)
    n_items = len(items_raw)

    item_order_np = np.array([x[0] for x in items_raw], dtype=np.int32)
    item_ready_np = np.array([x[1] for x in items_raw], dtype=np.float32)
    item_transit_np = np.array([x[2] for x in items_raw], dtype=np.float32)
    order_arr_np = np.array([x[0] for x in orders_raw], dtype=np.float32)
    order_pack_np = np.array([x[1] for x in orders_raw], dtype=np.float32)

    d_item_order = wp.array(item_order_np, device=device)
    d_item_ready = wp.array(item_ready_np, device=device)
    d_item_transit = wp.array(item_transit_np, device=device)
    d_order_arr = wp.array(order_arr_np, device=device)
    d_order_pack = wp.array(order_pack_np, device=device)

    rng = np.random.default_rng(2026)

    # Warmup / JIT timing
    t_jit0 = time.perf_counter()
    warm_keys = rng.random((8, n_items), dtype=np.float32)
    d_warm = wp.array(warm_keys, device=device)
    d_ws = wp.zeros(8, dtype=wp.float32, device=device)
    d_wv = wp.zeros(8, dtype=wp.int32, device=device)
    wp.launch(
        obj_kernel,
        dim=8,
        inputs=[d_warm, d_item_order, d_item_ready, d_item_transit, d_order_arr, d_order_pack, n_items, n_orders, float(headway_s), d_ws, d_wv],
        device=device,
    )
    wp.synchronize()
    jit_ms = round((time.perf_counter() - t_jit0) * 1000.0, 2)

    batch_results = []
    for B in sizes:
        keys = rng.random((B, n_items), dtype=np.float32)

        t_cpu0 = time.perf_counter()
        cpu_scores, cpu_viol = _cpu_reference_objective(
            keys, item_order_np, item_ready_np, item_transit_np, order_arr_np, order_pack_np, headway_s
        )
        cpu_ms = (time.perf_counter() - t_cpu0) * 1000.0

        t_h2d0 = time.perf_counter()
        d_keys = wp.array(keys, device=device)
        d_scores = wp.zeros(B, dtype=wp.float32, device=device)
        d_viols = wp.zeros(B, dtype=wp.int32, device=device)
        wp.synchronize()
        h2d_ms = (time.perf_counter() - t_h2d0) * 1000.0

        t_k0 = time.perf_counter()
        wp.launch(
            obj_kernel,
            dim=B,
            inputs=[d_keys, d_item_order, d_item_ready, d_item_transit, d_order_arr, d_order_pack, n_items, n_orders, float(headway_s), d_scores, d_viols],
            device=device,
        )
        wp.synchronize()
        kernel_ms = (time.perf_counter() - t_k0) * 1000.0

        t_d2h0 = time.perf_counter()
        gpu_scores = d_scores.numpy()
        gpu_viol = int(d_viols.numpy().sum())
        d2h_ms = (time.perf_counter() - t_d2h0) * 1000.0

        # Determinism check (replay 2nd launch)
        d_scores2 = wp.zeros(B, dtype=wp.float32, device=device)
        d_viols2 = wp.zeros(B, dtype=wp.int32, device=device)
        wp.launch(
            obj_kernel,
            dim=B,
            inputs=[d_keys, d_item_order, d_item_ready, d_item_transit, d_order_arr, d_order_pack, n_items, n_orders, float(headway_s), d_scores2, d_viols2],
            device=device,
        )
        wp.synchronize()
        deterministic_replay = bool(np.array_equal(gpu_scores, d_scores2.numpy()))

        cpu_arr = np.array(cpu_scores, dtype=np.float64)
        max_abs_err = float(np.max(np.abs(cpu_arr - gpu_scores.astype(np.float64))))
        gpu_best_idx = int(np.argmin(gpu_scores))
        best_parity = bool(max_abs_err <= 1e-3 and abs(float(cpu_arr[gpu_best_idx]) - float(np.min(cpu_arr))) <= 1e-3)
        gpu_total_ms = h2d_ms + kernel_ms + d2h_ms

        batch_results.append(
            {
                "batch_candidates": B,
                "cpu_ms": round(cpu_ms, 3),
                "gpu_h2d_ms": round(h2d_ms, 3),
                "gpu_kernel_ms": round(kernel_ms, 3),
                "gpu_d2h_ms": round(d2h_ms, 3),
                "gpu_total_ms": round(gpu_total_ms, 3),
                "net_speedup_x": round(cpu_ms / max(gpu_total_ms, 1e-6), 2),
                "max_abs_score_err_s": round(max_abs_err, 6),
                "cpu_violations": int(cpu_viol),
                "gpu_violations": int(gpu_viol),
                "best_candidate_parity": best_parity,
                "gpu_deterministic_replay": deterministic_replay,
                "best_j_score_s": round(float(np.min(gpu_scores)), 2),
            }
        )

    # Also benchmark GWO position update at pop=4096, dim=64
    pop, dim = 4096, 64
    pos = rng.random((pop, dim), dtype=np.float32)
    alpha = rng.random(dim, dtype=np.float32)
    beta = rng.random(dim, dtype=np.float32)
    delta = rng.random(dim, dtype=np.float32)
    r1a, r2a = rng.random((pop, dim), dtype=np.float32), rng.random((pop, dim), dtype=np.float32)
    r1b, r2b = rng.random((pop, dim), dtype=np.float32), rng.random((pop, dim), dtype=np.float32)
    r1d, r2d = rng.random((pop, dim), dtype=np.float32), rng.random((pop, dim), dtype=np.float32)
    a_coeff = 1.25

    t_gcpu0 = time.perf_counter()
    x1 = alpha - (2.0 * a_coeff * r1a - a_coeff) * np.abs(2.0 * r2a * alpha - pos)
    x2 = beta - (2.0 * a_coeff * r1b - a_coeff) * np.abs(2.0 * r2b * beta - pos)
    x3 = delta - (2.0 * a_coeff * r1d - a_coeff) * np.abs(2.0 * r2d * delta - pos)
    cpu_gwo = np.clip((x1 + x2 + x3) / 3.0, 0.0, 1.0)
    gwo_cpu_ms = (time.perf_counter() - t_gcpu0) * 1000.0

    t_ggpu0 = time.perf_counter()
    d_out = wp.zeros((pop, dim), dtype=wp.float32, device=device)
    wp.launch(
        gwo_kernel,
        dim=(pop, dim),
        inputs=[
            wp.array(pos, device=device),
            wp.array(alpha, device=device),
            wp.array(beta, device=device),
            wp.array(delta, device=device),
            wp.array(r1a, device=device),
            wp.array(r2a, device=device),
            wp.array(r1b, device=device),
            wp.array(r2b, device=device),
            wp.array(r1d, device=device),
            wp.array(r2d, device=device),
            float(a_coeff),
            d_out,
        ],
        device=device,
    )
    wp.synchronize()
    gpu_gwo = d_out.numpy()
    gwo_gpu_ms = (time.perf_counter() - t_ggpu0) * 1000.0

    return {
        "device": {
            "name": getattr(device, "name", "CUDA:0"),
            "arch": f"sm_{getattr(device, 'arch', 0)}",
            "sm_count": int(getattr(device, "sm_count", 0)),
            "warp_version": getattr(wp, "__version__", "unknown"),
            "jit_warmup_ms": jit_ms,
        },
        "cohort": {
            "source": cohort_source,
            "orders": n_orders,
            "items": n_items,
            "headway_s": round(headway_s, 3),
        },
        "batched_objective_j": batch_results,
        "gwo_update_4096x64": {
            "cpu_numpy_ms": round(gwo_cpu_ms, 3),
            "gpu_total_ms": round(gwo_gpu_ms, 3),
            "net_speedup_x": round(gwo_cpu_ms / max(gwo_gpu_ms, 1e-6), 2),
            "max_abs_err": float(round(float(np.max(np.abs(cpu_gwo - gpu_gwo))), 8)),
        },
    }
