from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import json
import math
import random

from warehouse_core.domain.config import Config


def stream_seed(seed: int, stream: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}:{stream}".encode()).digest()[:8], "big")


@dataclass(frozen=True)
class Scenario:
    name: str
    config: Config
    orders: tuple[dict, ...]
    incidents: tuple[dict, ...]
    horizon_s: float
    scenario_seed: int
    stream_seeds: dict[str, int]
    zone_pick_scales: dict[str, float] = field(default_factory=dict)
    arrivals_period_s: float | None = None
    drain_limit_s: float | None = None

    @property
    def effective_arrivals_period_s(self) -> float:
        if self.arrivals_period_s is not None:
            return self.arrivals_period_s
        return max((float(o["arrival_s"]) for o in self.orders), default=0.0)

    @property
    def technical_limit_s(self) -> float:
        return self.horizon_s

    @property
    def effective_drain_limit_s(self) -> float:
        if self.drain_limit_s is not None:
            return self.drain_limit_s
        return max(0.0, round(self.horizon_s - self.effective_arrivals_period_s, 9))

    @property
    def accepted_scenario_orders(self) -> tuple[dict, ...]:
        if self.arrivals_period_s is None:
            return self.orders
        cutoff = self.arrivals_period_s + 1e-8
        return tuple(o for o in self.orders if float(o["arrival_s"]) <= cutoff)

    @property
    def outside_arrivals_window_count(self) -> int:
        return len(self.orders) - len(self.accepted_scenario_orders)

    def manifest(self) -> dict:
        data = dict(
            name=self.name,
            config=self.config.to_dict(),
            orders=list(self.orders),
            incidents=list(self.incidents),
            horizon_s=self.horizon_s,
            arrivals_period_s=self.arrivals_period_s,
            drain_limit_s=self.drain_limit_s,
            effective_arrivals_period_s=self.effective_arrivals_period_s,
            effective_drain_limit_s=self.effective_drain_limit_s,
            technical_limit_s=self.technical_limit_s,
            scenario_seed=self.scenario_seed,
            stream_seeds=dict(self.stream_seeds),
        )
        if self.zone_pick_scales:
            data["zone_pick_scales"] = dict(self.zone_pick_scales)
        return data

    @classmethod
    def from_manifest(cls, data: dict) -> "Scenario":
        """Reconstruct an exact resolved Scenario from a saved run.json manifest (no re-jittering)."""
        config = Config.from_dict(data["config"])
        seed = int(data["scenario_seed"])
        raw_streams = data.get("stream_seeds") or {
            name: stream_seed(seed, name) for name in ("orders", "disruptions", "preparation")
        }
        stream_seeds = {str(k): int(v) for k, v in raw_streams.items()}
        orders = tuple(
            dict(
                id=str(o["id"]),
                arrival_s=float(o["arrival_s"]),
                due_s=float(o["due_s"]),
                zones=list(o["zones"]),
            )
            for o in data.get("orders", [])
        )
        incidents = tuple(dict(e) for e in data.get("incidents", []))
        scales = {str(k): float(v) for k, v in (data.get("zone_pick_scales") or {}).items()}
        arrivals_period_s = (
            float(data["arrivals_period_s"]) if data.get("arrivals_period_s") is not None else None
        )
        drain_limit_s = float(data["drain_limit_s"]) if data.get("drain_limit_s") is not None else None
        horizon_s = float(data.get("horizon_s", data.get("technical_limit_s", 900.0)))
        return cls(
            name=str(data.get("name", "custom")),
            config=config,
            orders=tuple(sorted(orders, key=lambda o: (o["arrival_s"], o["id"]))),
            incidents=tuple(sorted(incidents, key=lambda e: float(e["at_s"]))),
            horizon_s=horizon_s,
            scenario_seed=seed,
            stream_seeds=stream_seeds,
            zone_pick_scales=scales,
            arrivals_period_s=arrivals_period_s,
            drain_limit_s=drain_limit_s,
        )


def load_scenario(source: str | Path | dict, seed: int = 42) -> Scenario:
    data = json.loads(Path(source).read_text()) if not isinstance(source, dict) else source
    if not isinstance(data, dict):
        raise ValueError("scenario source must decode to a JSON object")
    config = Config.from_dict(data.get("config", {}))
    seeds = {name: stream_seed(seed, name) for name in ("orders", "disruptions", "preparation")}
    rng = random.Random(seeds["orders"])
    zones = [z.id for z in config.zones]
    orders = data.get("orders")
    if orders is None:
        generation = data.get("demand", {})
        count = int(generation.get("count", 12))
        if not 1 <= count <= 10000:
            raise ValueError("demand count must be 1..10000")
        min_items = int(generation.get("min_items", 1))
        max_items = int(generation.get("max_items", 4))
        distinct_zones = bool(generation.get("distinct_zones", False))
        interval_s = float(generation.get("interval_s", 4))
        due_after_s = float(generation.get("due_after_s", 120))
        if min_items < 1 or max_items < min_items:
            raise ValueError("demand min_items/max_items must satisfy 1 <= min_items <= max_items")
        effective_max = min(max_items, len(zones)) if distinct_zones else max_items
        if effective_max > config.consolidation_slots:
            raise ValueError("generated order size exceeds consolidation_slots")
        if not math.isfinite(interval_s) or interval_s < 0 or not math.isfinite(due_after_s) or due_after_s < 0:
            raise ValueError("demand interval_s and due_after_s must be finite and nonnegative")
        weights = generation.get("zone_weights", [1] * len(zones))
        if len(weights) != len(zones) or any(not math.isfinite(float(w)) or float(w) < 0 for w in weights) or sum(float(w) for w in weights) <= 0:
            raise ValueError("zone_weights must match zones with nonnegative values and positive sum")
        orders = []
        for i in range(count):
            n = rng.randint(min_items, max_items)
            selected = (rng.sample(zones, min(n, len(zones))) if distinct_zones
                        else rng.choices(zones, weights=weights, k=n))
            at = round(i * interval_s, 6)
            orders.append(dict(id=f"O{i + 1:04d}", arrival_s=at,
                               due_s=at + due_after_s, zones=selected))
    ids = set()
    normalized = []
    for order in orders:
        oid = str(order["id"])
        at = float(order.get("arrival_s", 0))
        due = float(order.get("due_s", at + 120))
        components = list(order["zones"])
        if oid in ids or not oid or oid.strip() != oid or ":" in oid or not math.isfinite(at) or at < 0 or not math.isfinite(due) or due < at:
            raise ValueError("invalid/duplicate order identity or times")
        if not components or len(components) > config.consolidation_slots or any(z not in zones for z in components):
            raise ValueError("order components must fit consolidation and reference existing zones")
        ids.add(oid)
        normalized.append(dict(id=oid, arrival_s=at, due_s=due, zones=components))
    disruptions = random.Random(seeds["disruptions"])
    incidents = []
    robot_ids = sorted(f"{z.id}-R{i+1}" for z in config.zones for i in range(z.robots))
    robot_id_set = set(robot_ids)
    for incident in data.get("incidents", []):
        event = dict(incident)
        jitter = float(event.pop("jitter_s", 0))
        if not math.isfinite(jitter) or jitter < 0:
            raise ValueError("incident jitter_s must be finite and nonnegative")
        event["at_s"] = round(float(event["at_s"]) + disruptions.uniform(0, jitter), 9)
        duration = float(event["duration_s"])
        if not math.isfinite(event["at_s"]) or event["at_s"] < 0 or not math.isfinite(duration) or duration <= 0:
            raise ValueError("incident times must be finite, nonnegative; duration positive")
        kind = event["kind"]
        if kind not in {"ROBOT_FAILURE", "BELT_STOP", "PACKING_FAILURE"}:
            raise ValueError("unknown incident kind")
        if kind == "ROBOT_FAILURE" and event.get("target") not in robot_id_set:
            raise ValueError("unknown robot")
        if kind == "PACKING_FAILURE" and event.get("target") not in {f"P{i+1}" for i in range(config.packing_stations)}:
            raise ValueError("unknown packing station")
        incidents.append(event)

    # Optional CRN robot-availability uncertainty generator (driven strictly by stream_seeds["disruptions"]).
    avail_cfg = data.get("robot_availability")
    if avail_cfg is not None:
        if not isinstance(avail_cfg, dict):
            raise ValueError("robot_availability must be a mapping")
        start_after = float(avail_cfg.get("start_after_s", 5.0))
        end_before = float(avail_cfg.get("end_before_s", 180.0))
        min_dur = float(avail_cfg.get("min_duration_s", 10.0))
        max_dur = float(avail_cfg.get("max_duration_s", 25.0))
        max_events = int(avail_cfg.get("max_events", 0))
        rate_per_hr = float(avail_cfg.get("failure_rate_per_robot_hr", 0.0))
        if (
            not all(math.isfinite(x) for x in (start_after, end_before, min_dur, max_dur, rate_per_hr))
            or start_after < 0
            or end_before <= start_after
            or min_dur <= 0
            or max_dur < min_dur
            or max_events < 0
            or rate_per_hr < 0
        ):
            raise ValueError("invalid robot_availability uncertainty parameters")
        candidate_robots = list(avail_cfg.get("robots", robot_ids))
        if any(r not in robot_id_set for r in candidate_robots):
            raise ValueError("robot_availability references unknown robot")
        if max_events > 0 and candidate_robots:
            generated: list[dict] = []
            if rate_per_hr > 0:
                # Poisson arrival process per robot on CRN disruptions stream, capped by max_events.
                rate_per_s = rate_per_hr / 3600.0
                for rid in candidate_robots:
                    t = start_after
                    while t < end_before:
                        gap = disruptions.expovariate(rate_per_s)
                        t = round(t + gap, 6)
                        if t >= end_before:
                            break
                        dur = round(disruptions.uniform(min_dur, max_dur), 6)
                        generated.append(dict(kind="ROBOT_FAILURE", target=rid, at_s=t, duration_s=dur))
                        t += dur + 1.0
                generated.sort(key=lambda e: (e["at_s"], e["target"]))
                generated = generated[:max_events]
            else:
                # Fixed count of CRN-sampled robot availability interruptions within [start_after, end_before].
                last_end: dict[str, float] = {}
                for _ in range(max_events):
                    rid = disruptions.choice(candidate_robots)
                    at = round(disruptions.uniform(start_after, end_before), 6)
                    if rid in last_end and at < last_end[rid] + 1.0:
                        at = round(last_end[rid] + 1.0, 6)
                    dur = round(disruptions.uniform(min_dur, max_dur), 6)
                    last_end[rid] = at + dur
                    generated.append(dict(kind="ROBOT_FAILURE", target=rid, at_s=at, duration_s=dur))
            incidents.extend(generated)

    # Optional hidden zone-specific pick-time scales (never exposed in Config or CandidateEvaluator).
    raw_scales = data.get("zone_pick_scales", {})
    if not isinstance(raw_scales, dict):
        raise ValueError("zone_pick_scales must be a mapping")
    zone_pick_scales: dict[str, float] = {}
    for zid, scale in raw_scales.items():
        if zid not in zones:
            raise ValueError(f"zone_pick_scales references unknown zone {zid!r}")
        val = float(scale)
        if isinstance(scale, bool) or not math.isfinite(val) or val <= 0:
            raise ValueError("zone_pick_scales values must be finite and positive")
        zone_pick_scales[zid] = val

    raw_arrivals = data.get("arrivals_period_s")
    arrivals_period_s: float | None = None
    if raw_arrivals is not None:
        if isinstance(raw_arrivals, bool) or not math.isfinite(float(raw_arrivals)) or float(raw_arrivals) < 0:
            raise ValueError("arrivals_period_s must be finite and nonnegative")
        arrivals_period_s = float(raw_arrivals)

    raw_drain = data.get("drain_limit_s")
    drain_limit_s: float | None = None
    if raw_drain is not None:
        if isinstance(raw_drain, bool) or not math.isfinite(float(raw_drain)) or float(raw_drain) < 0:
            raise ValueError("drain_limit_s must be finite and nonnegative")
        drain_limit_s = float(raw_drain)

    arrivals_ref = (
        arrivals_period_s
        if arrivals_period_s is not None
        else max((o["arrival_s"] for o in normalized), default=0.0)
    )
    raw_horizon = data.get("horizon_s", data.get("technical_limit_s"))
    if raw_horizon is not None:
        if isinstance(raw_horizon, bool) or not math.isfinite(float(raw_horizon)) or float(raw_horizon) <= 0:
            raise ValueError("horizon_s must be positive")
        horizon = float(raw_horizon)
        if drain_limit_s is not None and abs((arrivals_ref + drain_limit_s) - horizon) > 1e-6:
            raise ValueError("horizon_s must equal arrivals_period_s + drain_limit_s when both are specified")
    elif drain_limit_s is not None:
        horizon = round(arrivals_ref + drain_limit_s, 9)
        if horizon <= 0:
            raise ValueError("horizon_s must be positive")
    else:
        horizon = 900.0
    return Scenario(
        data.get("name", "custom"),
        config,
        tuple(sorted(normalized, key=lambda o: (o["arrival_s"], o["id"]))),
        tuple(sorted(incidents, key=lambda e: e["at_s"])),
        horizon,
        seed,
        seeds,
        zone_pick_scales=zone_pick_scales,
        arrivals_period_s=arrivals_period_s,
        drain_limit_s=drain_limit_s,
    )
