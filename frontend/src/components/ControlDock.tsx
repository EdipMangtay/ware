import { useState } from 'react';
import {
  AlertTriangle,
  Bookmark,
  Camera,
  Eye,
  FastForward,
  Maximize,
  Pause,
  Play,
  Plus,
  RotateCcw,
  Settings2,
  SkipForward,
  SlidersHorizontal,
} from 'lucide-react';
import { useStudioStore } from '../state/studioStore';
import type { CameraMode, InterruptionMode, Policy, WarehouseProfile } from '../types/simulation';

const CAM_MODES: { id: CameraMode; label: string }[] = [
  { id: 'orbit', label: 'Orbit' },
  { id: 'top', label: 'Üst' },
  { id: 'fpv', label: 'İç FPV' },
  { id: 'freefly', label: 'Serbest (WASD)' },
  { id: 'follow_robot', label: 'Robot Takip' },
  { id: 'cinematic', label: 'Sinematik' },
  { id: 'tour', label: 'Rehberli Tur' },
];

export function ControlDock({
  onCaptureScreenshot,
}: {
  onCaptureScreenshot: () => void;
}) {
  const frame = useStudioStore((s) => s.frame);
  const catalog = useStudioStore((s) => s.catalog);
  const scenario = useStudioStore((s) => s.scenario);
  const warehouseProfile = useStudioStore((s) => s.warehouseProfile);
  const policy = useStudioStore((s) => s.policy);
  const interruptionMode = useStudioStore((s) => s.interruptionMode);
  const cameraMode = useStudioStore((s) => s.cameraMode);
  const bookmarks = useStudioStore((s) => s.bookmarks);
  const presentationMode = useStudioStore((s) => s.presentationMode);
  const inspectorOpen = useStudioStore((s) => s.inspectorOpen);
  const customCapacities = useStudioStore((s) => s.customCapacities);

  const play = useStudioStore((s) => s.play);
  const pause = useStudioStore((s) => s.pause);
  const step = useStudioStore((s) => s.step);
  const reset = useStudioStore((s) => s.reset);
  const setPolicyLive = useStudioStore((s) => s.setPolicyLive);
  const startNewSession = useStudioStore((s) => s.startNewSession);
  const injectDisruption = useStudioStore((s) => s.injectDisruption);
  const addManualOrder = useStudioStore((s) => s.addManualOrder);
  const setCameraMode = useStudioStore((s) => s.setCameraMode);
  const flyTo = useStudioStore((s) => s.flyTo);
  const addBookmark = useStudioStore((s) => s.addBookmark);
  const setPresentationMode = useStudioStore((s) => s.setPresentationMode);
  const setInspectorOpen = useStudioStore((s) => s.setInspectorOpen);

  const [popover, setPopover] = useState<'none' | 'disrupt' | 'config' | 'bookmarks'>('none');
  const [bmName, setBmName] = useState('');
  const [faultRobot, setFaultRobot] = useState('Z1-R1');
  const [faultPack, setFaultPack] = useState('P1');
  const [faultDur, setFaultDur] = useState(30);
  const [capDraft, setCapDraft] = useState(customCapacities);

  const togglePopover = (p: 'disrupt' | 'config' | 'bookmarks') =>
    setPopover((cur) => (cur === p ? 'none' : p));

  if (presentationMode) {
    return (
      <div className="wt-present-bar">
        <span>Sunum Modu · {frame?.state.policy_code} · t={frame?.state.time_s.toFixed(0)}s</span>
        <button className="wt-btn wt-btn-sm" onClick={() => (frame?.paused ? play() : pause())}>
          {frame?.paused ? <Play size={13} /> : <Pause size={13} />}
        </button>
        <button className="wt-btn wt-btn-sm" onClick={onCaptureScreenshot} title="Yüksek Çözünürlüklü PNG Kaydet">
          <Camera size={13} />
        </button>
        <button className="wt-btn wt-btn-primary wt-btn-sm" onClick={() => setPresentationMode(false)}>
          Sunumdan Çık
        </button>
      </div>
    );
  }

  return (
    <div className="wt-dock-container">
      {/* Popover: Disruption & Order Injector */}
      {popover === 'disrupt' && (
        <div className="wt-popover">
          <div className="wt-popover-title">Canlı Kesinti &amp; Sipariş Enjeksiyonu (Fiziksel Durum Korunur)</div>
          <div className="wt-popover-grid">
            <div className="wt-pop-row">
              <label>Süre (sn)</label>
              <input
                type="number"
                min={5}
                max={300}
                value={faultDur}
                onChange={(e) => setFaultDur(Number(e.target.value) || 20)}
              />
            </div>
            <div className="wt-pop-row">
              <select value={faultRobot} onChange={(e) => setFaultRobot(e.target.value)}>
                {(frame?.state.robots ?? []).map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.id} ({r.state})
                  </option>
                ))}
              </select>
              <button
                className="wt-btn wt-btn-danger wt-btn-sm"
                onClick={() => {
                  injectDisruption('ROBOT_FAILURE', faultRobot, faultDur);
                  setPopover('none');
                }}
              >
                Robot Arızası
              </button>
            </div>
            <div className="wt-pop-row">
              <button
                className="wt-btn wt-btn-warn wt-btn-sm"
                style={{ width: '100%' }}
                onClick={() => {
                  injectDisruption('BELT_STOP', null, faultDur);
                  setPopover('none');
                }}
              >
                Ortak Konveyörü Durdur ({faultDur}s)
              </button>
            </div>
            <div className="wt-pop-row">
              <select value={faultPack} onChange={(e) => setFaultPack(e.target.value)}>
                {(frame?.state.packing ?? []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.id} ({p.order_id ?? 'Hazır'})
                  </option>
                ))}
              </select>
              <button
                className="wt-btn wt-btn-danger wt-btn-sm"
                onClick={() => {
                  injectDisruption('PACKING_FAILURE', faultPack, faultDur);
                  setPopover('none');
                }}
              >
                Paketleme Arızası
              </button>
            </div>
            <div className="wt-pop-row">
              <button
                className="wt-btn wt-btn-primary wt-btn-sm"
                style={{ width: '100%' }}
                onClick={() => {
                  addManualOrder(['Z1', 'Z2', 'Z3', 'Z4'], 360);
                  setPopover('none');
                }}
              >
                <Plus size={13} /> 4-Bölgeli Acil Sipariş Ekle (Z1+Z2+Z3+Z4)
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Popover: Scenario & Physical Capacity Config */}
      {popover === 'config' && (
        <div className="wt-popover wt-popover-wide">
          <div className="wt-popover-title">Depo Topolojisi, Senaryo ve Kapasite Yapılandırması</div>
          <div className="wt-popover-grid">
            <div className="wt-pop-row">
              <label>Depo Profili</label>
              <select
                value={warehouseProfile}
                onChange={(e) => startNewSession({ warehouseProfile: e.target.value as WarehouseProfile })}
              >
                <option value="large_warehouse_v1">Large Warehouse v1 (180×120m · 247 Raf · 523.7m Bant)</option>
                <option value="benchmark_4zone">Benchmark 4-Zone (Dondurulmuş v1.0.0 · 48m Bant)</option>
              </select>
            </div>
            <div className="wt-pop-row">
              <label>Senaryo</label>
              <select value={scenario} onChange={(e) => startNewSession({ scenario: e.target.value })}>
                {(catalog?.scenarios ?? ['large_balanced']).map((sc) => (
                  <option key={sc} value={sc}>
                    {sc}
                  </option>
                ))}
              </select>
            </div>
            <div className="wt-pop-2col">
              <div>
                <label>Bölge Başı Robot (1-16)</label>
                <input
                  type="number"
                  min={1}
                  max={16}
                  value={capDraft.robots_per_zone}
                  onChange={(e) => setCapDraft({ ...capDraft, robots_per_zone: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Bölge Tampon Slotu (2-16)</label>
                <input
                  type="number"
                  min={2}
                  max={16}
                  value={capDraft.buffer_slots_per_zone}
                  onChange={(e) => setCapDraft({ ...capDraft, buffer_slots_per_zone: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Konsolidasyon Slotu (8-120)</label>
                <input
                  type="number"
                  min={8}
                  max={120}
                  value={capDraft.consolidation_slots}
                  onChange={(e) => setCapDraft({ ...capDraft, consolidation_slots: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Paketleme İstasyonu (1-5)</label>
                <input
                  type="number"
                  min={1}
                  max={5}
                  value={capDraft.packing_stations}
                  onChange={(e) => setCapDraft({ ...capDraft, packing_stations: Number(e.target.value) })}
                />
              </div>
            </div>
            <button
              className="wt-btn wt-btn-primary wt-btn-sm"
              onClick={() => {
                startNewSession(capDraft);
                setPopover('none');
              }}
            >
              Yeni Kapasitelerle Oturumu Başlat
            </button>
          </div>
        </div>
      )}

      {/* Popover: Camera Bookmarks */}
      {popover === 'bookmarks' && (
        <div className="wt-popover">
          <div className="wt-popover-title">Kamera Yer İmleri</div>
          <div className="wt-bm-list">
            {bookmarks.map((bm) => (
              <button
                key={bm.id}
                className="wt-bm-item"
                onClick={() => {
                  flyTo(bm.position, bm.target);
                  setPopover('none');
                }}
              >
                <Bookmark size={12} /> {bm.name}
              </button>
            ))}
          </div>
          <div className="wt-pop-row" style={{ marginTop: 8 }}>
            <input
              placeholder="Yeni yer imi adı..."
              value={bmName}
              onChange={(e) => setBmName(e.target.value)}
            />
            <button
              className="wt-btn wt-btn-primary wt-btn-sm"
              onClick={() => {
                addBookmark(bmName);
                setBmName('');
              }}
            >
              Kaydet
            </button>
          </div>
        </div>
      )}

      {/* Main Bottom Floating Studio Dock */}
      <div className="wt-dock">
        {/* Transport */}
        <div className="wt-dock-group">
          <button
            className={`wt-btn ${frame?.paused ? 'wt-btn-primary' : 'wt-btn-warn'}`}
            onClick={() => (frame?.paused ? play() : pause())}
            title={frame?.paused ? 'Başlat' : 'Duraklat'}
          >
            {frame?.paused ? <Play size={14} /> : <Pause size={14} />}
            <span>{frame?.paused ? 'Başlat' : 'Duraklat'}</span>
          </button>
          <button className="wt-btn wt-btn-icon" onClick={() => step(1)} title="+1 Adım">
            <SkipForward size={14} />
          </button>
          <button className="wt-btn wt-btn-sm" onClick={() => step(10)} title="+10 Adım">
            +10s
          </button>
          <button className="wt-btn wt-btn-icon" onClick={() => reset()} title="Sıfırla">
            <RotateCcw size={14} />
          </button>
          <div className="wt-speed-pill">
            <FastForward size={12} />
            <select
              value={frame?.speed ?? 1.5}
              onChange={(e) => play(Number(e.target.value))}
              title="Simülasyon Hızı"
            >
              <option value={0.5}>0.5×</option>
              <option value={1}>1×</option>
              <option value={1.5}>1.5×</option>
              <option value={3}>3×</option>
              <option value={6}>6×</option>
              <option value={12}>12×</option>
            </select>
          </div>
        </div>

        <div className="wt-dock-sep" />

        {/* Live Policy & H3 Interruption Mode */}
        <div className="wt-dock-group">
          <select
            className="wt-select-policy"
            value={policy}
            onChange={(e) => setPolicyLive(e.target.value as Policy)}
            title="Koordinasyon Politikası (B1–P1)"
          >
            <option value="gwo_integrated">P1 · Integrated GWO</option>
            <option value="local_search">B4 · Integrated Local Search</option>
            <option value="gwo_conveyor">B3 · Conveyor-Only GWO</option>
            <option value="order_aware">B2 · Order-Oriented Rule</option>
            <option value="fifo">B1 · FIFO Baseline</option>
          </select>
          <select
            className="wt-select-sm"
            value={interruptionMode}
            onChange={(e) => setPolicyLive(policy, e.target.value as InterruptionMode)}
            title="H3 Kesinti Tepki Modu"
          >
            <option value="replanning">H3: Replanning</option>
            <option value="simple_repair">H3: Simple Repair</option>
          </select>
        </div>

        <div className="wt-dock-sep" />

        {/* Camera Suite */}
        <div className="wt-dock-group">
          <select
            className="wt-select-sm"
            value={cameraMode}
            onChange={(e) => setCameraMode(e.target.value as CameraMode)}
            title="Kamera Modu"
          >
            {CAM_MODES.map((c) => (
              <option key={c.id} value={c.id}>
                Kamera: {c.label}
              </option>
            ))}
          </select>
          <button
            className={`wt-btn wt-btn-icon ${popover === 'bookmarks' ? 'active' : ''}`}
            onClick={() => togglePopover('bookmarks')}
            title="Kamera Yer İmleri"
          >
            <Bookmark size={14} />
          </button>
        </div>

        <div className="wt-dock-sep" />

        {/* Actions: Scenario Config, Disruptions, Screenshot, Presentation, Inspector */}
        <div className="wt-dock-group">
          <button
            className={`wt-btn wt-btn-sm ${popover === 'config' ? 'active' : ''}`}
            onClick={() => togglePopover('config')}
            title="Senaryo ve Kapasite Ayarları"
          >
            <Settings2 size={13} />
            <span>Depo</span>
          </button>
          <button
            className={`wt-btn wt-btn-sm wt-btn-danger-outline ${popover === 'disrupt' ? 'active' : ''}`}
            onClick={() => togglePopover('disrupt')}
            title="Kesinti / Sipariş Enjekte Et"
          >
            <AlertTriangle size={13} />
            <span>Kesinti</span>
          </button>
          <button className="wt-btn wt-btn-icon" onClick={onCaptureScreenshot} title="Yüksek Çözünürlüklü PNG Kaydet">
            <Camera size={14} />
          </button>
          <button
            className="wt-btn wt-btn-icon"
            onClick={() => setPresentationMode(true)}
            title="Sunum Modu (Tam Ekran Sahne)"
          >
            <Eye size={14} />
          </button>
          <button
            className="wt-btn wt-btn-icon"
            onClick={() => {
              if (window.waretwinDesktop?.toggleFullscreen) {
                window.waretwinDesktop.toggleFullscreen();
              } else if (!document.fullscreenElement) {
                document.documentElement.requestFullscreen?.();
              } else {
                document.exitFullscreen?.();
              }
            }}
            title="Tam Ekran (F11)"
          >
            <Maximize size={14} />
          </button>
          <button
            className={`wt-btn wt-btn-icon ${inspectorOpen ? 'active' : ''}`}
            onClick={() => setInspectorOpen(!inspectorOpen)}
            title="Sağ İnceleme Panelini Aç/Kapat"
          >
            <SlidersHorizontal size={14} />
          </button>
        </div>
      </div>
    </div>
  );
}
