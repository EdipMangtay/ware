import {
  Activity,
  Cpu,
  Maximize2,
  Minimize2,
  Monitor,
  Sliders,
  X,
} from 'lucide-react';
import { useStudioStore } from '../state/studioStore';

export function TitleBar() {
  const frame = useStudioStore((s) => s.frame);
  const connected = useStudioStore((s) => s.connected);
  const hardware = useStudioStore((s) => s.hardware);
  const rendererStats = useStudioStore((s) => s.rendererStats);
  const setShowDiagnosticsModal = useStudioStore((s) => s.setShowDiagnosticsModal);

  const gpu = hardware?.gpu?.primary;
  const host = hardware?.host;
  const isElectron = Boolean(window.waretwinDesktop?.isElectron);

  return (
    <header className="wt-titlebar">
      <div className="wt-titlebar-left">
        <div className="wt-brand">
          <span className="wt-brand-mark">WT</span>
          <span className="wt-brand-name">WARETWIN</span>
          <span className="wt-brand-badge">3B DEPO SİMÜLASYONU</span>
        </div>
        {frame && (
          <div className="wt-pill">
            <span>180×120m · 247 Raf · 4 Bölge</span>
          </div>
        )}
      </div>

      <div className="wt-titlebar-right">
        {frame && (
          <div className="wt-pill wt-pill-sim" title="Yetkili Python Simülasyon Saati">
            <span className={`wt-dot ${connected ? (frame.paused ? 'paused' : 'live') : 'err'}`} />
            <span>t = {frame.state.time_s.toFixed(0)}s</span>
            <span className="wt-pill-sep">·</span>
            <span className="wt-pill-accent">{frame.state.policy_code}</span>
          </div>
        )}

        <button
          className="wt-pill wt-pill-btn"
          onClick={() => setShowDiagnosticsModal(true)}
          title="Render Modları & GPU Telemetrisi"
        >
          <Activity size={13} className="wt-ico-green" />
          <span>{rendererStats.fps > 0 ? `${rendererStats.fps} FPS` : '-- FPS'}</span>
          <span className="wt-pill-muted">{rendererStats.frameTimeMs}ms</span>
          <Sliders size={12} />
        </button>

        {gpu && (
          <button
            className="wt-pill wt-pill-gpu wt-pill-btn"
            onClick={() => setShowDiagnosticsModal(true)}
            title={`${gpu.name} · Sürücü ${gpu.driver_version}`}
          >
            <Monitor size={13} className="wt-ico-nvidia" />
            <span>{gpu.name.replace('NVIDIA GeForce ', '')}</span>
            <span className="wt-pill-muted">
              {gpu.gpu_util_pct ?? 0}% · {gpu.temp_c !== null ? `${Math.round(gpu.temp_c)}°C` : '--'} ·{' '}
              {gpu.vram_used_mb ? `${(gpu.vram_used_mb / 1024).toFixed(1)}` : '-'}/
              {gpu.vram_total_mb ? `${(gpu.vram_total_mb / 1024).toFixed(0)}G` : ''}
            </span>
          </button>
        )}

        {host && (
          <div className="wt-pill" title={`${host.cpu_physical} Çekirdek CPU · ${host.ram_used_gb ?? '-'}/${host.ram_total_gb ?? '-'} GB RAM`}>
            <Cpu size={13} />
            <span>
              {host.cpu_logical}C · {host.cpu_util_pct !== null ? `${Math.round(host.cpu_util_pct)}%` : '--'}
            </span>
          </div>
        )}

        {isElectron && (
          <div className="wt-win-controls">
            <button onClick={() => window.waretwinDesktop?.minimize?.()} title="Küçült">
              <Minimize2 size={13} />
            </button>
            <button onClick={() => window.waretwinDesktop?.maximize?.()} title="Ekranı Kapla">
              <Maximize2 size={13} />
            </button>
            <button className="wt-win-close" onClick={() => window.waretwinDesktop?.close?.()} title="Kapat">
              <X size={14} />
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
