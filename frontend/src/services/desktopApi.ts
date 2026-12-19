import type {
  DecisionReviewResponse,
  HardwareTelemetry,
  OrderTrackingResponse,
  PoliciesResponse,
  SessionFrame,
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

export function getSimWsUrl(): string {
  return `${getApiBase().replace(/^http/, 'ws')}/ws/sim`;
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
  return (await res.json()) as T;
}

export const desktopApi = {
  health: () => req<{ status: string }>('/api/health'),
  hardware: () => req<HardwareTelemetry>('/api/hardware'),
  getPolicies: () => req<PoliciesResponse>('/api/policies'),
  getState: () => req<SessionFrame>('/api/state'),
  getOrders: (orderId?: string | null) =>
    req<OrderTrackingResponse>(
      orderId ? `/api/orders?order_id=${encodeURIComponent(orderId)}` : '/api/orders',
    ),
  getDecisions: (limit = 150) =>
    req<DecisionReviewResponse>(`/api/decisions?limit=${encodeURIComponent(String(limit))}`),
  sendCommand: (body: Record<string, unknown>) =>
    req<SessionFrame>('/api/commands', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateConfig: (body: Record<string, unknown>) =>
    req<SessionFrame>('/api/config', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};
