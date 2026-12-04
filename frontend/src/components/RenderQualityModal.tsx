import { Cpu, Monitor, X } from 'lucide-react';
import { useStudioStore } from '../state/studioStore';
import type { RenderMode } from '../types/simulation';

const MODES: { id: RenderMode; title: string; subtitle: string }[] = [
  {
    id: 'desktop_ultra_pbr',
    title: 'Ultra PBR (Önerilen · Yerel GPU)',
    subtitle: 'PMREM HDR Yansımalar, 4096 Yumuşak Gölgeler, Selective HDR Bloom, ACES Tonlama, 4× MSAA.',
  },
  {
    id: 'desktop_balanced',
    title: 'Dengeli PBR',
    subtitle: '2048 Gölgeler, 1.5× DPR, 247 Dolu Raf — yüksek FPS dengesi.',
  },
  {
    id: 'desktop_performance',
    title: 'Performans Modu',
    subtitle: '1.0× DPR, gölgeler kapalı, minimum GPU yükü.',
  },
];

export function RenderQualityModal() {
  const open = useStudioStore((s) => s.showDiagnosticsModal);
  const setOpen = useStudioStore((s) => s.setShowDiagnosticsModal);
  const renderMode = useStudioStore((s) => s.renderMode);
  const setRenderMode = useStudioStore((s) => s.setRenderMode);
  const stats = useStudioStore((s) => s.rendererStats);
  const hardware = useStudioStore((s) => s.hardware);

  if (!open) return null;

  const gpu = hardware?.gpu?.primary;

  return (
    <div className="wt-modal-backdrop" onClick={() => setOpen(false)}>
      <div className="wt-modal" onClick={(e) => e.stopPropagation()}>
        <div className="wt-modal-hdr">
          <div>
            <h3>Grafik Kalitesi &amp; Donanım Telemetrisi</h3>
            <small>Grafik kalitesi değişikliği simülasyon fiziğini etkilemez.</small>
          </div>
          <button className="wt-btn wt-btn-icon" onClick={() => setOpen(false)}>
            <X size={16} />
          </button>
        </div>

        <div className="wt-mode-list">
          {MODES.map((m) => {
            const active = renderMode === m.id;
            return (
              <button
                key={m.id}
                className={`wt-mode-card ${active ? 'active' : ''}`}
                onClick={() => setRenderMode(m.id)}
              >
                <div className="wt-mode-top">
                  <strong>{m.title}</strong>
                  {active && <span className="wt-tag-ok">AKTİF</span>}
                </div>
                <p>{m.subtitle}</p>
              </button>
            );
          })}
        </div>

        <div className="wt-diag-grid">
          <div className="wt-diag-box">
            <div className="wt-card-hdr"><Monitor size={13} className="wt-ico-nvidia" /> Aktif 3B Render</div>
            <div className="wt-kv-list">
              <div><span>Aktif Mod</span><strong>{stats.activeApi}</strong></div>
              <div><span>FPS / Kare Süresi</span><strong>{stats.fps} FPS ({stats.frameTimeMs} ms)</strong></div>
              <div><span>Draw Calls / Üçgen</span><strong>{stats.drawCalls.toLocaleString()} / {stats.triangles.toLocaleString()}</strong></div>
              <div><span>DPR / JS Heap</span><strong>{stats.dpr}× / {stats.jsHeapMb ? `${stats.jsHeapMb} MB` : '—'}</strong></div>
            </div>
          </div>

          <div className="wt-diag-box">
            <div className="wt-card-hdr"><Cpu size={13} className="wt-ico-green" /> Bilgisayar Donanımı</div>
            <div className="wt-kv-list">
              <div><span>GPU</span><strong>{gpu ? gpu.name : 'Standart GPU'}</strong></div>
              <div><span>Sürücü / VRAM</span><strong>{gpu ? `${gpu.driver_version} · ${gpu.vram_used_mb}/${gpu.vram_total_mb} MiB` : '—'}</strong></div>
              <div><span>GPU Yükü / Sıcaklık</span><strong>{gpu ? `${gpu.gpu_util_pct}% · ${gpu.temp_c}°C · ${gpu.power_draw_w}W` : '—'}</strong></div>
              <div><span>CPU / RAM</span><strong>{hardware ? `${hardware.host.cpu_logical} çekirdek · ${hardware.host.ram_used_gb}/${hardware.host.ram_total_gb} GB` : '—'}</strong></div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
