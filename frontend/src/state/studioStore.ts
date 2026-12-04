import { create } from 'zustand';
import { desktopApi, getWsUrl } from '../services/desktopApi';
import type {
  CameraBookmark,
  CameraMode,
  CatalogResponse,
  HardwareTelemetry,
  InterruptionMode,
  OverlayFlags,
  Policy,
  RenderMode,
  RendererStats,
  SelectionTarget,
  SessionFrame,
  StudioTab,
  WarehouseProfile,
} from '../types/simulation';

const BOOKMARKS_KEY = 'waretwin_desktop_camera_bookmarks_v2';

function loadBookmarks(): CameraBookmark[] {
  try {
    const raw = localStorage.getItem(BOOKMARKS_KEY);
    if (!raw) {
      return [
        { id: 'bm-overview', name: 'Genel Kuşbakışı', position: [145, 92, 182], target: [90, 2, 60] },
        { id: 'bm-pack', name: 'Paketleme & Konsolidasyon', position: [115, 28, 152], target: [98, 2, 114] },
        { id: 'bm-z1', name: 'Bölge 1 · IND-A', position: [-26, 26, 46], target: [24, 2, 30] },
        { id: 'bm-aisle', name: 'Ana Koridor İçi', position: [90, 6.5, 108], target: [90, 2.2, 22] },
      ];
    }
    return JSON.parse(raw) as CameraBookmark[];
  } catch {
    return [];
  }
}

interface StudioState {
  tab: StudioTab;
  catalog: CatalogResponse | null;
  frame: SessionFrame | null;
  connected: boolean;
  loading: boolean;
  error: string | null;
  hardware: HardwareTelemetry | null;
  rtxBridgeAvailable: boolean;
  rtxBridgeReason: string;

  // Session config
  scenario: string;
  warehouseProfile: WarehouseProfile;
  policy: Policy;
  interruptionMode: InterruptionMode;
  scenarioSeed: number;
  searchBudget: number;
  customCapacities: {
    robots_per_zone: number;
    buffer_slots_per_zone: number;
    consolidation_slots: number;
    packing_stations: number;
  };

  // Visual & Camera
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

  // Actions
  setTab: (tab: StudioTab) => void;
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

  // Backend sync
  bootstrap: () => Promise<void>;
  refreshHardware: () => Promise<void>;
  startNewSession: (overrides?: Partial<{
    scenario: string;
    warehouseProfile: WarehouseProfile;
    policy: Policy;
    interruptionMode: InterruptionMode;
    scenarioSeed: number;
    searchBudget: number;
    robots_per_zone: number;
    buffer_slots_per_zone: number;
    consolidation_slots: number;
    packing_stations: number;
  }>) => Promise<void>;
  play: (speed?: number) => Promise<void>;
  pause: () => Promise<void>;
  step: (ticks?: number) => Promise<void>;
  reset: () => Promise<void>;
  setPolicyLive: (policy: Policy, interruptionMode?: InterruptionMode) => Promise<void>;
  injectDisruption: (kind: 'ROBOT_FAILURE' | 'BELT_STOP' | 'PACKING_FAILURE', target: string | null, durationS: number) => Promise<void>;
  addManualOrder: (zones: string[], dueAfterS: number) => Promise<void>;
}

let activeWs: WebSocket | null = null;
let reconnectTimer: number | null = null;

export const useStudioStore = create<StudioState>((set, get) => {
  function attachWebSocket(sessionId: string) {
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
    const ws = new WebSocket(getWsUrl(sessionId));
    activeWs = ws;
    ws.onopen = () => set({ connected: true, error: null });
    ws.onmessage = (evt) => {
      try {
        const frame = JSON.parse(evt.data) as SessionFrame;
        set({ frame, connected: true });
      } catch {
        // ignore malformed frame
      }
    };
    ws.onclose = () => {
      if (activeWs === ws) {
        set({ connected: false });
        reconnectTimer = window.setTimeout(() => {
          const cur = get().frame?.session_id;
          if (cur === sessionId) attachWebSocket(sessionId);
        }, 1200);
      }
    };
  }

  return {
    tab: 'twin',
    catalog: null,
    frame: null,
    connected: false,
    loading: true,
    error: null,
    hardware: null,
    rtxBridgeAvailable: false,
    rtxBridgeReason: 'Omniverse Kit RTX sunucusu şu an çalışmıyor (isteğe bağlı).',

    scenario: 'large_balanced',
    warehouseProfile: 'large_warehouse_v1',
    policy: 'gwo_integrated',
    interruptionMode: 'replanning',
    scenarioSeed: 5001,
    searchBudget: 12,
    customCapacities: {
      robots_per_zone: 4,
      buffer_slots_per_zone: 6,
      consolidation_slots: 24,
      packing_stations: 5,
    },

    renderMode: 'desktop_ultra_pbr',
    rendererStats: {
      activeApi: 'RTX Studio PBR (WebGL 2 + HDR Bloom)',
      fps: 0,
      frameTimeMs: 0,
      drawCalls: 0,
      triangles: 0,
      dpr: 1.5,
      geometries: 0,
      textures: 0,
      jsHeapMb: null,
      fallbackNote: null,
    },
    cameraMode: 'orbit',
    cameraCommand: null,
    liveCameraPose: { position: [145, 92, 182], target: [90, 2, 60] },
    bookmarks: loadBookmarks(),
    overlays: {
      robotTasks: true,
      orderHighlights: true,
      conveyorReservations: true,
      safeHeadway: true,
      zoneHeatmaps: false,
      failureBeacons: true,
      gwoPlanDiff: true,
      labels: false,
      cutawayRoof: true,
      volumetricLights: false,
    },
    selection: null,
    inspectorOpen: true,
    presentationMode: false,
    showMiniMap: true,
    showDiagnosticsModal: false,

    setTab: (tab) => set({ tab }),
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
        // ignore storage failure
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
    toggleOverlay: (key) =>
      set((s) => ({ overlays: { ...s.overlays, [key]: !s.overlays[key] } })),
    setSelection: (selection) => set({ selection }),
    setInspectorOpen: (inspectorOpen) => set({ inspectorOpen }),
    setPresentationMode: (presentationMode) =>
      set({ presentationMode, inspectorOpen: !presentationMode }),
    setShowMiniMap: (showMiniMap) => set({ showMiniMap }),
    setShowDiagnosticsModal: (showDiagnosticsModal) => set({ showDiagnosticsModal }),

    refreshHardware: async () => {
      try {
        const hw = await desktopApi.hardware();
        set({ hardware: hw });
      } catch {
        // keep last telemetry
      }
    },

    bootstrap: async () => {
      set({ loading: true, error: null });
      try {
        const [catalog, hw, visCaps] = await Promise.all([
          desktopApi.catalog(),
          desktopApi.hardware().catch(() => null),
          desktopApi.visCapabilities().catch(() => null),
        ]);
        const rtxStream = (visCaps as { rtx_streaming?: { available?: boolean; reason?: string } } | null)?.rtx_streaming;
        const defaultScenario = catalog.scenarios.includes('large_balanced')
          ? 'large_balanced'
          : (catalog.scenarios[0] ?? 'balanced');
        set({
          catalog,
          hardware: hw,
          scenario: defaultScenario,
          rtxBridgeAvailable: Boolean(rtxStream?.available),
          rtxBridgeReason: rtxStream?.reason ?? 'Omniverse Kit RTX sunucusu aktif değil.',
        });
        await get().startNewSession({ scenario: defaultScenario });
        // Advance 25 ticks initially so the warehouse opens ALIVE with moving robots, carriers, and active GWO plan!
        const sid = get().frame?.session_id;
        if (sid) {
          const stepped = await desktopApi.sendCommand(sid, { action: 'STEP', ticks: 25 });
          set({ frame: stepped });
          // Auto-play at 1x speed so the digital twin comes alive immediately!
          const playing = await desktopApi.sendCommand(sid, { action: 'PLAY', speed: 1.5 });
          set({ frame: playing });
        }
        set({ loading: false });
      } catch (err) {
        set({ loading: false, error: err instanceof Error ? err.message : String(err) });
      }
    },

    startNewSession: async (overrides) => {
      const s = get();
      const scenario = overrides?.scenario ?? s.scenario;
      const warehouseProfile = overrides?.warehouseProfile ?? s.warehouseProfile;
      const policy = overrides?.policy ?? s.policy;
      const interruptionMode = overrides?.interruptionMode ?? s.interruptionMode;
      const scenarioSeed = overrides?.scenarioSeed ?? s.scenarioSeed;
      const searchBudget = overrides?.searchBudget ?? s.searchBudget;
      const caps = {
        robots_per_zone: overrides?.robots_per_zone ?? s.customCapacities.robots_per_zone,
        buffer_slots_per_zone: overrides?.buffer_slots_per_zone ?? s.customCapacities.buffer_slots_per_zone,
        consolidation_slots: overrides?.consolidation_slots ?? s.customCapacities.consolidation_slots,
        packing_stations: overrides?.packing_stations ?? s.customCapacities.packing_stations,
      };
      const isCustom =
        overrides?.robots_per_zone !== undefined ||
        overrides?.buffer_slots_per_zone !== undefined ||
        overrides?.consolidation_slots !== undefined ||
        overrides?.packing_stations !== undefined;

      set({
        scenario,
        warehouseProfile,
        policy,
        interruptionMode,
        scenarioSeed,
        searchBudget,
        customCapacities: caps,
        error: null,
      });

      const frame = await desktopApi.createSession({
        scenario,
        warehouse_profile: warehouseProfile,
        policy,
        interruption_mode: interruptionMode,
        scenario_seed: scenarioSeed,
        search_budget: searchBudget,
        stress_config: isCustom ? caps : null,
      });
      set({ frame, selection: null });
      attachWebSocket(frame.session_id);
    },

    play: async (speed) => {
      const sid = get().frame?.session_id;
      if (!sid) return;
      const frame = await desktopApi.sendCommand(sid, { action: 'PLAY', speed: speed ?? get().frame?.speed ?? 1.5 });
      set({ frame });
    },

    pause: async () => {
      const sid = get().frame?.session_id;
      if (!sid) return;
      const frame = await desktopApi.sendCommand(sid, { action: 'PAUSE' });
      set({ frame });
    },

    step: async (ticks = 1) => {
      const sid = get().frame?.session_id;
      if (!sid) return;
      const frame = await desktopApi.sendCommand(sid, { action: 'STEP', ticks });
      set({ frame });
    },

    reset: async () => {
      const sid = get().frame?.session_id;
      if (!sid) return;
      const frame = await desktopApi.sendCommand(sid, { action: 'RESET' });
      set({ frame, selection: null });
    },

    setPolicyLive: async (policy, interruptionMode) => {
      const sid = get().frame?.session_id;
      set({ policy, ...(interruptionMode ? { interruptionMode } : {}) });
      if (!sid) return;
      const frame = await desktopApi.sendCommand(sid, {
        action: 'SET_POLICY',
        policy,
        interruption_mode: interruptionMode ?? get().interruptionMode,
      });
      set({ frame });
    },

    injectDisruption: async (kind, target, durationS) => {
      const sid = get().frame?.session_id;
      if (!sid) return;
      const frame = await desktopApi.sendCommand(sid, {
        action: 'INJECT',
        kind,
        target,
        duration_s: durationS,
      });
      set({ frame });
    },

    addManualOrder: async (zones, dueAfterS) => {
      const sid = get().frame?.session_id;
      if (!sid) return;
      const id = `MAN-${Math.floor(Date.now() % 100000)}`;
      const frame = await desktopApi.sendCommand(sid, {
        action: 'ADD_ORDER',
        order_id: id,
        zones,
        due_after_s: dueAfterS,
      });
      set({ frame, selection: { kind: 'order', id } });
    },
  };
});
