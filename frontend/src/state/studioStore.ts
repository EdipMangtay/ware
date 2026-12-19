import { create } from 'zustand';
import { desktopApi, getSimWsUrl } from '../services/desktopApi';
import type {
  CameraBookmark,
  CameraMode,
  HardwareTelemetry,
  OverlayFlags,
  RenderMode,
  RendererStats,
  SelectionTarget,
  SessionFrame,
  StudioTab,
} from '../types/simulation';

const BOOKMARKS_KEY = 'waretwin_standalone_sim_bookmarks_v1';

function loadBookmarks(): CameraBookmark[] {
  try {
    const raw = localStorage.getItem(BOOKMARKS_KEY);
    if (!raw) {
      return [
        { id: 'bm-overview', name: 'Genel Kuşbakışı', position: [134, 72, 178], target: [108, 2, 60] },
        { id: 'bm-pack', name: 'Paketleme & Konsolidasyon', position: [115, 28, 152], target: [98, 2, 114] },
        { id: 'bm-z1', name: 'Bölge 1 · Hassas Toplama', position: [-22, 26, 44], target: [26, 2, 32] },
        { id: 'bm-aisle', name: 'Ana Koridor İçi', position: [90, 6.5, 108], target: [90, 2.2, 22] },
      ];
    }
    return JSON.parse(raw) as CameraBookmark[];
  } catch {
    return [];
  }
}

interface StudioState {
  frame: SessionFrame | null;
  connected: boolean;
  loading: boolean;
  error: string | null;
  hardware: HardwareTelemetry | null;
  availablePolicies: string[];

  activeTab: StudioTab;
  trackedOrderId: string | null;

  renderMode: RenderMode;
  rendererStats: RendererStats;
  cameraMode: CameraMode;
  cameraCommand: {
    seq: number;
    position: [number, number, number];
    target: [number, number, number];
  } | null;
  liveCameraPose: { position: [number, number, number]; target: [number, number, number] };
  bookmarks: CameraBookmark[];
  overlays: OverlayFlags;
  selection: SelectionTarget | null;
  inspectorOpen: boolean;
  presentationMode: boolean;
  showMiniMap: boolean;
  showDiagnosticsModal: boolean;

  setRenderMode: (mode: RenderMode) => void;
  setRendererStats: (stats: RendererStats) => void;
  setCameraMode: (mode: CameraMode) => void;
  flyTo: (position: [number, number, number], target: [number, number, number]) => void;
  updateLiveCameraPose: (position: [number, number, number], target: [number, number, number]) => void;
  addBookmark: (name: string) => void;
  removeBookmark: (id: string) => void;
  toggleOverlay: (key: keyof OverlayFlags) => void;
  setSelection: (sel: SelectionTarget | null) => void;
  setInspectorOpen: (v: boolean) => void;
  setPresentationMode: (v: boolean) => void;
  setShowMiniMap: (v: boolean) => void;
  setShowDiagnosticsModal: (v: boolean) => void;
  setActiveTab: (tab: StudioTab) => void;
  setTrackedOrderId: (id: string | null) => void;
  openOrderTracking: (orderId?: string) => void;
  focusOrderIn3D: (orderId: string) => void;

  bootstrap: () => Promise<void>;
  refreshHardware: () => Promise<void>;
  play: (speed?: number) => Promise<void>;
  pause: () => Promise<void>;
  step: (ticks?: number) => Promise<void>;
  reset: () => Promise<void>;
  applyConfig: (cfg: {
    robots_per_zone: number;
    buffer_slots_per_zone: number;
    consolidation_slots: number;
    packing_stations: number;
    robot_speed_mps: number;
    belt_speed_mps: number;
    arrival_interval_s: number;
    disruption_scenario?: 'none' | 'standard';
  }) => Promise<void>;
  setPolicy: (policy: string) => Promise<void>;
  injectDisruption: (kind: 'ROBOT_FAILURE' | 'BELT_STOP' | 'PACKING_FAILURE', target: string | null, durationS: number) => Promise<void>;
  addManualOrder: (zones: string[]) => Promise<void>;
}

let activeWs: WebSocket | null = null;
let reconnectTimer: number | null = null;

export const useStudioStore = create<StudioState>((set, get) => {
  function connectWs() {
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (activeWs) {
      try {
        activeWs.close();
      } catch {
        // ignore
      }
      activeWs = null;
    }
    const ws = new WebSocket(getSimWsUrl());
    activeWs = ws;
    ws.onopen = () => set({ connected: true, error: null });
    ws.onmessage = (evt) => {
      try {
        const frame = JSON.parse(evt.data) as SessionFrame;
        set({ frame, connected: true });
      } catch {
        // ignore
      }
    };
    ws.onclose = () => {
      if (activeWs === ws) {
        set({ connected: false });
        reconnectTimer = window.setTimeout(connectWs, 1000);
      }
    };
  }

  return {
    frame: null,
    connected: false,
    loading: true,
    error: null,
    hardware: null,
    availablePolicies: ['B1', 'B2', 'B3', 'P1'],

    activeTab: '3d',
    trackedOrderId: null,

    renderMode: 'desktop_ultra_pbr',
    rendererStats: {
      activeApi: 'RTX Studio PBR · 4K Gölgeler (WebGL 2)',
      fps: 0,
      frameTimeMs: 0,
      drawCalls: 0,
      triangles: 0,
      dpr: 1.5,
      jsHeapMb: null,
    },
    cameraMode: 'orbit',
    cameraCommand: null,
    liveCameraPose: { position: [134, 72, 178], target: [108, 2, 60] },
    bookmarks: loadBookmarks(),
    overlays: {
      robotTasks: true,
      orderHighlights: true,
      safeHeadway: true,
      zoneHeatmaps: false,
      failureBeacons: true,
      labels: false,
      cutawayRoof: true,
      volumetricLights: false,
    },
    selection: null,
    inspectorOpen: true,
    presentationMode: false,
    showMiniMap: true,
    showDiagnosticsModal: false,

    setRenderMode: (renderMode) => set({ renderMode }),
    setRendererStats: (rendererStats) => set({ rendererStats }),
    setCameraMode: (cameraMode) => set({ cameraMode }),
    flyTo: (position, target) =>
      set((s) => ({
        cameraMode: 'orbit',
        cameraCommand: { seq: (s.cameraCommand?.seq ?? 0) + 1, position, target },
      })),
    updateLiveCameraPose: (position, target) => set({ liveCameraPose: { position, target } }),
    addBookmark: (name) => {
      const trimmed = name.trim() || `Görünüm ${get().bookmarks.length + 1}`;
      const pose = get().liveCameraPose;
      const next: CameraBookmark[] = [
        ...get().bookmarks,
        { id: `bm-${Date.now()}`, name: trimmed, position: [...pose.position], target: [...pose.target] },
      ];
      try {
        localStorage.setItem(BOOKMARKS_KEY, JSON.stringify(next));
      } catch {
        // ignore
      }
      set({ bookmarks: next });
    },
    removeBookmark: (id) => {
      const next = get().bookmarks.filter((b) => b.id !== id);
      try {
        localStorage.setItem(BOOKMARKS_KEY, JSON.stringify(next));
      } catch {
        // ignore
      }
      set({ bookmarks: next });
    },
    toggleOverlay: (key) => set((s) => ({ overlays: { ...s.overlays, [key]: !s.overlays[key] } })),
    setSelection: (selection) => set({ selection }),
    setInspectorOpen: (inspectorOpen) => set({ inspectorOpen }),
    setPresentationMode: (presentationMode) => set({ presentationMode, inspectorOpen: !presentationMode }),
    setShowMiniMap: (showMiniMap) => set({ showMiniMap }),
    setShowDiagnosticsModal: (showDiagnosticsModal) => set({ showDiagnosticsModal }),
    setActiveTab: (activeTab) => set({ activeTab }),
    setTrackedOrderId: (trackedOrderId) => set({ trackedOrderId }),
    openOrderTracking: (orderId) =>
      set((s) => ({
        activeTab: 'orders',
        trackedOrderId: orderId ?? (s.selection?.kind === 'order' ? s.selection.id : s.trackedOrderId),
      })),
    focusOrderIn3D: (orderId) =>
      set({
        activeTab: '3d',
        selection: { kind: 'order', id: orderId },
        inspectorOpen: true,
      }),

    refreshHardware: async () => {
      try {
        const hw = await desktopApi.hardware();
        set({ hardware: hw });
      } catch {
        // ignore
      }
    },

    bootstrap: async () => {
      set({ loading: true, error: null });
      try {
        const [frame, hw, pols] = await Promise.all([
          desktopApi.getState(),
          desktopApi.hardware().catch(() => null),
          desktopApi.getPolicies().catch(() => null),
        ]);
        set({
          frame,
          hardware: hw,
          availablePolicies: pols?.available?.length ? pols.available : ['B1', 'B2', 'B3', 'P1'],
          loading: false,
        });
        connectWs();
      } catch (err) {
        set({ loading: false, error: err instanceof Error ? err.message : String(err) });
      }
    },

    play: async (speed) => {
      const frame = await desktopApi.sendCommand({ action: 'PLAY', speed: speed ?? get().frame?.speed ?? 1.0 });
      set({ frame });
    },

    pause: async () => {
      const frame = await desktopApi.sendCommand({ action: 'PAUSE' });
      set({ frame });
    },

    step: async (ticks = 5) => {
      const frame = await desktopApi.sendCommand({ action: 'STEP', ticks });
      set({ frame });
    },

    reset: async () => {
      const frame = await desktopApi.sendCommand({ action: 'RESET' });
      set({ frame, selection: null });
    },

    applyConfig: async (cfg) => {
      const frame = await desktopApi.updateConfig(cfg);
      set({ frame, selection: null });
    },

    setPolicy: async (policy) => {
      const frame = await desktopApi.updateConfig({ policy });
      set({ frame, selection: null });
    },

    injectDisruption: async (kind, target, durationS) => {
      const frame = await desktopApi.sendCommand({ action: 'INJECT', kind, target, duration_s: durationS });
      set({ frame });
    },

    addManualOrder: async (zones) => {
      const frame = await desktopApi.sendCommand({ action: 'ADD_ORDER', zones });
      const newest = frame.state.orders[frame.state.orders.length - 1];
      set({ frame, selection: newest ? { kind: 'order', id: newest.id } : null });
    },
  };
});
