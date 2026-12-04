export type Policy = 'fifo' | 'order_aware' | 'gwo_conveyor' | 'local_search' | 'gwo_integrated';
export type PolicyCode = 'B1' | 'B2' | 'B3' | 'B4' | 'P1';
export type InterruptionMode = 'replanning' | 'simple_repair';
export type WarehouseProfile = 'large_warehouse_v1' | 'benchmark_4zone';
export type StudioTab = 'twin' | 'orders' | 'experiments' | 'gpu_lab';

export type RenderMode =
  | 'desktop_ultra_pbr'
  | 'desktop_balanced'
  | 'desktop_performance'
  | 'desktop_webgpu'
  | 'omniverse_rtx';

export type CameraMode =
  | 'orbit'
  | 'top'
  | 'fpv'
  | 'freefly'
  | 'follow_robot'
  | 'cinematic'
  | 'tour';

export interface PolicyDetail {
  id: Policy;
  code: PolicyCode;
  name: string;
  short_name: string;
  description: string;
  uses_search: boolean;
  modifies_preparation: boolean;
  modifies_conveyor: boolean;
}

export interface CatalogResponse {
  schema_version: string;
  policies: Policy[];
  policy_details: PolicyDetail[];
  interruption_modes: InterruptionMode[];
  interruption_mode_details: { id: InterruptionMode; name: string; short_name: string; description: string }[];
  predictors: string[];
  scenarios: string[];
  warehouse_profiles: {
    id: WarehouseProfile;
    name: string;
    description: string;
    dimensions_m: [number, number, number] | null;
    rack_count: number | null;
    belt_length_m: number;
  }[];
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
  waiting_durations_s?: {
    total_s: number;
    admission_s: number;
    local_buffer_max_s: number;
    consolidation_s: number;
    packing_queue_s: number;
  };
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
  position: [number, number, number];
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
  status?: string;
  reason?: string;
}

export interface Decision {
  id: string;
  time_s: number;
  policy: Policy;
  policy_code?: PolicyCode;
  interruption_mode?: InterruptionMode;
  response_type?: string;
  trigger: string;
  plan_version?: number;
  evaluations: number;
  score: number | null;
  predicted_objective_s?: number | null;
  compute_ms: number;
  fallback: boolean;
  explanation: string;
  preparation: string[];
  conveyor: string[];
  cohort: string[];
  original_plan?: { preparation: string[]; conveyor: string[] };
  revised_plan?: { preparation: string[]; conveyor: string[] };
  changed_priorities?: {
    preparation_changed: boolean;
    conveyor_changed: boolean;
    any_changed: boolean;
    preparation_changed_count: number;
    conveyor_changed_count: number;
  };
  active_constraints?: {
    belt_stopped: boolean;
    failed_robots: string[];
    failed_packing_stations: string[];
    saturated_local_buffers: string[];
    consolidation_reserved: number;
    consolidation_capacity: number;
    consolidation_saturated: boolean;
    open_orders_in_cohort: number;
  };
  convergence?: {
    generation: number;
    best_score: number | null;
    alpha_score?: number | null;
    beta_score?: number | null;
    delta_score?: number | null;
  }[];
}

export interface ResearchSnapshot {
  schema_version: '2.0';
  tick: number;
  time_s: number;
  tick_s: number;
  policy: Policy;
  policy_code: PolicyCode;
  interruption_mode?: InterruptionMode;
  predictor?: string;
  scenario: string;
  scenario_seed: number;
  algorithm_seed: number;
  config: {
    tick_s: number;
    zones: { id: string; entry_m: number; robots: number; buffer_slots: number; pick_distance_m: number }[];
    robot_speed_mps: number;
    belt_length_m: number;
    belt_speed_mps: number;
    carrier_length_m: number;
    safe_gap_m: number;
    consolidation_slots: number;
    packing_stations: number;
    packing_s: number;
    battery_tasks?: number;
    warehouse_profile?: WarehouseProfile;
  };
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
    order_id: string | null;
    item_ids: string[];
    remaining_s: number;
    failed_until_s: number | null;
  }[];
  zones: {
    id: string;
    display_name?: string;
    queued: number;
    local_claims: number;
    buffer_occupancy: number;
    buffer_slots: number;
    robot_ids: string[];
  }[];
  belt: { stopped: boolean; restore_at_s: number | null };
  consolidation: {
    reserved_slots: number;
    capacity_slots: number;
    orders: Record<string, number>;
    slot_map?: Record<string, string>;
  };
  reservations: Reservation[];
  events: ({ seq: number; time_s: number; kind: string } & Record<string, unknown>)[];
  decisions: Decision[];
  metrics: Record<string, number | string | boolean | null | unknown>;
  finished: boolean;
  topology?: {
    profile_id: WarehouseProfile;
    dimensions_m: [number, number, number];
    rack_count: number;
    belt_length_m: number;
    consolidation_slots_coords: Record<string, [number, number, number]>;
    packing_stations: Record<string, { id: string; center: [number, number, number]; rect: [number, number, number, number] }>;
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

export interface HardwareTelemetry {
  timestamp_s: number;
  host: {
    os: string;
    machine: string;
    processor: string;
    python: string;
    cpu_logical: number;
    cpu_physical: number;
    cpu_util_pct: number | null;
    per_core_pct: number[];
    ram_total_gb: number | null;
    ram_used_gb: number | null;
    ram_pct: number | null;
    backend_rss_mb: number | null;
  };
  gpu: {
    available: boolean;
    primary: {
      name: string;
      driver_version: string;
      vram_total_mb: number | null;
      vram_used_mb: number | null;
      vram_free_mb: number | null;
      gpu_util_pct: number | null;
      mem_util_pct: number | null;
      temp_c: number | null;
      power_draw_w: number | null;
      power_limit_w: number | null;
      clock_mhz: number | null;
      clock_max_mhz: number | null;
      fan_pct: number | null;
      compute_cap: string;
      rtx_capable: boolean;
      cuda_capable: boolean;
    } | null;
    reason: string | null;
  };
  accelerators: {
    openusd_available: boolean;
    openusd_version: string | null;
    warp_available: boolean;
    warp_version: string | null;
    warp_cuda_available: boolean;
    warp_cuda_device: string | null;
  };
}

export interface RendererStats {
  activeApi: string;
  fps: number;
  frameTimeMs: number;
  drawCalls: number;
  triangles: number;
  dpr: number;
  geometries: number;
  textures: number;
  jsHeapMb: number | null;
  fallbackNote: string | null;
}

export interface OverlayFlags {
  robotTasks: boolean;
  orderHighlights: boolean;
  conveyorReservations: boolean;
  safeHeadway: boolean;
  zoneHeatmaps: boolean;
  failureBeacons: boolean;
  gwoPlanDiff: boolean;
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

export interface ExperimentJob {
  job_id: string;
  status: 'running' | 'completed' | 'failed';
  scenario: string;
  warehouse_profile: string;
  seeds: number;
  seed_start: number;
  search_budget: number;
  workers: number;
  total_runs: number;
  completed_runs: number;
  elapsed_s: number;
  cumulative_cpu_s: number;
  parallel_speedup_x: number;
  error: string | null;
  runs: Record<string, unknown>[];
  summary: {
    arms: {
      arm_id: string;
      label: string;
      policy: string;
      interruption_mode: string;
      n_runs: number;
      mean_completion_s: number | null;
      median_completion_s: number | null;
      ci95_completion_s: number | null;
      p95_completion_s: number | null;
      target_miss_pct: number | null;
      mean_decision_ms: number | null;
      mean_consolidation_wait_s: number | null;
      mean_buffer_wait_s: number | null;
      completed_orders_total: number;
      open_orders_total: number;
    }[];
    paired_comparisons: {
      id: string;
      title: string;
      n_pairs: number;
      mean_diff_s: number;
      median_diff_s: number;
      ci95_diff_s: number | null;
      pct_change: number;
      p1_wins: number;
      note: string;
    }[];
  } | null;
}

export interface WarpBenchmarkResult {
  device: {
    name: string;
    arch: string;
    sm_count: number;
    warp_version: string;
    jit_warmup_ms: number;
  };
  cohort: {
    source: string;
    orders: number;
    items: number;
    headway_s: number;
  };
  batched_objective_j: {
    batch_candidates: number;
    cpu_ms: number;
    gpu_h2d_ms: number;
    gpu_kernel_ms: number;
    gpu_d2h_ms: number;
    gpu_total_ms: number;
    net_speedup_x: number;
    max_abs_score_err_s: number;
    cpu_violations: number;
    gpu_violations: number;
    best_candidate_parity: boolean;
    gpu_deterministic_replay: boolean;
    best_j_score_s: number;
  }[];
  gwo_update_4096x64: {
    cpu_numpy_ms: number;
    gpu_total_ms: number;
    net_speedup_x: number;
    max_abs_err: number;
  };
}

export interface OpenUsdExportResult {
  ok: boolean;
  output_path: string;
  file_size_kb: number;
  usd_version: string;
  export_ms: number;
  prim_count: number;
  instanced_count: number;
  sim_time_s: number;
  policy: string;
  robot_count: number;
  carrier_count: number;
  open_orders: number;
}

export interface DesktopBridgeApi {
  isElectron: boolean;
  apiBaseUrl: string;
  minimize?: () => void;
  maximize?: () => void;
  close?: () => void;
  toggleFullscreen?: () => void;
  openFolder?: (folderPath: string) => Promise<void>;
  savePngDataUrl?: (dataUrl: string, defaultName: string) => Promise<{ saved: boolean; path?: string }>;
  saveTextFile?: (content: string, defaultName: string, ext: string) => Promise<{ saved: boolean; path?: string }>;
}

declare global {
  interface Window {
    waretwinDesktop?: DesktopBridgeApi;
  }
}
