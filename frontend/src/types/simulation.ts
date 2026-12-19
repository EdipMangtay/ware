export type RenderMode = 'desktop_ultra_pbr' | 'desktop_balanced' | 'desktop_performance';

export type StudioTab = '3d' | 'orders' | 'decisions';

export type CameraMode =
  | 'orbit'
  | 'top'
  | 'fpv'
  | 'freefly'
  | 'follow_robot'
  | 'cinematic'
  | 'tour';

export interface SimConfigState {
  tick_s: number;
  robots_per_zone: number;
  buffer_slots_per_zone: number;
  consolidation_slots: number;
  packing_stations: number;
  robot_speed_mps: number;
  belt_length_m: number;
  belt_speed_mps: number;
  carrier_length_m: number;
  safe_gap_m: number;
  arrival_interval_s: number;
  battery_tasks: number;
  seed: number;
  policy?: string;
  robot_rule?: string;
  max_open_orders?: number;
  disruption_scenario?: string | null;
}

export interface PlannerSummary {
  J_best: number | null;
  J_incumbent: number | null;
  J_B1: number | null;
  J_B2: number | null;
  accepted: boolean;
  evaluations: number;
  iterations: number;
  wall_ms: number;
  changed_task_positions: number;
  changed_release_positions: number;
  trigger?: string;
  plan_version?: number;
  time_s?: number;
}

export interface PoliciesResponse {
  available: string[];
  active: string;
}

export interface Order {
  id: string;
  arrival_s: number;
  due_s: number;
  status: string;
  item_ids: string[];
  missing_count: number;
  packing_station_id: string | null;
  completed_s: number | null;
}

export interface Task {
  id: string;
  order_id: string;
  item_id: string;
  zone_id: string;
  rack_id: string;
  pick_pos: [number, number];
  status: string;
  robot_id: string | null;
}

export interface Robot {
  id: string;
  zone_id: string;
  lane: number;
  state: string;
  task_id: string | null;
  position: [number, number, number];
  heading: number;
  jobs_since_charge: number;
  failed_until_s: number | null;
  charger_id: string | null;
}

export interface Carrier {
  id: string;
  item_id: string;
  order_id: string;
  zone_id: string;
  task_id: string;
  state: string;
  position_m: number;
  buffer_slot_idx: number;
  consolidation_slot_id: string | null;
  world_position: [number, number, number];
  world_yaw: number;
}

export interface PackingStation {
  id: string;
  physical_id: string;
  world_position: [number, number, number];
  order_id: string | null;
  remaining_s: number;
  failed_until_s: number | null;
}

export interface ZoneState {
  id: string;
  name: string;
  queued: number;
  local_claims: number;
  buffer_slots: number;
}

export interface SimSnapshot {
  tick: number;
  time_s: number;
  tick_s: number;
  policy?: string;
  robot_rule?: string;
  planner?: PlannerSummary | null;
  config: SimConfigState;
  belt: { stopped: boolean; restore_at_s: number | null };
  consolidation: { reserved_slots: number; capacity_slots: number };
  zones: ZoneState[];
  robots: Robot[];
  carriers: Carrier[];
  tasks: Task[];
  orders: Order[];
  packing: PackingStation[];
  packages: {
    id: string;
    order_id: string;
    item_ids: string[];
    completed_s: number;
    dock_id: string;
    world_position: [number, number, number];
  }[];
  charging_bays: Record<string, string>;
  metrics: {
    completed_orders: number;
    open_orders: number;
    mean_completion_s: number | null;
    throughput_per_hour: number;
    on_belt_carriers: number;
    rack_count: number;
  };
}

export interface SessionFrame {
  revision: number;
  paused: boolean;
  speed: number;
  state: SimSnapshot;
}

export interface HardwareTelemetry {
  host: {
    os: string;
    cpu_logical: number;
    cpu_physical: number;
    cpu_util_pct: number | null;
    ram_used_gb: number | null;
    ram_total_gb: number | null;
  };
  gpu: {
    available: boolean;
    primary: {
      name: string;
      driver_version: string;
      vram_total_mb: number | null;
      vram_used_mb: number | null;
      gpu_util_pct: number | null;
      temp_c: number | null;
      power_draw_w: number | null;
      clock_mhz: number | null;
    } | null;
    reason: string | null;
  };
}

export interface RendererStats {
  activeApi: string;
  fps: number;
  frameTimeMs: number;
  drawCalls: number;
  triangles: number;
  dpr: number;
  jsHeapMb: number | null;
}

export interface OverlayFlags {
  robotTasks: boolean;
  orderHighlights: boolean;
  safeHeadway: boolean;
  zoneHeatmaps: boolean;
  failureBeacons: boolean;
  labels: boolean;
  cutawayRoof: boolean;
  volumetricLights: boolean;
}

export interface SelectionTarget {
  kind: 'robot' | 'order' | 'carrier' | 'zone' | 'packing';
  id: string;
}

export interface CameraBookmark {
  id: string;
  name: string;
  position: [number, number, number];
  target: [number, number, number];
}

export interface SimEventRecord {
  time_s: number;
  type: string;
  order_id: string | null;
  item_id: string | null;
  task_id: string | null;
  carrier_id: string | null;
  resource_id: string | null;
  from_state: string | null;
  to_state: string | null;
}

export interface DecisionLogEntry {
  time_s: number;
  policy: string;
  kind: string;
  details: Record<string, unknown>;
}

export interface OrderSummaryRow {
  id: string;
  arrival_s: number;
  due_s: number;
  status: string;
  admitted: boolean;
  admitted_s: number | null;
  packing_station_id: string | null;
  completed_s: number | null;
  item_count: number;
  missing_count: number;
  ready_count: number;
  zones: string[];
  age_s: number;
  is_late: boolean;
  mean_buffer_wait_s: number | null;
  mean_consolidation_wait_s: number | null;
  planned_reservation_count: number;
  realized_belt_count: number;
}

export interface OrderItemDetail {
  id: string;
  zone_id: string;
  rack_id: string;
  location: string;
  is_missing: boolean;
  task_id: string | null;
  task_status: string | null;
  robot_id: string | null;
  carrier_id: string | null;
  carrier_state: string | null;
  carrier_position_m: number | null;
  consolidation_slot_id: string | null;
  drop_end_s: number | null;
  belt_enter_s: number | null;
  belt_exit_s: number | null;
  buffer_wait_s: number | null;
  consolidation_wait_s: number | null;
  planned_reservation: {
    entry_time_s: number;
    exit_time_s: number;
    entry_position_m: number;
  } | null;
}

export interface OrderReservationRecord {
  source: 'planned' | 'realized';
  item_id: string;
  carrier_id: string;
  zone_id: string;
  entry_position_m: number;
  entry_time_s: number;
  exit_time_s: number;
  exit_realized: boolean;
  status: string;
}

export interface OrderDetail extends OrderSummaryRow {
  pack_start_s: number | null;
  reserved_consolidation_slots: string[];
  items: OrderItemDetail[];
  reservations: OrderReservationRecord[];
  events: SimEventRecord[];
}

export interface OrderTrackingResponse {
  time_s: number;
  policy: string;
  summary: {
    total_orders: number;
    open_orders: number;
    completed_orders: number;
    late_orders: number;
    mean_buffer_wait_s: number | null;
    mean_consolidation_wait_s: number | null;
  };
  orders: OrderSummaryRow[];
  selected_order: OrderDetail | null;
}

export interface ZoneConstraintRow {
  id: string;
  local_claims: number;
  buffer_slots: number;
  saturated: boolean;
  queued_tasks: number;
  ready_carriers: number;
  active_robots: number;
  failed_robots: number;
  total_robots: number;
}

export interface ActiveDisruptionRow {
  kind: string;
  target: string;
  remaining_s: number;
  restore_at_s: number | null;
}

export interface ActiveConstraints {
  headway_m: number;
  min_observed_headway_m: number | null;
  on_belt_count: number;
  belt_stopped: boolean;
  belt_restore_at_s: number | null;
  belt_speed_mps: number;
  belt_length_m: number;
  consolidation_reserved: number;
  consolidation_capacity: number;
  admitted_open_orders: number;
  whole_order_admission: boolean;
  packing_busy: number;
  packing_failed: number;
  packing_total: number;
  complete_waiting_pack: number;
  starvation_guard_s: number | null;
  starvation_promoted_orders: number;
  zones: ZoneConstraintRow[];
  active_disruptions: ActiveDisruptionRow[];
}

export interface PlanHistoryEntry {
  time_s: number;
  policy: string;
  kind: 'plan' | 'repair';
  plan_version: number | null;
  trigger: string | null;
  J_best: number | null;
  J_incumbent: number | null;
  J_B1: number | null;
  J_B2: number | null;
  accepted: boolean | null;
  evaluations: number | null;
  iterations: number | null;
  wall_ms: number | null;
  changed_task_positions: number;
  changed_release_positions: number;
  moved_tasks: number | null;
  moved_releases: number | null;
}

export interface PlannedReservationRow {
  item_id: string;
  order_id: string;
  zone_id: string;
  entry_position_m: number;
  entry_time_s: number;
  exit_time_s: number;
  realized: boolean;
  item_location: string;
}

export interface DecisionReviewResponse {
  time_s: number;
  policy: string;
  robot_rule: string;
  plan_version: number;
  planner: PlannerSummary | null;
  totals: {
    plan_decisions: number;
    repair_decisions: number;
    changed_task_positions: number;
    changed_release_positions: number;
    total_decisions_logged: number;
    total_events_logged: number;
  };
  active_constraints: ActiveConstraints;
  plan_history: PlanHistoryEntry[];
  planned_reservations: PlannedReservationRow[];
  recent_decisions: DecisionLogEntry[];
  recent_events: SimEventRecord[];
}

export interface DesktopBridgeApi {
  isElectron: boolean;
  apiBaseUrl: string;
  minimize?: () => void;
  maximize?: () => void;
  close?: () => void;
  toggleFullscreen?: () => void;
  savePngDataUrl?: (dataUrl: string, defaultName: string) => Promise<{ saved: boolean; path?: string }>;
}

declare global {
  interface Window {
    waretwinDesktop?: DesktopBridgeApi;
  }
}
