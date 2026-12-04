import { Cpu, Monitor, X } from 'lucide-react';
import { useStudioStore } from '../state/studioStore';
import type { RenderMode } from '../types/simulation';

const MODES: { id: RenderMode; title: string; subtitle: string; requiresRtx?: boolean }[] = [
  {
    id: 'desktop_ultra_pbr',
    title: 'RTX Studio Ultra PBR (Önerilen · Yerel GPU)',
    subtitle: 'PMREM HDR Metalik Yansımalar, 4096 Yumuşak Gölgeler, Selective HDR Bloom, ACES Tonlama, 4× MSAA.',
  },
  {
    id: 'desktop_balanced',
    title: 'Desktop Balanced PBR',
    subtitle: '2048 Gölgeler, 1.5× DPR, 247 Dolu Raf, Post-processing kapalı — yüksek FPS dengesi.',
  },
  {
    id: 'desktop_performance',
    title: 'Desktop Performance',
    subtitle: '1.0× DPR, gölgeler kapalı, minimum GPU yükü — uzun süreli yüksek hızlı izleme için.',
  },
  {
    id: 'desktop_webgpu',
    title: 'Desktop WebGPU Preview',
    subtitle: 'Modern GPU akış modu (otomatik güvenli WebGL 2 geri dönüşlü).',
  },
  {
    id: 'omniverse_rtx',
    title: 'NVIDIA Omniverse Kit RTX (WebRTC Akış)',
    subtitle: 'Harici Omniverse Kit 109.x RTX Real-Time 2.0 / Path Tracing akışı (port 49100 / 8211).',
    requiresRtx: true,
  },
];

export function RenderQualityModal() {
  const open = useStudioStore((s) => s.showDiagnosticsModal);
  const setOpen = useStudioStore((s) => s.setShowDiagnosticsModal);
  const renderMode = useStudioStore((s) => s.renderMode);
  const setRenderMode = useStudioStore((s) => s.setRenderMode);
  const stats = useStudioStore((s) => s.rendererStats);
  const hardware = useStudioStore((s) => s.hardware);
  const rtxAvailable = useStudioStore((s) => s.rtxBridgeAvailable);
  const rtxReason = useStudioStore((s) => s.rtxBridgeReason);

  if (!open) return null;

  const gpu = hardware?.gpu?.primary;

  return (
    <div className="wt-modal-backdrop" onClick={() => setOpen(false)}>
      <div className="wt-modal" onClick={(e) => e.stopPropagation()}>
        <div className="wt-modal-hdr">
          <div>
            <h3>Render Motoru &amp; Gerçek GPU Telemetrisi</h3>
            <small>Aktif motor değiştirmek operasyonel simülasyon durumunu veya bilimsel sonuçları değiştirmez.</small>
          </div>
          <button className="wt-btn wt-btn-icon" onClick={() => setOpen(false)}>
            <X size={16} />
          </button>
        </div>

        <div className="wt-mode-list">
          {MODES.map((m) => {
            const disabled = Boolean(m.requiresRtx && !rtxAvailable);
            const active = renderMode === m.id;
            return (
              <button
                key={m.id}
                className={`wt-mode-card ${active ? 'active' : ''} ${disabled ? 'disabled' : ''}`}
                disabled={disabled}
                onClick={() => setRenderMode(m.id)}
              >
                <div className="wt-mode-top">
                  <strong>{m.title}</strong>
                  {active && <span className="wt-tag-ok">AKTİF</span>}
                  {disabled && <span className="wt-tag-warn">KIT ÇEVRİMDIŞI</span>}
                </div>
                <p>{disabled ? rtxReason : m.subtitle}</p>
              </button>
            );
          })}
        </div>

        <div className="wt-diag-grid">
          <div className="wt-diag-box">
            <div className="wt-card-hdr"><Monitor size={13} className="wt-ico-nvidia" /> Aktif 3B Render Ölçümleri</div>
            <div className="wt-kv-list">
              <div><span>Aktif API</span><strong>{stats.activeApi}</strong></div>
              <div><span>Rendered FPS</span><strong>{stats.fps} FPS ({stats.frameTimeMs} ms)</strong></div>
              <div><span>Streamed / Generated FPS</span><strong>— / — (Yerel GPU)</strong></div>
              <div><span>Draw Calls / Üçgen</span><strong>{stats.drawCalls.toLocaleString()} / {stats.triangles.toLocaleString()}</strong></div>
              <div><span>DPR / JS Heap</span><strong>{stats.dpr}× / {stats.jsHeapMb ? `${stats.jsHeapMb} MB` : '—'}</strong></div>
            </div>
          </div>

          <div className="wt-diag-box">
            <div className="wt-card-hdr"><Cpu size={13} className="wt-ico-green" /> Fiziksel İş İstasyonu Donanımı</div>
            <div className="wt-kv-list">
              <div><span>GPU</span><strong>{gpu ? `${gpu.name} (sm_${gpu.compute_cap.replace('.', '')})` : 'Bulunamadı'}</strong></div>
              <div><span>Sürücü / VRAM</span><strong>{gpu ? `${gpu.driver_version} · ${gpu.vram_used_mb}/${gpu.vram_total_mb} MiB` : '—'}</strong></div>
              <div><span>GPU Yükü / Sıcaklık</span><strong>{gpu ? `${gpu.gpu_util_pct}% · ${gpu.temp_c}°C · ${gpu.power_draw_w}W` : '—'}</strong></div>
              <div><span>CPU / RAM</span><strong>{hardware ? `${hardware.host.cpu_logical} çekirdek · ${hardware.host.ram_used_gb}/${hardware.host.ram_total_gb} GB` : '—'}</strong></div>
              <div><span>OpenUSD / NVIDIA Warp</span><strong>
                {hardware?.accelerators.openusd_available ? `USD ${hardware.accelerators.openusd_version}` : 'USD Yok'} ·{' '}
                {hardware?.accelerators.warp_cuda_available ? `Warp ${hardware.accelerators.warp_version}` : 'Warp Yok'}
              </strong></div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
