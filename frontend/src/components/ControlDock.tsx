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
import type { CameraMode } from '../types/simulation';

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
  const availablePolicies = useStudioStore((s) => s.availablePolicies);
  const cameraMode = useStudioStore((s) => s.cameraMode);
  const bookmarks = useStudioStore((s) => s.bookmarks);
  const presentationMode = useStudioStore((s) => s.presentationMode);
  const inspectorOpen = useStudioStore((s) => s.inspectorOpen);

  const play = useStudioStore((s) => s.play);
  const pause = useStudioStore((s) => s.pause);
  const step = useStudioStore((s) => s.step);
  const reset = useStudioStore((s) => s.reset);
  const applyConfig = useStudioStore((s) => s.applyConfig);
  const setPolicy = useStudioStore((s) => s.setPolicy);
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
  const [faultDur, setFaultDur] = useState(25);

  const cfg = frame?.state.config;
  const [cfgDraft, setCfgDraft] = useState({
    robots_per_zone: cfg?.robots_per_zone ?? 4,
    buffer_slots_per_zone: cfg?.buffer_slots_per_zone ?? 6,
    consolidation_slots: cfg?.consolidation_slots ?? 24,
    packing_stations: cfg?.packing_stations ?? 5,
    robot_speed_mps: cfg?.robot_speed_mps ?? 2.6,
    belt_speed_mps: cfg?.belt_speed_mps ?? 2.4,
    arrival_interval_s: cfg?.arrival_interval_s ?? 14,
    disruption_scenario: (cfg?.disruption_scenario === 'standard' ? 'standard' : 'none') as 'none' | 'standard',
  });

  const togglePopover = (p: 'disrupt' | 'config' | 'bookmarks') =>
    setPopover((cur) => (cur === p ? 'none' : p));

  if (presentationMode) {
    return (
      <div className="wt-present-bar">
        <span>Sunum Modu · t={frame?.state.time_s.toFixed(1)}s</span>
        <button className="wt-btn wt-btn-sm" onClick={() => (frame?.paused ? play() : pause())}>
          {frame?.paused ? <Play size={13} /> : <Pause size={13} />}
        </button>
        <button className="wt-btn wt-btn-sm" onClick={onCaptureScreenshot} title="PNG Kaydet">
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
      {/* Popover: Live Event / Disruption Injector */}
      {popover === 'disrupt' && (
        <div className="wt-popover">
          <div className="wt-popover-title">Canlı Olay &amp; Kesinti Enjeksiyonu</div>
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
                Konveyörü Durdur ({faultDur}s)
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
                  addManualOrder(['Z1', 'Z2', 'Z3', 'Z4']);
                  setPopover('none');
                }}
              >
                <Plus size={13} /> 4-Bölgeli Sipariş Ekle
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Popover: Physical Warehouse Parameters */}
      {popover === 'config' && (
        <div className="wt-popover wt-popover-wide">
          <div className="wt-popover-title">Depo Kapasite ve Fizik Parametreleri</div>
          <div className="wt-popover-grid">
            <div className="wt-pop-2col">
              <div>
                <label>Bölge Başı Robot (1–16)</label>
                <input
                  type="number"
                  min={1}
                  max={16}
                  value={cfgDraft.robots_per_zone}
                  onChange={(e) => setCfgDraft({ ...cfgDraft, robots_per_zone: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Bölge Tampon Slotu (2–16)</label>
                <input
                  type="number"
                  min={2}
                  max={16}
                  value={cfgDraft.buffer_slots_per_zone}
                  onChange={(e) => setCfgDraft({ ...cfgDraft, buffer_slots_per_zone: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Konsolidasyon Slotu (8–120)</label>
                <input
                  type="number"
                  min={8}
                  max={120}
                  value={cfgDraft.consolidation_slots}
                  onChange={(e) => setCfgDraft({ ...cfgDraft, consolidation_slots: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Paketleme İstasyonu (1–5)</label>
                <input
                  type="number"
                  min={1}
                  max={5}
                  value={cfgDraft.packing_stations}
                  onChange={(e) => setCfgDraft({ ...cfgDraft, packing_stations: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Robot Hızı (m/s)</label>
                <input
                  type="number"
                  step={0.2}
                  min={0.8}
                  max={6.0}
                  value={cfgDraft.robot_speed_mps}
                  onChange={(e) => setCfgDraft({ ...cfgDraft, robot_speed_mps: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Konveyör Hızı (m/s)</label>
                <input
                  type="number"
                  step={0.2}
                  min={0.6}
                  max={5.0}
                  value={cfgDraft.belt_speed_mps}
                  onChange={(e) => setCfgDraft({ ...cfgDraft, belt_speed_mps: Number(e.target.value) })}
                />
              </div>
              <div>
                <label>Disruption Scenario</label>
                <select
                  value={cfgDraft.disruption_scenario}
                  onChange={(e) =>
                    setCfgDraft({
                      ...cfgDraft,
                      disruption_scenario: e.target.value as 'none' | 'standard',
                    })
                  }
                >
                  <option value="none">None</option>
                  <option value="standard">Standard (H3)</option>
                </select>
              </div>
            </div>
            <button
              className="wt-btn wt-btn-primary wt-btn-sm"
              onClick={() => {
                applyConfig(cfgDraft);
                setPopover('none');
              }}
            >
              Ayarları Uygula ve Depoyu Yenile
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
              placeholder="Yeni görünüm adı..."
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

      {/* Clean Single-Row Floating Simulator Control Dock */}
      <div className="wt-dock">
        <div className="wt-dock-group">
          <button
            className={`wt-btn ${frame?.paused ? 'wt-btn-primary' : 'wt-btn-warn'}`}
            onClick={() => (frame?.paused ? play() : pause())}
            title={frame?.paused ? 'Başlat' : 'Duraklat'}
          >
            {frame?.paused ? <Play size={14} /> : <Pause size={14} />}
            <span>{frame?.paused ? 'Başlat' : 'Duraklat'}</span>
          </button>
          <button className="wt-btn wt-btn-icon" onClick={() => step(5)} title="+1 sn Adım">
            <SkipForward size={14} />
          </button>
          <button className="wt-btn wt-btn-sm" onClick={() => step(25)} title="+5 sn İleri">
            +5s
          </button>
          <button className="wt-btn wt-btn-icon" onClick={() => reset()} title="Sıfırla">
            <RotateCcw size={14} />
          </button>
          <div className="wt-speed-pill">
            <FastForward size={12} />
            <select
              value={frame?.speed ?? 1.0}
              onChange={(e) => play(Number(e.target.value))}
              title="Simülasyon Hızı"
            >
              <option value={0.5}>0.5×</option>
              <option value={1}>1×</option>
              <option value={2}>2×</option>
              <option value={4}>4×</option>
              <option value={8}>8×</option>
            </select>
          </div>
        </div>

        <div className="wt-dock-sep" />

        <div className="wt-dock-group">
          <select
            className="wt-select-sm"
            value={frame?.state.policy ?? 'B1'}
            onChange={(e) => setPolicy(e.target.value)}
            title="Decision Policy"
          >
            {availablePolicies.map((pol) => (
              <option key={pol} value={pol}>
                Policy: {pol}
              </option>
            ))}
          </select>
        </div>

        <div className="wt-dock-sep" />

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

        <div className="wt-dock-group">
          <button
            className={`wt-btn wt-btn-sm ${popover === 'config' ? 'active' : ''}`}
            onClick={() => togglePopover('config')}
            title="Depo Kapasite ve Fizik Ayarları"
          >
            <Settings2 size={13} />
            <span>Depo Ayarları</span>
          </button>
          <button
            className={`wt-btn wt-btn-sm wt-btn-danger-outline ${popover === 'disrupt' ? 'active' : ''}`}
            onClick={() => togglePopover('disrupt')}
            title="Kesinti / Sipariş Enjekte Et"
          >
            <AlertTriangle size={13} />
            <span>Olay / Kesinti</span>
          </button>
          <button className="wt-btn wt-btn-icon" onClick={onCaptureScreenshot} title="PNG Ekran Görüntüsü Kaydet">
            <Camera size={14} />
          </button>
          <button className="wt-btn wt-btn-icon" onClick={() => setPresentationMode(true)} title="Sunum Modu">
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
            title="Sağ Paneli Aç/Kapat"
          >
            <SlidersHorizontal size={14} />
          </button>
        </div>
      </div>
    </div>
  );
}
