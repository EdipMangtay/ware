import { useEffect, useRef, useState } from 'react';
import { useStudioStore } from './state/studioStore';
import { TitleBar } from './components/TitleBar';
import { ControlDock } from './components/ControlDock';
import { InspectorDrawer } from './components/InspectorDrawer';
import { OrderTrackingView } from './components/OrderTrackingView';
import { DecisionReviewView } from './components/DecisionReviewView';
import { RenderQualityModal } from './components/RenderQualityModal';
import { WarehouseCanvas } from './scene/WarehouseCanvas';
import { MiniMapHUD } from './scene/MiniMapHUD';

export default function App() {
  const loading = useStudioStore((s) => s.loading);
  const error = useStudioStore((s) => s.error);
  const frame = useStudioStore((s) => s.frame);
  const activeTab = useStudioStore((s) => s.activeTab);
  const bootstrap = useStudioStore((s) => s.bootstrap);
  const refreshHardware = useStudioStore((s) => s.refreshHardware);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  useEffect(() => {
    bootstrap();
    const hwInterval = window.setInterval(() => {
      refreshHardware();
    }, 1500);
    return () => window.clearInterval(hwInterval);
  }, [bootstrap, refreshHardware]);

  const showToast = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast(null), 3200);
  };

  const handleCaptureScreenshot = async () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dataUrl = canvas.toDataURL('image/png');
    const filename = `waretwin-rtx-t${Math.round(frame?.state.time_s ?? 0)}s.png`;
    if (window.waretwinDesktop?.savePngDataUrl) {
      const res = await window.waretwinDesktop.savePngDataUrl(dataUrl, filename);
      if (res.saved) showToast(`PNG kaydedildi: ${res.path}`);
      return;
    }
    const a = document.createElement('a');
    a.href = dataUrl;
    a.download = filename;
    a.click();
    showToast(`PNG indirildi: ${filename}`);
  };

  return (
    <div className="wt-app-shell">
      <TitleBar />

      <main className="wt-main-stage">
        {loading && !frame && (
          <div className="wt-splash">
            <div className="wt-splash-card">
              <div className="wt-badge-nvidia">WARETWIN · 3B DEPO SİMÜLASYONU</div>
              <h1>RTX 5070 Dijital İkiz Başlatılıyor</h1>
              <p>180×120 m 4-bölge depo, 247 raf, 523.7 m konveyör ve heterojen robot filosu yükleniyor...</p>
            </div>
          </div>
        )}

        {error && !frame && (
          <div className="wt-splash">
            <div className="wt-splash-card">
              <h2>Yerel Simülasyon Motoruna Bağlanılamadı</h2>
              <p className="wt-text-err">{error}</p>
              <button className="wt-btn wt-btn-primary" onClick={() => bootstrap()}>
                Tekrar Dene
              </button>
            </div>
          </div>
        )}

        <div className={`wt-tab-pane ${activeTab === '3d' ? 'visible' : 'hidden'}`}>
          <WarehouseCanvas canvasRef={canvasRef} />
          <MiniMapHUD />
          <InspectorDrawer />
          <ControlDock onCaptureScreenshot={handleCaptureScreenshot} />
        </div>

        {activeTab === 'orders' && (
          <div className="wt-tab-pane visible">
            <OrderTrackingView />
          </div>
        )}

        {activeTab === 'decisions' && (
          <div className="wt-tab-pane visible">
            <DecisionReviewView />
          </div>
        )}
      </main>

      <RenderQualityModal />
      {toast && <div className="wt-toast">{toast}</div>}
    </div>
  );
}
