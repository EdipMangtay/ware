import type {
  CatalogResponse,
  ExperimentJob,
  HardwareTelemetry,
  OpenUsdExportResult,
  Policy,
  InterruptionMode,
  SessionFrame,
  WarehouseProfile,
  WarpBenchmarkResult,
} from '../types/simulation';

function getApiBase(): string {
  if (typeof window !== 'undefined' && window.waretwinDesktop?.apiBaseUrl) {
    return window.waretwinDesktop.apiBaseUrl.replace(/\/+$/, '');
  }
  if (typeof window !== 'undefined' && window.location.protocol.startsWith('http')) {
    return window.location.origin;
  }
  return 'http://127.0.0.1:8765';
}

export function getWsUrl(sessionId: string): string {
  const base = getApiBase();
  const wsBase = base.replace(/^http/, 'ws');
  return `${wsBase}/ws/sessions/${sessionId}`;
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${getApiBase()}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    const txt = await res.text().catch(() => '');
    throw new Error(txt || `HTTP ${res.status}`);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const desktopApi = {
  baseUrl: getApiBase,

  health: () => req<{ status: string; cpu_workers_max: number }>('/api/health'),
  hardware: () => req<HardwareTelemetry>('/api/hardware'),
  catalog: () => req<CatalogResponse>('/api/catalog'),

  createSession: (params: {
    scenario: string;
    warehouse_profile: WarehouseProfile;
    policy: Policy;
    interruption_mode: InterruptionMode;
    scenario_seed?: number;
    algorithm_seed?: number;
    search_budget?: number;
    stress_config?: Record<string, unknown> | null;
  }) =>
    req<SessionFrame>('/api/sessions', {
      method: 'POST',
      body: JSON.stringify({
        scenario: params.scenario,
        warehouse_profile: params.warehouse_profile,
        policy: params.policy,
        interruption_mode: params.interruption_mode,
        scenario_seed: params.scenario_seed ?? 42,
        algorithm_seed: params.algorithm_seed ?? 7,
        search_budget: params.search_budget ?? 12,
        stress_config: params.stress_config ?? null,
      }),
    }),

  sendCommand: (sessionId: string, body: Record<string, unknown>) =>
    req<SessionFrame>(`/api/sessions/${sessionId}/commands`, {
      method: 'POST',
      body: JSON.stringify({
        command_id: `cmd-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        ...body,
      }),
    }),

  getDiagnostics: (sessionId: string) => req<Record<string, unknown>>(`/api/sessions/${sessionId}/diagnostics`),

  exportUsd: (sessionId: string, filename?: string) =>
    req<OpenUsdExportResult>(`/api/sessions/${sessionId}/export/usd`, {
      method: 'POST',
      body: JSON.stringify({ filename: filename ?? null }),
    }),

  downloadUrl: (path: string) => `${getApiBase()}${path}`,

  // 14-Core Parallel Experiments
  startExperiment: (params: {
    scenario: string;
    warehouse_profile: WarehouseProfile;
    policies: Policy[];
    include_h3_repair: boolean;
    seeds: number;
    seed_start: number;
    search_budget: number;
    workers?: number;
  }) =>
    req<ExperimentJob>('/api/experiments/start', {
      method: 'POST',
      body: JSON.stringify(params),
    }),

  listExperiments: () => req<{ max_workers: number; jobs: ExperimentJob[] }>('/api/experiments'),
  getExperiment: (jobId: string) => req<ExperimentJob>(`/api/experiments/${jobId}`),

  // RTX 5070 NVIDIA Warp CUDA Lab
  runWarpBenchmark: (sessionId?: string | null, batchSizes?: number[]) =>
    req<WarpBenchmarkResult>('/api/gpu/warp-benchmark', {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId ?? null, batch_sizes: batchSizes ?? null }),
    }),

  visCapabilities: () => req<Record<string, unknown>>('/api/visualization/capabilities'),
};
