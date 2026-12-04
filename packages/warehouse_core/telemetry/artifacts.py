"""Reproducible experiment artifacts, environment provenance, atomic manifests, and manifest replay."""
from __future__ import annotations
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
from importlib import metadata as importlib_metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import uuid

from warehouse_core.policies import get_interruption_mode_spec, get_policy_spec

VOLATILE_METRIC_KEYS = frozenset({
    "wall_clock_run_ms",
    "mean_decision_ms",
    "p95_decision_ms",
    "mean_search_decision_ms",
    "p95_search_decision_ms",
    "total_decision_compute_ms",
    "time_separation",
})


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text via sibling temporary file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def atomic_write_json(path: Path, data) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _detect_total_memory_bytes() -> int | None:
    try:
        if hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if isinstance(pages, int) and isinstance(page_size, int) and pages > 0 and page_size > 0:
                return pages * page_size
    except (ValueError, OSError):
        pass
    return None


def _installed_dependencies() -> dict[str, str]:
    deps: dict[str, str] = {}
    try:
        for dist in importlib_metadata.distributions():
            name = dist.metadata.get("Name") or getattr(dist, "name", None)
            if name:
                deps[str(name)] = str(dist.version)
    except Exception:
        pass
    return dict(sorted(deps.items(), key=lambda pair: pair[0].lower()))


def version_info(root: Path) -> dict:
    """Capture git commit, source hash, hardware, OS, Python version, and installed dependencies."""
    def git(*args: str) -> str:
        result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
        return result.stdout.strip() if result.returncode == 0 else "unavailable"

    # Includes uncommitted code so runs from a working tree remain identifiable.
    digest = hashlib.sha256()
    for base in ("packages/warehouse_core", "apps/runner"):
        base_dir = root / base
        if not base_dir.exists():
            continue
        for path in sorted(base_dir.rglob("*.py")):
            digest.update(str(path.relative_to(root)).encode())
            digest.update(path.read_bytes())

    return dict(
        commit=git("rev-parse", "HEAD"),
        dirty=bool(git("status", "--porcelain")),
        core_source_sha256=digest.hexdigest(),
        python=sys.version,
        python_version=platform.python_version(),
        python_implementation=platform.python_implementation(),
        os=dict(
            system=platform.system(),
            release=platform.release(),
            version=platform.version(),
            platform=platform.platform(),
        ),
        hardware=dict(
            machine=platform.machine(),
            processor=platform.processor() or platform.machine(),
            cpu_count_logical=os.cpu_count(),
            memory_total_bytes=_detect_total_memory_bytes(),
        ),
        dependencies=_installed_dependencies(),
        core_version="0.3.0",
    )


def compute_run_key(
    scenario_manifest: dict,
    *,
    policy: str,
    interruption_mode: str,
    predictor: str,
    algorithm_seed: int,
    search_budget: int,
    population_size: int | None,
    time_limit_ms: float | None,
) -> str:
    """Deterministic 16-hex fingerprint of an experiment run specification for duplicate detection & resume."""
    payload = dict(
        scenario=scenario_manifest,
        policy=policy,
        interruption_mode=interruption_mode,
        predictor=predictor,
        algorithm_seed=algorithm_seed,
        search_budget=search_budget,
        population_size=population_size,
        time_limit_ms=time_limit_ms,
    )
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:16]


def make_run_id(
    *,
    scenario_name: str,
    scenario_seed: int,
    algorithm_seed: int,
    policy: str,
    interruption_mode: str,
    predictor: str,
    search_budget: int,
    run_key: str,
    population_size: int | None = None,
    time_limit_ms: float | None = None,
) -> str:
    """Build a unique, readable, filesystem-safe run identifier."""
    parts = [
        scenario_name,
        f"s{scenario_seed}",
        f"a{algorithm_seed}",
        policy,
        interruption_mode,
        predictor,
        f"b{search_budget}",
    ]
    if population_size is not None:
        parts.append(f"p{population_size}")
    if time_limit_ms is not None:
        parts.append(f"tl{int(round(time_limit_ms))}")
    parts.append(run_key[:8])
    return "-".join(parts)


def _serialize_orders(engine) -> list[dict]:
    s = engine.state
    now = engine.now
    rows = []
    for o in s.orders.values():
        arrived_times = [
            s.carriers[f"C:{iid}"].arrived_s
            for iid in o.item_ids
            if f"C:{iid}" in s.carriers and s.carriers[f"C:{iid}"].arrived_s is not None
        ]
        if arrived_times:
            sync_end = o.ready_for_packing_s if o.ready_for_packing_s is not None else now
            cons_wait = round(max(0.0, sync_end - min(arrived_times)), 9)
        else:
            cons_wait = None
        if o.ready_for_packing_s is not None:
            pack_start = o.packing_started_s if o.packing_started_s is not None else now
            pack_wait = round(max(0.0, pack_start - o.ready_for_packing_s), 9)
        else:
            pack_wait = None
        end_s = o.completed_s if o.completed_s is not None else now
        rows.append(
            asdict(o)
            | {
                "finished": o.completed_s is not None,
                "open_age_s": round(now - o.arrival_s, 9) if o.completed_s is None else None,
                "flow_time_s": round(o.completed_s - o.arrival_s, 9) if o.completed_s is not None else None,
                "wait_s": round(end_s - o.arrival_s, 9),
                "admission_wait_s": round((o.admitted_s if o.admitted_s is not None else now) - o.arrival_s, 9),
                "consolidation_wait_s": cons_wait,
                "packing_queue_wait_s": pack_wait,
                "deferral_count": engine.telemetry.order_deferrals.get(o.id, 0),
                "overdue": end_s > o.due_s + 1e-9,
            }
        )
    return rows


def save_run(
    engine,
    directory: Path,
    version: dict,
    *,
    run_id: str | None = None,
    run_key: str | None = None,
    exist_ok: bool = False,
) -> dict:
    """Atomically write all run traces, metrics, and final completion manifest (run.json last)."""
    directory.mkdir(parents=True, exist_ok=exist_ok)
    spec = get_policy_spec(engine.policy)
    mode_spec = get_interruption_mode_spec(getattr(engine, "interruption_mode", "replanning"))
    predictor_name = getattr(engine, "predictor_name", getattr(engine.predictor, "name", "historical"))
    scenario_manifest = engine.scenario.manifest()

    resolved_key = run_key or compute_run_key(
        scenario_manifest,
        policy=spec.id,
        interruption_mode=mode_spec.id,
        predictor=predictor_name,
        algorithm_seed=engine.algorithm_seed,
        search_budget=engine.search_budget,
        population_size=getattr(engine, "population_size", None),
        time_limit_ms=engine.time_limit_ms,
    )
    resolved_id = run_id or make_run_id(
        scenario_name=engine.scenario.name,
        scenario_seed=engine.scenario.scenario_seed,
        algorithm_seed=engine.algorithm_seed,
        policy=spec.id,
        interruption_mode=mode_spec.id,
        predictor=predictor_name,
        search_budget=engine.search_budget,
        run_key=resolved_key,
        population_size=getattr(engine, "population_size", None),
        time_limit_ms=engine.time_limit_ms,
    )

    written_files: list[str] = []

    def write_json(name: str, data) -> None:
        atomic_write_json(directory / name, data)
        written_files.append(name)

    def write_jsonl(name: str, rows: list[dict]) -> None:
        lines = "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows)
        atomic_write_text(directory / name, lines)
        written_files.append(name)

    write_json("interruptions.json", engine.telemetry.interruption_records)
    for name, rows in (
        ("events", engine.telemetry.events),
        ("decisions", engine.telemetry.decisions),
        ("samples", engine.telemetry.samples),
        ("plan_timeline", engine.telemetry.plan_timeline),
        ("reservation_timeline", engine.telemetry.reservation_timeline),
    ):
        write_jsonl(f"{name}.jsonl", rows)

    write_json("orders.json", _serialize_orders(engine))
    metrics = engine.current_metrics()
    write_json("metrics.json", metrics)
    write_json("final_snapshot.json", engine.snapshot())

    checksums = {name: file_sha256(directory / name) for name in sorted(written_files)}

    manifest = dict(scenario_manifest)
    manifest.update(
        manifest_version="2.0",
        status="COMPLETED",
        completed_at_utc=datetime.now(timezone.utc).isoformat(),
        run_id=resolved_id,
        run_key=resolved_key,
        policy=spec.id,
        policy_code=spec.code,
        policy_name=spec.name,
        policy_description=spec.description,
        interruption_mode=mode_spec.id,
        interruption_mode_name=mode_spec.name,
        interruption_mode_description=mode_spec.description,
        predictor=predictor_name,
        algorithm_seed=engine.algorithm_seed,
        search_budget=engine.search_budget,
        population_size=getattr(engine, "population_size", None),
        time_limit_ms=engine.time_limit_ms,
        wall_clock_run_ms=metrics.get("wall_clock_run_ms"),
        version=version,
        artifact_checksums=checksums,
    )
    # Write run.json LAST via atomic replace so presence + COMPLETED status proves complete artifact write.
    atomic_write_json(directory / "run.json", manifest)
    return metrics


def verify_run_artifacts(run_dir: Path) -> tuple[bool, list[str]]:
    """Verify run.json exists, reports COMPLETED, and every checksummed artifact matches its SHA-256."""
    errors: list[str] = []
    manifest_path = run_dir / "run.json"
    if not manifest_path.is_file():
        return False, ["missing run.json"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, [f"unreadable run.json: {exc}"]
    if manifest.get("status") != "COMPLETED":
        errors.append(f"unexpected status: {manifest.get('status')!r}")
    checksums = manifest.get("artifact_checksums")
    if not isinstance(checksums, dict) or not checksums:
        errors.append("missing artifact_checksums in run.json")
        return False, errors
    for name, expected in checksums.items():
        target = run_dir / name
        if not target.is_file():
            errors.append(f"missing artifact: {name}")
            continue
        actual = file_sha256(target)
        if actual != expected:
            errors.append(f"checksum mismatch for {name}: expected {expected}, got {actual}")
    return (len(errors) == 0), errors


def _strip_volatile_decision(decision: dict) -> dict:
    cleaned = dict(decision)
    cleaned.pop("compute_ms", None)
    return cleaned


def _strip_volatile_metrics(metrics: dict) -> dict:
    return {k: v for k, v in metrics.items() if k not in VOLATILE_METRIC_KEYS}


def replay_from_manifest(manifest_path: Path | str) -> dict:
    """Re-execute a saved run.json manifest and verify deterministic trace, order, decision, and KPI parity."""
    from warehouse_core.simulation.engine import Simulation
    from warehouse_core.simulation.scenario import Scenario

    target = Path(manifest_path)
    run_dir = target.parent if target.is_file() else target
    run_json = run_dir / "run.json"
    if not run_json.is_file():
        raise FileNotFoundError(f"manifest not found: {run_json}")

    artifacts_valid, artifact_errors = verify_run_artifacts(run_dir)
    manifest = json.loads(run_json.read_text(encoding="utf-8"))
    scenario = Scenario.from_manifest(manifest)

    engine = Simulation(
        scenario,
        policy=manifest["policy"],
        algorithm_seed=int(manifest["algorithm_seed"]),
        search_budget=int(manifest["search_budget"]),
        time_limit_ms=manifest.get("time_limit_ms"),
        population_size=manifest.get("population_size"),
        interruption_mode=manifest.get("interruption_mode", "replanning"),
        predictor=manifest.get("predictor", "historical"),
    )
    replayed_metrics = engine.run()

    def read_jsonl(name: str) -> list[dict]:
        p = run_dir / name
        if not p.is_file():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    saved_events = read_jsonl("events.jsonl")
    saved_decisions = read_jsonl("decisions.jsonl")
    saved_orders = json.loads((run_dir / "orders.json").read_text(encoding="utf-8"))
    saved_metrics = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))

    replayed_orders = _serialize_orders(engine)
    events_match = engine.telemetry.events == saved_events
    orders_match = replayed_orders == saved_orders
    decisions_match = (
        [_strip_volatile_decision(d) for d in engine.telemetry.decisions]
        == [_strip_volatile_decision(d) for d in saved_decisions]
    )
    metrics_match = _strip_volatile_metrics(replayed_metrics) == _strip_volatile_metrics(saved_metrics)

    differences: list[str] = list(artifact_errors)
    if not events_match:
        differences.append(
            f"events mismatch (replayed={len(engine.telemetry.events)}, saved={len(saved_events)})"
        )
    if not orders_match:
        differences.append("orders.json mismatch")
    if not decisions_match:
        differences.append(
            f"decisions mismatch (replayed={len(engine.telemetry.decisions)}, saved={len(saved_decisions)})"
        )
    if not metrics_match:
        rep_clean = _strip_volatile_metrics(replayed_metrics)
        sav_clean = _strip_volatile_metrics(saved_metrics)
        diff_keys = sorted(k for k in (set(rep_clean) | set(sav_clean)) if rep_clean.get(k) != sav_clean.get(k))
        differences.append(f"metrics mismatch on keys: {diff_keys}")

    reproducible = artifacts_valid and events_match and orders_match and decisions_match and metrics_match
    return dict(
        run_id=manifest.get("run_id"),
        run_key=manifest.get("run_key"),
        manifest=str(run_json),
        artifacts_valid=artifacts_valid,
        reproducible=reproducible,
        events_match=events_match,
        orders_match=orders_match,
        decisions_match=decisions_match,
        metrics_match=metrics_match,
        non_deterministic_time_limit=manifest.get("time_limit_ms") is not None,
        event_count=len(engine.telemetry.events),
        differences=differences,
        replayed_metrics=replayed_metrics,
    )
