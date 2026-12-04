from __future__ import annotations
from dataclasses import dataclass, field
import math


def percentile95(values: list[float]) -> float | None:
    return sorted(values)[math.ceil(0.95 * len(values)) - 1] if values else None


def median_value(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _backlog_snapshot(state) -> dict[str, int]:
    queued = sum(t.status == "QUEUED" for t in state.tasks.values())
    ready = sum(t.status == "READY" for t in state.tasks.values())
    waiting_pack = sum(o.status == "WAITING_PACKING" for o in state.orders.values())
    open_orders = sum(o.completed_s is None for o in state.orders.values())
    return dict(
        open_orders=open_orders,
        queued_tasks=queued,
        ready_carriers=ready,
        waiting_packing=waiting_pack,
        total_backlog_tasks=queued + ready,
    )


@dataclass
class Recorder:
    events: list[dict] = field(default_factory=list)
    decisions: list[dict] = field(default_factory=list)
    samples: list[dict] = field(default_factory=list)
    plan_timeline: list[dict] = field(default_factory=list)
    reservation_timeline: list[dict] = field(default_factory=list)
    interruption_records: list[dict] = field(default_factory=list)
    last_invalidated_entry: dict[str, float] = field(default_factory=dict)
    order_deferrals: dict[str, int] = field(default_factory=dict)
    reservation_misses: int = 0
    reservation_revisions: int = 0
    reservation_delay_accumulation_s: float = 0.0
    post_interruption_reservation_delay_s: float = 0.0
    first_interruption_s: float | None = None
    delayed_preparations: int = 0
    conveyor_advancements: int = 0
    max_local_claims: dict[str, int] = field(default_factory=dict)
    max_local_reserved: int = 0
    max_local_occupancy: int = 0
    max_consolidation: int = 0
    max_consolidation_occupancy: int = 0

    def emit(self, now: float, kind: str, **data):
        self.events.append(dict(seq=len(self.events) + 1, time_s=now, kind=kind, **data))

    def record_plan(self, schedule, trigger: str = "refresh"):
        entry = schedule.to_summary_dict()
        entry["seq"] = len(self.plan_timeline) + 1
        entry["trigger"] = trigger
        self.plan_timeline.append(entry)

    def record_reservation(
        self,
        now: float,
        *,
        task_id: str,
        order_id: str,
        zone_id: str,
        entry_s: float,
        exit_s: float,
        status: str,
        reason: str = "",
    ):
        self.reservation_timeline.append(
            dict(
                seq=len(self.reservation_timeline) + 1,
                time_s=now,
                task_id=task_id,
                order_id=order_id,
                zone_id=zone_id,
                entry_s=entry_s,
                exit_s=exit_s,
                status=status,
                reason=reason,
            )
        )

    def record_reservation_delay(self, now: float, shift_s: float) -> None:
        if shift_s <= 1e-9:
            return
        self.reservation_delay_accumulation_s = round(self.reservation_delay_accumulation_s + shift_s, 9)
        if self.first_interruption_s is not None and now >= self.first_interruption_s - 1e-9:
            self.post_interruption_reservation_delay_s = round(
                self.post_interruption_reservation_delay_s + shift_s, 9
            )

    def record_interruption_start(
        self,
        state,
        now: float,
        *,
        kind: str,
        resource: str,
        until_s: float,
    ) -> None:
        if self.first_interruption_s is None:
            self.first_interruption_s = now
        snap = _backlog_snapshot(state)
        affected_orders = sorted(o.id for o in state.orders.values() if o.completed_s is None)
        self.interruption_records.append(
            dict(
                id=f"INT{len(self.interruption_records) + 1}",
                kind=kind,
                resource=resource,
                started_s=now,
                expected_restore_s=until_s,
                restored_s=None,
                outage_duration_s=None,
                backlog_cleared_s=None,
                backlog_clearance_duration_s=None,
                recovered_s=None,
                recovery_duration_s=None,
                post_restore_recovery_s=None,
                onset_backlog=snap,
                restoration_backlog=None,
                peak_backlog_tasks=snap["total_backlog_tasks"],
                peak_open_orders=snap["open_orders"],
                peak_waiting_packing=snap["waiting_packing"],
                affected_order_ids=affected_orders,
            )
        )

    def record_interruption_restored(self, state, now: float, *, resource: str) -> None:
        snap = _backlog_snapshot(state)
        open_ids = {o.id for o in state.orders.values() if o.completed_s is None}
        for rec in reversed(self.interruption_records):
            if rec["resource"] == resource and rec["restored_s"] is None:
                rec["restored_s"] = now
                rec["outage_duration_s"] = round(now - rec["started_s"], 9)
                rec["restoration_backlog"] = snap
                rec["affected_order_ids"] = sorted(set(rec["affected_order_ids"]) | open_ids)
                rec["peak_backlog_tasks"] = max(rec["peak_backlog_tasks"], snap["total_backlog_tasks"])
                rec["peak_open_orders"] = max(rec["peak_open_orders"], snap["open_orders"])
                rec["peak_waiting_packing"] = max(rec["peak_waiting_packing"], snap["waiting_packing"])
                if not rec["affected_order_ids"]:
                    rec["recovered_s"] = now
                    rec["recovery_duration_s"] = rec["outage_duration_s"]
                    rec["post_restore_recovery_s"] = 0.0
                if snap["total_backlog_tasks"] <= rec["onset_backlog"]["total_backlog_tasks"]:
                    rec["backlog_cleared_s"] = now
                    rec["backlog_clearance_duration_s"] = 0.0
                break

    def update_interruption_recovery(self, state, now: float) -> None:
        if not self.interruption_records:
            return
        snap = _backlog_snapshot(state)
        open_ids = {o.id for o in state.orders.values() if o.completed_s is None}
        for rec in self.interruption_records:
            if rec["recovered_s"] is not None:
                continue
            rec["peak_backlog_tasks"] = max(rec["peak_backlog_tasks"], snap["total_backlog_tasks"])
            rec["peak_open_orders"] = max(rec["peak_open_orders"], snap["open_orders"])
            rec["peak_waiting_packing"] = max(rec["peak_waiting_packing"], snap["waiting_packing"])
            if rec["restored_s"] is None:
                # Track any order arriving while outage is ongoing as affected by the interruption.
                rec["affected_order_ids"] = sorted(set(rec["affected_order_ids"]) | open_ids)
                continue
            if rec["backlog_cleared_s"] is None and snap["total_backlog_tasks"] <= rec["onset_backlog"]["total_backlog_tasks"]:
                rec["backlog_cleared_s"] = now
                rec["backlog_clearance_duration_s"] = round(now - rec["restored_s"], 9)
            if all(
                oid in state.orders and state.orders[oid].completed_s is not None
                for oid in rec["affected_order_ids"]
            ):
                rec["recovered_s"] = now
                rec["recovery_duration_s"] = round(now - rec["started_s"], 9)
                rec["post_restore_recovery_s"] = round(now - rec["restored_s"], 9)

    def active_or_recent_recovery_duration(self, now: float) -> float | None:
        if not self.interruption_records:
            return None
        for rec in reversed(self.interruption_records):
            if rec["restored_s"] is None:
                return round(now - rec["started_s"], 9)
            if abs(rec["restored_s"] - now) <= 1e-8:
                return rec["outage_duration_s"]
        return None

    def record_deferral(self, order_id: str):
        self.order_deferrals[order_id] = self.order_deferrals.get(order_id, 0) + 1

    def metrics(
        self,
        state,
        now: float,
        predictor=None,
        *,
        config=None,
        scenario=None,
        next_order: int | None = None,
        wall_clock_run_ms: float | None = None,
    ) -> dict:
        done = [o for o in state.orders.values() if o.completed_s is not None]
        times = [round(o.completed_s - o.arrival_s, 9) for o in done]
        open_orders = [o for o in state.orders.values() if o.completed_s is None]
        late_completed_orders = sum(1 for o in done if o.completed_s > o.due_s + 1e-9)
        overdue_open_orders = sum(1 for o in open_orders if now > o.due_s + 1e-9)
        decision_times = [d["compute_ms"] for d in self.decisions]
        search_decision_times = [d["compute_ms"] for d in self.decisions if d.get("evaluations", 0) > 0]

        def average(name: str, default: float = 0.0) -> float:
            if not self.samples:
                return default
            return sum(s.get(name, 0.0) for s in self.samples) / len(self.samples)

        def avg_or_none(values: list[float]) -> float | None:
            return (sum(values) / len(values)) if values else None

        # Waiting-time decomposition across local buffer, conveyor entry, consolidation, and packing queue.
        local_buffer_waits: list[float] = []
        conveyor_entry_waits: list[float] = []
        open_local_buffer_carriers = 0
        for task in state.tasks.values():
            if task.ready_s is None:
                continue
            carrier = state.carriers.get(f"C:{task.item_id}")
            if carrier is not None and carrier.entered_s is not None:
                w = round(max(0.0, carrier.entered_s - task.ready_s), 9)
                local_buffer_waits.append(w)
                conveyor_entry_waits.append(w)
            else:
                local_buffer_waits.append(round(max(0.0, now - task.ready_s), 9))
                open_local_buffer_carriers += 1

        consolidation_waits: list[float] = []
        packing_queue_waits: list[float] = []
        for o in state.orders.values():
            arrived_times = [
                state.carriers[f"C:{iid}"].arrived_s
                for iid in o.item_ids
                if f"C:{iid}" in state.carriers and state.carriers[f"C:{iid}"].arrived_s is not None
            ]
            if arrived_times:
                first_arr = min(arrived_times)
                sync_end = o.ready_for_packing_s if o.ready_for_packing_s is not None else now
                consolidation_waits.append(round(max(0.0, sync_end - first_arr), 9))
            if o.ready_for_packing_s is not None:
                pack_start = o.packing_started_s if o.packing_started_s is not None else now
                packing_queue_waits.append(round(max(0.0, pack_start - o.ready_for_packing_s), 9))

        item_cons_dwells: list[float] = []
        for carrier in state.carriers.values():
            if carrier.arrived_s is None:
                continue
            o = state.orders[carrier.order_id]
            dwell_end = o.packing_started_s if o.packing_started_s is not None else now
            item_cons_dwells.append(round(max(0.0, dwell_end - carrier.arrived_s), 9))

        task_queue_waits: list[float] = []
        for task in state.tasks.values():
            o = state.orders[task.order_id]
            if o.admitted_s is None:
                continue
            q_end = task.started_s if task.started_s is not None else now
            task_queue_waits.append(round(max(0.0, q_end - o.admitted_s), 9))

        # Exact tick-interval resource utilization (sampled pre-advance for every executed tick).
        act_samples = [s for s in self.samples if "active_robots" in s]
        n_robots = len(state.robots)
        n_packing = len(state.packing)
        robot_utilization = None
        robot_charging_utilization = None
        robot_downtime_ratio = None
        per_zone_robot_utilization: dict[str, float] = {}
        conveyor_utilization = None
        conveyor_busy_ratio = None
        conveyor_downtime_ratio = None
        packing_utilization = None
        packing_downtime_ratio = None
        if act_samples:
            n_ticks = len(act_samples)
            if n_robots > 0:
                robot_utilization = sum(s["active_robots"] for s in act_samples) / (n_ticks * n_robots)
                robot_charging_utilization = sum(s["charging_robots"] for s in act_samples) / (n_ticks * n_robots)
                robot_downtime_ratio = sum(s["failed_robots"] for s in act_samples) / (n_ticks * n_robots)
                zone_robot_counts: dict[str, int] = {}
                for r in state.robots.values():
                    zone_robot_counts[r.zone_id] = zone_robot_counts.get(r.zone_id, 0) + 1
                for zid, cnt in sorted(zone_robot_counts.items()):
                    if cnt > 0:
                        per_zone_robot_utilization[zid] = (
                            sum(s["active_robots_by_zone"].get(zid, 0) for s in act_samples) / (n_ticks * cnt)
                        )
            conveyor_busy_ratio = sum(1 for s in act_samples if s["moving_belt_carriers"] > 0) / n_ticks
            conveyor_downtime_ratio = sum(1 for s in act_samples if s["belt_stopped"]) / n_ticks
            if config is not None and config.belt_length_m > 0:
                slot_len = config.carrier_length_m + config.safe_gap_m
                conveyor_utilization = (
                    sum((s["moving_belt_carriers"] * slot_len) / config.belt_length_m for s in act_samples) / n_ticks
                )
            if n_packing > 0:
                packing_utilization = sum(s["active_packing_stations"] for s in act_samples) / (n_ticks * n_packing)
                packing_downtime_ratio = sum(s["failed_packing_stations"] for s in act_samples) / (n_ticks * n_packing)

        # Reserved vs actual buffer occupancy (slots and capacity-normalized ratios).
        mean_local_reserved = (
            sum(
                s["local_reserved"] if "local_reserved" in s else sum(s.get("local_claims", {}).values())
                for s in self.samples
            )
            / len(self.samples)
            if self.samples
            else 0.0
        )
        mean_local_occupancy = average("local_occupancy")
        mean_consolidation_reserved = average("consolidation_reserved")
        mean_consolidation_occupancy = average("consolidation_occupancy")
        total_local_cap = sum(z.buffer_slots for z in config.zones) if config is not None else 0
        mean_local_reserved_ratio = (mean_local_reserved / total_local_cap) if total_local_cap > 0 else None
        mean_local_actual_ratio = (mean_local_occupancy / total_local_cap) if total_local_cap > 0 else None
        cons_cap = config.consolidation_slots if config is not None else 0
        mean_consolidation_reserved_ratio = (mean_consolidation_reserved / cons_cap) if cons_cap > 0 else None
        mean_consolidation_actual_ratio = (mean_consolidation_occupancy / cons_cap) if cons_cap > 0 else None

        # Order waits & starvation indicators.
        order_waits = []
        for o in state.orders.values():
            end_s = o.completed_s if o.completed_s is not None else now
            wait_s = round(end_s - o.arrival_s, 9)
            adm_end_s = o.admitted_s if o.admitted_s is not None else now
            adm_wait_s = round(adm_end_s - o.arrival_s, 9)
            order_waits.append(
                dict(
                    order_id=o.id,
                    status=o.status,
                    arrival_s=o.arrival_s,
                    due_s=o.due_s,
                    wait_s=wait_s,
                    admission_wait_s=adm_wait_s,
                    deferral_count=self.order_deferrals.get(o.id, 0),
                    overdue=end_s > o.due_s + 1e-9,
                )
            )
        order_waits.sort(key=lambda r: (-r["wait_s"], -r["deferral_count"], r["order_id"]))

        mean_completion_s = sum(times) / len(times) if times else None
        median_completion_s = median_value(times)
        p95_completion_s = percentile95(times)
        max_order_wait_s = max((r["wait_s"] for r in order_waits), default=0.0)
        admission_waits = [r["admission_wait_s"] for r in order_waits]
        max_admission_wait_s = max(admission_waits, default=0.0)
        mean_admission_wait_s = avg_or_none(admission_waits)
        max_task_queue_wait_s = max(task_queue_waits, default=0.0)
        mean_task_queue_wait_s = avg_or_none(task_queue_waits)
        max_deferral_count = max((r["deferral_count"] for r in order_waits), default=0)
        total_deferrals = sum(self.order_deferrals.values())
        typical_flow_s = (
            median_completion_s
            if (median_completion_s is not None and median_completion_s > 1e-9)
            else (mean_completion_s if (mean_completion_s is not None and mean_completion_s > 1e-9) else None)
        )
        starvation_wait_ratio = (max_order_wait_s / typical_flow_s) if typical_flow_s is not None else None
        starved_order_ids = sorted(
            o.id
            for o in state.orders.values()
            if (
                self.order_deferrals.get(o.id, 0) >= 3
                and (o.completed_s if o.completed_s is not None else now) > o.due_s + 1e-9
            )
            or (o.completed_s is None and now > o.due_s + 1e-9)
        )

        # Open-order preservation & arrivals/drain lifecycle fields.
        open_order_ids = sorted(o.id for o in open_orders)
        open_order_ages_s = {o.id: round(now - o.arrival_s, 9) for o in sorted(open_orders, key=lambda x: x.id)}
        mean_open_age_s = sum(open_order_ages_s.values()) / len(open_orders) if open_orders else 0.0
        max_open_age_s = max(open_order_ages_s.values()) if open_orders else 0.0

        arrivals_period_s = scenario.effective_arrivals_period_s if scenario is not None else None
        drain_limit_s = scenario.effective_drain_limit_s if scenario is not None else None
        technical_limit_s = scenario.technical_limit_s if scenario is not None else None
        outside_arrivals_window_orders = scenario.outside_arrivals_window_count if scenario is not None else 0
        if scenario is not None and next_order is not None:
            not_yet_arrived_orders = max(0, len(scenario.accepted_scenario_orders) - next_order)
        else:
            not_yet_arrived_orders = 0
        unfinished_orders = len(open_orders) + not_yet_arrived_orders
        completion_cohort_complete = unfinished_orders == 0

        if scenario is not None and arrivals_period_s is not None and technical_limit_s is not None:
            in_or_past_drain = now >= arrivals_period_s - 1e-8
            drain_start_s = arrivals_period_s if in_or_past_drain else None
            drain_end_s = now if in_or_past_drain else None
            drain_duration_s = round(max(0.0, now - arrivals_period_s), 9) if in_or_past_drain else 0.0
            arrivals_window_done = scenario.arrivals_period_s is None or now >= scenario.arrivals_period_s - 1e-8
            all_done = completion_cohort_complete and arrivals_window_done
            drain_limit_reached = (not all_done) and (now >= technical_limit_s - 1e-8)
            sim_phase = (
                "COMPLETED"
                if all_done
                else "TECHNICAL_LIMIT_REACHED"
                if drain_limit_reached
                else "DRAIN"
                if in_or_past_drain
                else "ARRIVALS"
            )
        else:
            drain_start_s = None
            drain_end_s = None
            drain_duration_s = 0.0
            drain_limit_reached = False
            sim_phase = "COMPLETED" if completion_cohort_complete else "RUNNING"

        total_evals = sum(d["evaluations"] for d in self.decisions)
        total_feasible = sum(d.get("search_stats", {}).get("feasible_candidates", 0) for d in self.decisions)
        total_rollouts = sum(d.get("search_stats", {}).get("rollout_evaluations", d["evaluations"]) for d in self.decisions)
        total_unique = sum(d.get("search_stats", {}).get("unique_candidates", 0) for d in self.decisions)
        total_duplicates = sum(d.get("search_stats", {}).get("duplicate_candidates", 0) for d in self.decisions)
        total_resolved_cands = sum(d.get("search_stats", {}).get("resolved_candidates", 0) for d in self.decisions)
        total_unresolvable_cands = sum(d.get("search_stats", {}).get("unresolvable_candidates", 0) for d in self.decisions)
        total_infeasible_cands = sum(d.get("search_stats", {}).get("infeasible_physical_candidates", 0) for d in self.decisions)
        total_timed_out_cands = sum(d.get("search_stats", {}).get("timed_out_candidates", 0) for d in self.decisions)
        timed_out_decisions = sum(1 for d in self.decisions if d.get("timed_out"))
        fallback_decisions = sum(1 for d in self.decisions if d.get("fallback"))
        full_replan_decisions = sum(1 for d in self.decisions if d.get("response_type") == "full_replan")
        simple_repair_decisions = sum(1 for d in self.decisions if d.get("response_type") == "simple_repair")

        # Plan stability & commitment preservation metrics.
        plan_changes = sum(1 for d in self.decisions if d.get("changed_priorities", {}).get("any_changed"))
        prep_plan_changes = sum(1 for d in self.decisions if d.get("changed_priorities", {}).get("preparation_changed"))
        conv_plan_changes = sum(1 for d in self.decisions if d.get("changed_priorities", {}).get("conveyor_changed"))
        post_initial = max(0, len(self.decisions) - 1)
        plan_stability_ratio = 1.0 - (plan_changes / post_initial) if post_initial > 0 else 1.0
        preserved_commitments_total = sum(len(d.get("preserved_commitments", [])) for d in self.decisions)
        invalidated_reservations_total = sum(len(d.get("invalidated_reservations", [])) for d in self.decisions)

        # Post-interruption delay, backlog, and recovery metrics (H3).
        if self.first_interruption_s is not None:
            post_done = [
                o for o in done
                if o.completed_s >= self.first_interruption_s - 1e-9 or o.arrival_s >= self.first_interruption_s - 1e-9
            ]
            post_flows = [o.completed_s - o.arrival_s for o in post_done]
            post_mean_comp = (sum(post_flows) / len(post_flows)) if post_flows else None
            post_tardiness_s = round(sum(max(0.0, o.completed_s - o.due_s) for o in post_done), 9)
            post_samples = [
                s["task_queue"] + s["local_occupancy"]
                for s in self.samples
                if s["time_s"] >= self.first_interruption_s - 1e-9
            ]
            peak_post_backlog = max(post_samples) if post_samples else 0
            mean_post_backlog = (sum(post_samples) / len(post_samples)) if post_samples else 0.0
        else:
            post_mean_comp = None
            post_tardiness_s = 0.0
            peak_post_backlog = 0
            mean_post_backlog = 0.0

        recoveries = [
            rec["recovery_duration_s"]
            for rec in self.interruption_records
            if rec["recovery_duration_s"] is not None
        ]
        post_restore_recoveries = [
            rec["post_restore_recovery_s"]
            for rec in self.interruption_records
            if rec["post_restore_recovery_s"] is not None
        ]
        backlog_clearances = [
            rec["backlog_clearance_duration_s"]
            for rec in self.interruption_records
            if rec["backlog_clearance_duration_s"] is not None
        ]
        mean_recovery_s = avg_or_none(recoveries)
        max_recovery_s = max(recoveries) if recoveries else None
        mean_post_restore_recovery_s = avg_or_none(post_restore_recoveries)
        mean_backlog_clearance_s = avg_or_none(backlog_clearances)

        interruption_summary = dict(
            count=len(self.interruption_records),
            first_interruption_s=self.first_interruption_s,
            reservation_delay_accumulation_s=self.reservation_delay_accumulation_s,
            post_interruption_reservation_delay_s=self.post_interruption_reservation_delay_s,
            post_interruption_mean_completion_s=post_mean_comp,
            post_interruption_tardiness_s=post_tardiness_s,
            peak_post_interruption_backlog_tasks=peak_post_backlog,
            mean_post_interruption_backlog_tasks=mean_post_backlog,
            mean_recovery_duration_s=mean_recovery_s,
            max_recovery_duration_s=max_recovery_s,
            mean_post_restore_recovery_s=mean_post_restore_recovery_s,
            mean_backlog_clearance_s=mean_backlog_clearance_s,
            incidents=list(self.interruption_records),
        )

        # Predicted Equation 1 objectives strictly separated from realized simulation KPIs.
        predicted_vals = [
            d["predicted_objective_s"]
            for d in self.decisions
            if d.get("predicted_objective_s") is not None
        ]
        mean_predicted_obj = (sum(predicted_vals) / len(predicted_vals)) if predicted_vals else None
        predicted_objectives = dict(
            note="Equation 1 predicted objectives over frozen decision cohorts; strictly separate from realized simulation KPIs.",
            resolved_decisions=len(predicted_vals),
            unresolvable_decisions=sum(1 for d in self.decisions if d.get("objective_classification") == "UNRESOLVABLE"),
            mean_predicted_objective_s=mean_predicted_obj,
            initial_predicted_objective_s=predicted_vals[0] if predicted_vals else None,
            final_predicted_objective_s=predicted_vals[-1] if predicted_vals else None,
            resolved_candidates=total_resolved_cands,
            unresolvable_candidates=total_unresolvable_cands,
            infeasible_physical_candidates=total_infeasible_cands,
            timed_out_candidates=total_timed_out_cands,
        )

        pred_err = predictor.error_summary() if predictor is not None and hasattr(predictor, "error_summary") else None
        pick_stage = (pred_err or {}).get("by_stage", {}).get("pick", {})
        prep_stage = (pred_err or {}).get("by_stage", {}).get("preparation", {})

        total_decision_compute_ms = round(sum(decision_times), 6)
        mean_decision_ms = sum(decision_times) / len(decision_times) if decision_times else 0.0
        p95_decision_ms = percentile95(decision_times)
        mean_search_decision_ms = avg_or_none(search_decision_times)
        p95_search_decision_ms = percentile95(search_decision_times)
        wall_ms = round(wall_clock_run_ms, 6) if wall_clock_run_ms is not None else None

        arrived_count = len(state.orders)
        return dict(
            # Simulation time vs wall-clock computation time separation.
            time_s=now,
            sim_time_s=now,
            sim_phase=sim_phase,
            arrivals_period_s=arrivals_period_s,
            drain_limit_s=drain_limit_s,
            technical_limit_s=technical_limit_s,
            drain_start_s=drain_start_s,
            drain_end_s=drain_end_s,
            drain_duration_s=drain_duration_s,
            drain_limit_reached=drain_limit_reached,
            wall_clock_run_ms=wall_ms,
            total_decision_compute_ms=total_decision_compute_ms,
            time_separation=dict(
                simulation_time_s=now,
                arrivals_period_s=arrivals_period_s,
                drain_duration_s=drain_duration_s,
                technical_limit_s=technical_limit_s,
                wall_clock_run_ms=wall_ms,
                total_decision_compute_ms=total_decision_compute_ms,
                mean_decision_compute_ms=mean_decision_ms,
                p95_decision_compute_ms=p95_decision_ms,
                note="Operational metrics are in simulation seconds (s); computation times are in real host wall-clock milliseconds (ms).",
            ),
            # Order cohort, completion, throughput, and target-miss KPIs.
            arrived_orders=arrived_count,
            completed_orders=len(done),
            open_orders=len(open_orders),
            not_yet_arrived_orders=not_yet_arrived_orders,
            outside_arrivals_window_orders=outside_arrivals_window_orders,
            unfinished_orders=unfinished_orders,
            completion_cohort_complete=completion_cohort_complete,
            open_order_ids=open_order_ids,
            open_order_ages_s=open_order_ages_s,
            mean_completion_s=mean_completion_s,
            median_completion_s=median_completion_s,
            p95_completion_s=p95_completion_s,
            completed_orders_per_sim_hour=(len(done) * 3600.0 / now) if now > 1e-9 else None,
            late_completed_orders=late_completed_orders,
            late_completed_ratio=late_completed_orders / len(done) if done else None,
            overdue_open_orders=overdue_open_orders,
            target_miss_rate=(late_completed_orders + overdue_open_orders) / arrived_count if arrived_count else None,
            target_miss_rate_worst_case=(late_completed_orders + len(open_orders)) / arrived_count if arrived_count else None,
            mean_open_age_s=mean_open_age_s,
            max_open_age_s=max_open_age_s,
            # Stage waiting times.
            mean_local_buffer_wait_s=avg_or_none(local_buffer_waits),
            max_local_buffer_wait_s=max(local_buffer_waits) if local_buffer_waits else None,
            local_buffer_wait_count=len(local_buffer_waits),
            open_local_buffer_carriers=open_local_buffer_carriers,
            mean_conveyor_entry_wait_s=avg_or_none(conveyor_entry_waits),
            max_conveyor_entry_wait_s=max(conveyor_entry_waits) if conveyor_entry_waits else None,
            conveyor_entry_wait_count=len(conveyor_entry_waits),
            mean_consolidation_wait_s=avg_or_none(consolidation_waits),
            max_consolidation_wait_s=max(consolidation_waits) if consolidation_waits else None,
            consolidation_wait_count=len(consolidation_waits),
            mean_item_consolidation_dwell_s=avg_or_none(item_cons_dwells),
            max_item_consolidation_dwell_s=max(item_cons_dwells) if item_cons_dwells else None,
            item_consolidation_dwell_count=len(item_cons_dwells),
            mean_packing_queue_wait_s=avg_or_none(packing_queue_waits),
            max_packing_queue_wait_s=max(packing_queue_waits) if packing_queue_waits else None,
            packing_queue_wait_count=len(packing_queue_waits),
            # Starvation & long-waiting indicators.
            max_order_wait_s=max_order_wait_s,
            mean_admission_wait_s=mean_admission_wait_s,
            max_admission_wait_s=max_admission_wait_s,
            mean_task_queue_wait_s=mean_task_queue_wait_s,
            max_task_queue_wait_s=max_task_queue_wait_s,
            max_deferral_count=max_deferral_count,
            total_deferrals=total_deferrals,
            starvation_wait_ratio=starvation_wait_ratio,
            starved_order_count=len(starved_order_ids),
            starved_order_ids=starved_order_ids,
            long_waiting_orders=order_waits[:5],
            # Resource utilization.
            robot_utilization=robot_utilization,
            robot_charging_utilization=robot_charging_utilization,
            robot_downtime_ratio=robot_downtime_ratio,
            per_zone_robot_utilization=per_zone_robot_utilization,
            conveyor_utilization=conveyor_utilization,
            conveyor_busy_ratio=conveyor_busy_ratio,
            conveyor_downtime_ratio=conveyor_downtime_ratio,
            packing_utilization=packing_utilization,
            packing_downtime_ratio=packing_downtime_ratio,
            # Queues & reserved vs actual buffer occupancy.
            mean_task_queue=average("task_queue"),
            mean_packing_queue=average("packing_queue"),
            mean_local_reserved=mean_local_reserved,
            max_local_reserved=self.max_local_reserved,
            mean_local_reserved_ratio=mean_local_reserved_ratio,
            mean_local_occupancy=mean_local_occupancy,
            max_local_occupancy=self.max_local_occupancy,
            mean_local_actual_ratio=mean_local_actual_ratio,
            mean_consolidation_reserved=mean_consolidation_reserved,
            max_consolidation_reserved=self.max_consolidation,
            mean_consolidation_reserved_ratio=mean_consolidation_reserved_ratio,
            mean_consolidation_occupancy=mean_consolidation_occupancy,
            max_consolidation_occupancy=self.max_consolidation_occupancy,
            mean_consolidation_actual_ratio=mean_consolidation_actual_ratio,
            max_local_claims=self.max_local_claims,
            # Reservations & scheduling actions.
            reservation_misses=self.reservation_misses,
            reservation_revisions=self.reservation_revisions,
            reservation_delay_accumulation_s=self.reservation_delay_accumulation_s,
            post_interruption_reservation_delay_s=self.post_interruption_reservation_delay_s,
            delayed_preparations=self.delayed_preparations,
            conveyor_advancements=self.conveyor_advancements,
            # Decisions, plan changes, & post-interruption recovery.
            decisions=len(self.decisions),
            full_replan_decisions=full_replan_decisions,
            simple_repair_decisions=simple_repair_decisions,
            plan_changes=plan_changes,
            preparation_plan_changes=prep_plan_changes,
            conveyor_plan_changes=conv_plan_changes,
            plan_stability_ratio=plan_stability_ratio,
            preserved_commitments_total=preserved_commitments_total,
            invalidated_reservations_total=invalidated_reservations_total,
            interruption_count=len(self.interruption_records),
            post_interruption_mean_completion_s=post_mean_comp,
            post_interruption_tardiness_s=post_tardiness_s,
            peak_post_interruption_backlog_tasks=peak_post_backlog,
            mean_post_interruption_backlog_tasks=mean_post_backlog,
            mean_recovery_duration_s=mean_recovery_s,
            max_recovery_duration_s=max_recovery_s,
            mean_post_restore_recovery_s=mean_post_restore_recovery_s,
            mean_backlog_clearance_s=mean_backlog_clearance_s,
            interruption_summary=interruption_summary,
            # Decision computation time & search candidate diagnostics.
            mean_decision_ms=mean_decision_ms,
            p95_decision_ms=p95_decision_ms,
            mean_search_decision_ms=mean_search_decision_ms,
            p95_search_decision_ms=p95_search_decision_ms,
            evaluations=total_evals,
            feasible_candidates=total_feasible,
            rollout_evaluations=total_rollouts,
            unique_candidates=total_unique,
            duplicate_candidates=total_duplicates,
            feasible_candidate_ratio=(total_feasible / total_evals) if total_evals > 0 else None,
            timed_out_decisions=timed_out_decisions,
            fallback_decisions=fallback_decisions,
            mean_predicted_objective_s=mean_predicted_obj,
            predicted_objectives=predicted_objectives,
            pick_mae_s=pick_stage.get("mae_s"),
            pick_rmse_s=pick_stage.get("rmse_s"),
            preparation_mae_s=prep_stage.get("mae_s"),
            preparation_rmse_s=prep_stage.get("rmse_s"),
            prediction_errors=pred_err,
        )
