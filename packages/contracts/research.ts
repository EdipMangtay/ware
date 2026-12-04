/** Wire contract v2. Operation state is authored only by warehouse_core. */
export type Policy = 'fifo' | 'order_aware' | 'gwo_conveyor' | 'local_search' | 'gwo_integrated';
export type PolicyCode = 'B1' | 'B2' | 'B3' | 'B4' | 'P1';
export type InterruptionMode = 'replanning' | 'simple_repair';
export type PredictorName = 'physical' | 'historical';
export type WarehouseProfile = 'benchmark_4zone' | 'large_warehouse_v1';
export interface WarehouseProfileDescriptor {
    id: WarehouseProfile;
    name: string;
    description: string;
    dimensions_m: [number, number, number] | null;
    rack_count: number | null;
    belt_length_m: number;
    packing_stations_max: number;
    consolidation_slots_max: number;
    charging_stations_total: number | null;
    layout_id: string | null;
    layout_sha256: string | null;
    scientific_scope: string;
}
export interface PolicyDescriptor {
    id: Policy;
    code: PolicyCode;
    name: string;
    short_name: string;
    description: string;
    preparation_scope: string;
    conveyor_scope: string;
    uses_search: boolean;
    modifies_preparation: boolean;
    modifies_conveyor: boolean;
}
export interface InterruptionModeDescriptor {
    id: InterruptionMode;
    name: string;
    short_name: string;
    description: string;
}
export interface CatalogResponse {
    schema_version: '2.0';
    policies: Policy[];
    policy_details: PolicyDescriptor[];
    interruption_modes: InterruptionMode[];
    interruption_mode_details: InterruptionModeDescriptor[];
    predictors?: PredictorName[];
    scenarios: string[];
    warehouse_profiles?: WarehouseProfileDescriptor[];
}
export type ZoneConfig = {
    id: string;
    entry_m: number;
    robots: number;
    buffer_slots: number;
    pick_distance_m: number;
};
export interface ResearchConfig {
    tick_s: number;
    zones: ZoneConfig[];
    robot_speed_mps: number;
    pick_s: number;
    drop_s: number;
    preparation_cv?: number;
    belt_length_m: number;
    belt_speed_mps: number;
    carrier_length_m: number;
    safe_gap_m: number;
    consolidation_slots: number;
    packing_stations: number;
    packing_s: number;
    packing_per_item_s?: number;
    commitment_s: number;
    replan_s?: number;
    planning_horizon_s?: number;
    reservation_horizon_s?: number;
    battery_tasks?: number;
    charge_s?: number;
    warehouse_profile?: WarehouseProfile;
    charging_capacity?: number | null;
}
export interface WaitingDurations {
    total_s: number;
    admission_s: number;
    local_buffer_max_s: number;
    consolidation_s: number;
    packing_queue_s: number;
}
export interface Order {
    id: string;
    arrival_s: number;
    due_s: number;
    item_ids: string[];
    status: string;
    admitted_s: number | null;
    ready_for_packing_s: number | null;
    packing_started_s: number | null;
    packing_station_id: string | null;
    completed_s: number | null;
    missing_item_ids: string[];
    wait_reason: string | null;
    deferral_count?: number;
    estimated_completion_s?: number | null;
    assigned_robot_ids?: string[];
    waiting_durations_s?: WaitingDurations;
}
export interface Item {
    id: string;
    sku: string;
    order_id: string;
    zone_id: string;
    location: string;
    rack_id?: string | null;
    shelf_id?: string | null;
    shelf_position?: [number, number] | null;
}
export interface Task {
    id: string;
    order_id: string;
    item_id: string;
    zone_id: string;
    status: string;
    robot_id: string | null;
    started_s: number | null;
    ready_s: number | null;
    completed_s: number | null;
    rack_id?: string | null;
    shelf_id?: string | null;
    route_distance_m?: number | null;
}
export interface Robot {
    id: string;
    zone_id: string;
    lane: number;
    state: string;
    task_id: string | null;
    distance_m: number;
    phase_started_s: number;
    position: [
        number,
        number,
        number
    ];
    heading?: number | null;
    route_distance_m?: number | null;
    charger_id?: string | null;
    waiting_for_charger?: boolean;
    estimated_ready_s: number | null;
    failed_until_s: number | null;
    jobs_since_charge: number;
}
export interface Carrier {
    id: string;
    item_id: string;
    order_id: string;
    zone_id: string;
    task_id: string;
    state: string;
    position_m: number;
    entered_s: number | null;
    arrived_s: number | null;
    buffer_slot_idx?: number | null;
    consolidation_slot_id?: string | null;
    world_position?: [number, number, number] | null;
    world_yaw?: number | null;
    segment_id?: string | null;
}
export interface Reservation {
    task_id: string;
    order_id: string;
    zone_id: string;
    entry_s: number;
    exit_s: number;
    crossings: Record<string, number>;
    committed: boolean;
    status?: 'PLANNED' | 'COMMITTED' | 'EXECUTING' | 'COMPLETED' | 'INVALIDATED' | 'REVISED';
    reason?: string;
}
export interface SearchStats {
    evaluations: number;
    rollout_evaluations: number;
    feasible_candidates: number;
    infeasible_candidates: number;
    feasible_ratio: number | null;
    unique_candidates: number;
    duplicate_candidates: number;
    best_score: number | null;
    worst_feasible_score: number | null;
    mean_feasible_score: number | null;
    median_feasible_score: number | null;
    std_feasible_score: number | null;
    resolved_candidates?: number;
    unresolvable_candidates?: number;
    infeasible_physical_candidates?: number;
    timed_out_candidates?: number;
    best_predicted_objective_s?: number | null;
    timed_out?: boolean;
    fallback?: boolean;
    fallback_reason?: string | null;
}
export interface ConvergenceRecord {
    generation: number;
    phase: string;
    evaluations: number;
    a: number | null;
    alpha_score?: number | null;
    beta_score?: number | null;
    delta_score?: number | null;
    best_score: number | null;
    generation_best_score?: number | null;
    generation_mean_score?: number | null;
    feasible_in_generation: number;
    evaluated_in_generation: number;
    unique_candidates: number;
    duplicate_candidates: number;
}
export interface ActiveConstraints {
    belt_stopped: boolean;
    belt_restore_at_s: number | null;
    failed_robots: string[];
    charging_robots: string[];
    failed_packing_stations: string[];
    busy_packing_stations: string[];
    saturated_local_buffers: string[];
    local_buffer_claims: Record<string, number>;
    local_buffer_capacities: Record<string, number>;
    consolidation_reserved: number;
    consolidation_capacity: number;
    consolidation_saturated: boolean;
    open_orders_in_cohort: number;
}
export interface Decision {
    id: string;
    time_s: number;
    policy: Policy;
    policy_code?: PolicyCode;
    policy_name?: string;
    interruption_mode?: InterruptionMode;
    response_type?: 'full_replan' | 'simple_repair' | 'rule' | 'trivial_bypass';
    algorithm?: string;
    algorithm_variant?: string;
    population_size?: number | null;
    configured_population_size?: number | null;
    generations?: number;
    trigger: string;
    triggers?: string[];
    plan_version?: number;
    algorithm_seed?: number;
    active_constraints?: ActiveConstraints;
    reservation_revisions_cumulative?: number;
    original_plan?: { preparation: string[]; conveyor: string[] };
    revised_plan?: { preparation: string[]; conveyor: string[] };
    changed_priorities?: {
        preparation_changed: boolean;
        conveyor_changed: boolean;
        any_changed: boolean;
        preparation_rank_shifts: Record<string, number>;
        conveyor_rank_shifts: Record<string, number>;
        preparation_changed_count: number;
        conveyor_changed_count: number;
    };
    invalidated_reservations?: {
        task_id: string;
        order_id: string;
        zone_id: string;
        old_entry_s: number;
        old_exit_s: number;
        reason: string;
        time_s: number;
    }[];
    preserved_commitments?: {
        task_id: string;
        order_id: string;
        zone_id: string;
        entry_s: number;
        exit_s: number;
    }[];
    recovery_duration_s?: number | null;
    preparation: string[];
    scheduled_preparation?: string[];
    conveyor: string[];
    cohort: string[];
    evaluations: number;
    score: number | null;
    predicted_objective_s?: number | null;
    objective_classification?: string;
    planning_horizon_s?: number;
    completion_rule?: string;
    estimated_mean_completion_s?: number | null;
    schedule_feasible?: boolean;
    delayed_tasks?: string[];
    advanced_tasks?: string[];
    compute_ms: number;
    timed_out?: boolean;
    fallback: boolean;
    fallback_reason?: string | null;
    explanation: string;
    robot_rule: string;
    commitment_s: number;
    budget: number;
    time_limit_ms: number | null;
    convergence?: ConvergenceRecord[];
    search_stats?: SearchStats;
    candidates: {
        evaluation: number;
        generation?: number;
        wolf_index?: number;
        operator?: string;
        score: number | null;
        predicted_objective_s?: number | null;
        classification?: string;
        feasible: boolean;
        resolved?: boolean;
        has_incomplete_penalty?: boolean;
        duplicate?: boolean;
        timed_out?: boolean;
        schedule_feasible?: boolean;
        rollout_feasible?: boolean;
        infeasibility_reason?: string | null;
        completed_in_horizon?: number;
        completed_by_completion_rule?: number;
        delayed_tasks?: number;
        advanced_tasks?: number;
        unscheduled_tasks?: number;
        estimated_mean_completion_s?: number | null;
        open_orders: number;
        preparation: string[];
        conveyor: string[];
    }[];
}
export interface LongWaitingOrder {
    order_id: string;
    status: string;
    arrival_s: number;
    due_s: number;
    wait_s: number;
    admission_wait_s: number;
    deferral_count: number;
    overdue: boolean;
}
export interface Metrics {
    time_s: number;
    sim_time_s?: number;
    sim_phase?: string;
    arrivals_period_s?: number | null;
    drain_limit_s?: number | null;
    technical_limit_s?: number | null;
    drain_start_s?: number | null;
    drain_end_s?: number | null;
    drain_duration_s?: number;
    drain_limit_reached?: boolean;
    wall_clock_run_ms?: number | null;
    total_decision_compute_ms?: number;
    time_separation?: Record<string, unknown>;
    arrived_orders: number;
    completed_orders: number;
    open_orders: number;
    not_yet_arrived_orders?: number;
    outside_arrivals_window_orders?: number;
    unfinished_orders?: number;
    completion_cohort_complete?: boolean;
    open_order_ids: string[];
    open_order_ages_s?: Record<string, number>;
    mean_completion_s: number | null;
    median_completion_s?: number | null;
    p95_completion_s: number | null;
    completed_orders_per_sim_hour?: number | null;
    late_completed_orders?: number;
    late_completed_ratio: number | null;
    overdue_open_orders: number;
    target_miss_rate?: number | null;
    target_miss_rate_worst_case?: number | null;
    mean_open_age_s: number;
    max_open_age_s?: number;
    mean_local_buffer_wait_s?: number | null;
    max_local_buffer_wait_s?: number | null;
    local_buffer_wait_count?: number;
    open_local_buffer_carriers?: number;
    mean_conveyor_entry_wait_s?: number | null;
    max_conveyor_entry_wait_s?: number | null;
    conveyor_entry_wait_count?: number;
    mean_consolidation_wait_s?: number | null;
    max_consolidation_wait_s?: number | null;
    consolidation_wait_count?: number;
    mean_item_consolidation_dwell_s?: number | null;
    max_item_consolidation_dwell_s?: number | null;
    item_consolidation_dwell_count?: number;
    mean_packing_queue_wait_s?: number | null;
    max_packing_queue_wait_s?: number | null;
    packing_queue_wait_count?: number;
    max_order_wait_s?: number;
    mean_admission_wait_s?: number | null;
    max_admission_wait_s?: number;
    mean_task_queue_wait_s?: number | null;
    max_task_queue_wait_s?: number;
    max_deferral_count?: number;
    total_deferrals?: number;
    starvation_wait_ratio?: number | null;
    starved_order_count?: number;
    starved_order_ids?: string[];
    long_waiting_orders?: LongWaitingOrder[];
    robot_utilization?: number | null;
    robot_charging_utilization?: number | null;
    robot_downtime_ratio?: number | null;
    per_zone_robot_utilization?: Record<string, number>;
    conveyor_utilization?: number | null;
    conveyor_busy_ratio?: number | null;
    conveyor_downtime_ratio?: number | null;
    packing_utilization?: number | null;
    packing_downtime_ratio?: number | null;
    mean_task_queue: number;
    mean_packing_queue: number;
    mean_local_reserved?: number;
    max_local_reserved?: number;
    mean_local_reserved_ratio?: number | null;
    mean_local_occupancy: number;
    max_local_occupancy?: number;
    mean_local_actual_ratio?: number | null;
    mean_consolidation_reserved: number;
    max_consolidation_reserved: number;
    mean_consolidation_reserved_ratio?: number | null;
    mean_consolidation_occupancy?: number;
    max_consolidation_occupancy?: number;
    mean_consolidation_actual_ratio?: number | null;
    max_local_claims: Record<string, number>;
    reservation_misses: number;
    reservation_revisions: number;
    reservation_delay_accumulation_s?: number;
    post_interruption_reservation_delay_s?: number;
    delayed_preparations?: number;
    conveyor_advancements?: number;
    decisions: number;
    full_replan_decisions?: number;
    simple_repair_decisions?: number;
    plan_changes?: number;
    preparation_plan_changes?: number;
    conveyor_plan_changes?: number;
    plan_stability_ratio?: number;
    preserved_commitments_total?: number;
    invalidated_reservations_total?: number;
    interruption_count?: number;
    post_interruption_mean_completion_s?: number | null;
    post_interruption_tardiness_s?: number;
    peak_post_interruption_backlog_tasks?: number;
    mean_post_interruption_backlog_tasks?: number;
    mean_recovery_duration_s?: number | null;
    max_recovery_duration_s?: number | null;
    mean_post_restore_recovery_s?: number | null;
    mean_backlog_clearance_s?: number | null;
    interruption_summary?: Record<string, unknown>;
    mean_decision_ms: number;
    p95_decision_ms: number | null;
    mean_search_decision_ms?: number | null;
    p95_search_decision_ms?: number | null;
    evaluations: number;
    feasible_candidates?: number;
    rollout_evaluations?: number;
    unique_candidates?: number;
    duplicate_candidates?: number;
    feasible_candidate_ratio?: number | null;
    timed_out_decisions?: number;
    fallback_decisions?: number;
    mean_predicted_objective_s?: number | null;
    predicted_objectives?: {
        note: string;
        resolved_decisions: number;
        unresolvable_decisions: number;
        mean_predicted_objective_s: number | null;
        initial_predicted_objective_s: number | null;
        final_predicted_objective_s: number | null;
        resolved_candidates: number;
        unresolvable_candidates: number;
        infeasible_physical_candidates: number;
        timed_out_candidates: number;
    };
    pick_mae_s?: number | null;
    pick_rmse_s?: number | null;
    preparation_mae_s?: number | null;
    preparation_rmse_s?: number | null;
    prediction_errors?: Record<string, unknown> | null;
}
export interface ResearchSnapshot {
    schema_version: '2.0';
    tick: number;
    time_s: number;
    tick_s: number;
    policy: Policy;
    policy_code: PolicyCode;
    interruption_mode?: InterruptionMode;
    predictor?: PredictorName;
    search_budget?: number;
    population_size?: number | null;
    time_limit_ms?: number | null;
    scenario: string;
    scenario_seed: number;
    algorithm_seed: number;
    config: ResearchConfig;
    orders: Order[];
    items: Item[];
    tasks: Task[];
    robots: Robot[];
    carriers: Carrier[];
    packages: {
        id: string;
        order_id: string;
        item_ids: string[];
        completed_s: number;
        dock_id?: string | null;
        world_position?: [number, number, number] | null;
    }[];
    packing: {
        id: string;
        physical_id?: string | null;
        world_position?: [number, number, number] | null;
        access_point?: [number, number] | null;
        order_id: string | null;
        item_ids: string[];
        remaining_s: number;
        failed_until_s: number | null;
    }[];
    zones: {
        id: string;
        layout_zone_id?: string;
        display_name?: string;
        bounds?: [number, number, number, number];
        rack_count?: number;
        induction_id?: string;
        mean_route_distance_m?: number;
        queued: number;
        local_claims: number;
        buffer_occupancy: number;
        buffer_slots: number;
        robot_ids: string[];
        eligible_robots?: number;
        ready_estimates: Record<string, number>;
    }[];
    belt: {
        stopped: boolean;
        restore_at_s: number | null;
    };
    consolidation: {
        reserved_slots: number;
        capacity_slots: number;
        orders: Record<string, number>;
        slot_map?: Record<string, string>;
    };
    reservations: Reservation[];
    schedule?: Record<string, unknown> | null;
    plan_timeline?: Record<string, unknown>[];
    reservation_timeline?: Record<string, unknown>[];
    events: ({
        seq: number;
        time_s: number;
        kind: string;
    } & Record<string, unknown>)[];
    decisions: Decision[];
    metrics: Metrics;
    finished: boolean;
    topology?: {
        profile_id: WarehouseProfile;
        layout_id: string;
        layout_sha256: string;
        dimensions_m: [number, number, number];
        rack_count: number;
        belt_length_m: number;
        conveyor_segment_count: number;
        main_loop_segments: {
            id: string;
            role: string;
            direction: string;
            length_m: number;
            start_s: number | null;
            end_s: number | null;
        }[];
        zones: Record<string, {
            zone_id: string;
            layout_zone_id: string;
            display_name: string;
            bounds: [number, number, number, number];
            rack_count: number;
            induction_id: string;
            induction_access_point: [number, number];
            merge_point: [number, number, number];
            belt_entry_m: number;
            mean_route_distance_m: number;
            min_route_distance_m: number;
            max_route_distance_m: number;
            preferred_charger_id: string;
        }>;
        packing_stations: Record<string, {
            id: string;
            physical_id: string;
            center: [number, number, number];
            access_point: [number, number];
            rect: [number, number, number, number];
        }>;
        consolidation_stations: {
            id: string;
            physical_id: string;
            rect: [number, number, number, number];
            center: [number, number, number];
        }[];
        consolidation_slots_coords: Record<string, [number, number, number]>;
        charging_capacity: number;
        charging_stations_total: number;
        occupied_charging_bays: number;
        charging_bays: Record<string, string>;
    } | null;
}
export interface SessionFrame {
    type: 'SNAPSHOT';
    session_id: string;
    revision: number;
    generation: number;
    paused: boolean;
    speed: number;
    error: string | null;
    state: ResearchSnapshot;
}
export type CommandPayload = {
    action: 'PLAY';
    speed: number;
} | {
    action: 'PAUSE';
} | {
    action: 'STEP';
    ticks: number;
} | {
    action: 'RESET';
} | {
    action: 'SET_POLICY';
    policy: Policy;
    interruption_mode?: InterruptionMode;
} | {
    action: 'INJECT';
    kind: 'BELT_STOP' | 'ROBOT_FAILURE' | 'PACKING_FAILURE';
    target?: string;
    duration_s: number;
} | {
    action: 'ADD_ORDER';
    order_id: string;
    zones: string[];
    due_after_s: number;
};
export type ResearchCommand = CommandPayload & {
    command_id: string;
};
export interface ScheduledFault {
    kind: 'ROBOT_FAILURE' | 'BELT_STOP' | 'PACKING_FAILURE';
    target?: string | null;
    at_s: number;
    duration_s: number;
}
export interface StressConfig {
    order_count?: number;
    arrival_interval_s?: number;
    multi_zone_ratio?: number;
    zone_weights?: [number, number, number, number];
    robots_per_zone?: number;
    buffer_slots_per_zone?: number;
    consolidation_slots?: number;
    packing_stations?: number;
    charging_capacity?: number;
    packing_s?: number;
    belt_speed_mps?: number;
    safe_gap_m?: number;
    preparation_cv?: number;
    scheduled_faults?: ScheduledFault[];
}
export interface CreateSession {
    warehouse_profile?: WarehouseProfile;
    scenario: string;
    scenario_seed: number;
    algorithm_seed: number;
    policy: Policy;
    interruption_mode?: InterruptionMode;
    predictor?: PredictorName;
    search_budget: number;
    population_size?: number;
    time_limit_ms?: number;
    planning_horizon_s?: number;
    replan_s?: number;
    commitment_s?: number;
    stress_config?: StressConfig | null;
}
export interface CreateArena {
    warehouse_profile?: WarehouseProfile;
    scenario: string;
    scenario_seed: number;
    algorithm_seed: number;
    interruption_mode?: InterruptionMode;
    include_simple_repair?: boolean;
    predictor?: PredictorName;
    search_budget: number;
    population_size?: number;
    time_limit_ms?: number;
    stress_config?: StressConfig | null;
}
export interface SaveCaseRequest {
    name: string;
    notes?: string;
}
export interface BatchExperimentRequest {
    warehouse_profile?: WarehouseProfile;
    scenario: string;
    policies?: Policy[];
    seeds: number;
    seed_start?: number;
    algorithm_seed?: number;
    search_budget?: number;
    population_size?: number;
    interruption_mode?: InterruptionMode;
    include_simple_repair_h3?: boolean;
    predictor?: PredictorName;
    stress_config?: StressConfig | null;
    case_id?: string | null;
}
