import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertOctagon,
  CheckCircle2,
  GitBranch,
  Pause,
  Play,
  ShieldCheck,
  SkipForward,
} from 'lucide-react';
import { desktopApi } from '../services/desktopApi';
import { useStudioStore } from '../state/studioStore';
import { ZONE_BINDINGS } from '../scene/warehouseCoords';
import type { DecisionReviewResponse, PlanHistoryEntry } from '../types/simulation';

const ZONE_COLOR_MAP: Record<string, string> = Object.fromEntries(
  ZONE_BINDINGS.map((z) => [z.researchZoneId, z.color]),
);

const GWO_POLICIES = new Set(['B3', 'P1', 'P1g', 'P1r']);

function fmtNum(val: number | null | undefined, digits = 1, suffix = ''): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return `${val.toFixed(digits)}${suffix}`;
}

function ObjectiveChart({ history }: { history: PlanHistoryEntry[] }) {
  const planPoints = history.filter((h) => h.kind === 'plan' && h.J_best !== null);
  if (planPoints.length === 0) {
    return (
      <div className="wt-chart-empty">
        Henüz kaydedilmiş planlama amacı J(X, t) verisi yok. GWO tabanlı bir politika (B3, P1, P1g, P1r) seçip
        simülasyonu ilerlettiğinizde gerçek plan kayıtları burada çizilir.
      </div>
    );
  }

  const w = 520;
  const h = 132;
  const padL = 44;
  const padR = 14;
  const padT = 14;
  const padB = 22;

  const allVals: number[] = [];
  for (const p of planPoints) {
    if (p.J_best !== null) allVals.push(p.J_best);
    if (p.J_B1 !== null) allVals.push(p.J_B1);
    if (p.J_B2 !== null) allVals.push(p.J_B2);
  }
  const minY = Math.min(...allVals);
  const maxY = Math.max(...allVals);
  const spanY = Math.max(1.0, maxY - minY);
  const yLo = Math.max(0, minY - spanY * 0.12);
  const yHi = maxY + spanY * 0.12;

  const xOf = (idx: number) =>
    planPoints.length === 1
      ? padL + (w - padL - padR) / 2
      : padL + (idx / (planPoints.length - 1)) * (w - padL - padR);
  const yOf = (val: number) => padT + (1 - (val - yLo) / Math.max(0.01, yHi - yLo)) * (h - padT - padB);

  const buildPath = (getter: (p: PlanHistoryEntry) => number | null) => {
    const pts: string[] = [];
    planPoints.forEach((p, idx) => {
      const v = getter(p);
      if (v !== null) {
        pts.push(`${pts.length === 0 ? 'M' : 'L'} ${xOf(idx).toFixed(1)} ${yOf(v).toFixed(1)}`);
      }
    });
    return pts.join(' ');
  };

  const pathBest = buildPath((p) => p.J_best);
  const pathB1 = buildPath((p) => p.J_B1);
  const pathB2 = buildPath((p) => p.J_B2);

  return (
    <div className="wt-chart-wrap">
      <svg viewBox={`0 0 ${w} ${h}`} className="wt-svg-chart" preserveAspectRatio="none">
        {/* Horizontal grid lines */}
        {[0, 0.5, 1].map((frac) => {
          const y = padT + frac * (h - padT - padB);
          const v = yHi - frac * (yHi - yLo);
          return (
            <g key={frac}>
              <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="rgba(255,255,255,0.08)" strokeDasharray="3 3" />
              <text x={padL - 5} y={y + 3} textAnchor="end" fill="#94a3b8" fontSize="9.5" fontFamily="monospace">
                {v.toFixed(0)}s
              </text>
            </g>
          );
        })}

        {pathB1 && <path d={pathB1} fill="none" stroke="#94a3b8" strokeWidth="1.3" strokeDasharray="4 3" />}
        {pathB2 && <path d={pathB2} fill="none" stroke="#38bdf8" strokeWidth="1.3" strokeDasharray="3 2" />}
        {pathBest && <path d={pathBest} fill="none" stroke="#10b981" strokeWidth="2.1" />}

        {planPoints.map((p, idx) => {
          if (p.J_best === null) return null;
          const cx = xOf(idx);
          const cy = yOf(p.J_best);
          return (
            <circle
              key={`${p.time_s}-${idx}`}
              cx={cx}
              cy={cy}
              r={p.accepted ? 3.2 : 2.3}
              fill={p.accepted ? '#10b981' : '#f59e0b'}
            >
              <title>
                {`t=${p.time_s}s (${p.trigger ?? 'plan'}) | J_best=${p.J_best}s | J_B1=${p.J_B1 ?? '—'}s | ${
                  p.accepted ? 'Kabul' : 'Korundu'
                }`}
              </title>
            </circle>
          );
        })}

        {/* First & last time labels */}
        <text x={padL} y={h - 5} fill="#94a3b8" fontSize="9.5" fontFamily="monospace">
          t={planPoints[0].time_s}s
        </text>
        <text x={w - padR} y={h - 5} textAnchor="end" fill="#94a3b8" fontSize="9.5" fontFamily="monospace">
          t={planPoints[planPoints.length - 1].time_s}s
        </text>
      </svg>
      <div className="wt-chart-legend">
        <span>
          <i style={{ background: '#10b981' }} /> J_best (Aktif Plan)
        </span>
        <span>
          <i style={{ background: '#94a3b8' }} /> J_B1 (FIFO Referans)
        </span>
        <span>
          <i style={{ background: '#38bdf8' }} /> J_B2 (Sipariş Odaklı)
        </span>
        <span>
          <i style={{ background: '#f59e0b' }} /> Mevcut Plan Korundu
        </span>
      </div>
    </div>
  );
}

export function DecisionReviewView() {
  const frame = useStudioStore((s) => s.frame);
  const availablePolicies = useStudioStore((s) => s.availablePolicies);
  const setPolicy = useStudioStore((s) => s.setPolicy);
  const play = useStudioStore((s) => s.play);
  const pause = useStudioStore((s) => s.pause);
  const step = useStudioStore((s) => s.step);
  const openOrderTracking = useStudioStore((s) => s.openOrderTracking);

  const [data, setData] = useState<DecisionReviewResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [logMode, setLogMode] = useState<'decisions' | 'events'>('decisions');
  const [decisionKindFilter, setDecisionKindFilter] = useState<'all' | 'plan' | 'repair' | 'assign' | 'release'>('all');
  const [logSearch, setLogSearch] = useState('');

  const lastFetchRef = useRef<number>(0);
  const inFlightRef = useRef<boolean>(false);

  const fetchDecisions = useCallback(async (force = false) => {
    const now = Date.now();
    if (!force && (inFlightRef.current || now - lastFetchRef.current < 450)) {
      return;
    }
    inFlightRef.current = true;
    lastFetchRef.current = now;
    try {
      const res = await desktopApi.getDecisions(150);
      setData(res);
      setErr(null);
    } catch (e) {
      setErr(String(e));
    } finally {
      inFlightRef.current = false;
    }
  }, []);

  useEffect(() => {
    void fetchDecisions(true);
  }, [fetchDecisions]);

  useEffect(() => {
    if (frame?.revision !== undefined) {
      void fetchDecisions(false);
    }
  }, [frame?.revision, fetchDecisions]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      void fetchDecisions(false);
    }, 900);
    return () => window.clearInterval(timer);
  }, [fetchDecisions]);

  const activePolicy = data?.policy ?? frame?.state.policy ?? 'B1';
  const isGwo = GWO_POLICIES.has(activePolicy);
  const planner = data?.planner ?? null;
  const constraints = data?.active_constraints ?? null;

  const filteredDecisions = useMemo(() => {
    const list = [...(data?.recent_decisions ?? [])].reverse();
    const q = logSearch.trim().toLowerCase();
    return list.filter((d) => {
      if (decisionKindFilter !== 'all' && d.kind !== decisionKindFilter) return false;
      if (q) {
        const hay = `${d.policy} ${d.kind} ${JSON.stringify(d.details)}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [data?.recent_decisions, decisionKindFilter, logSearch]);

  const filteredEvents = useMemo(() => {
    const list = [...(data?.recent_events ?? [])].reverse();
    const q = logSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter((ev) => {
      const hay = `${ev.type} ${ev.order_id ?? ''} ${ev.item_id ?? ''} ${ev.resource_id ?? ''} ${ev.to_state ?? ''}`.toLowerCase();
      return hay.includes(q);
    });
  }, [data?.recent_events, logSearch]);

  const consPct = constraints
    ? Math.min(100, (constraints.consolidation_reserved / Math.max(1, constraints.consolidation_capacity)) * 100)
    : 0;

  return (
    <div className="wt-view-pad">
      <div className="wt-stack">
        {/* Top Toolbar */}
        <div className="wt-panel wt-panel-compact">
          <div className="wt-panel-hdr wt-hdr-center">
            <div>
              <h2>
                <GitBranch size={15} className="wt-ico-green" />
                Karar İnceleme Ekranı
              </h2>
              <small>
                Gerçek karar kayıtlarından amaç değeri J(X, t), aktif fiziksel kısıtlar, plan değişiklikleri ve rezervasyon izleri
              </small>
            </div>
            <div className="wt-btn-row">
              <select
                className="wt-select-sm"
                value={activePolicy}
                onChange={async (e) => {
                  await setPolicy(e.target.value);
                  void fetchDecisions(true);
                }}
                title="Aktif Karar Politikası"
              >
                {availablePolicies.map((pol) => (
                  <option key={pol} value={pol}>
                    Policy: {pol}
                  </option>
                ))}
              </select>
              <button
                className={`wt-btn wt-btn-sm ${frame?.paused ? 'wt-btn-primary' : 'wt-btn-warn'}`}
                onClick={() => (frame?.paused ? play() : pause())}
              >
                {frame?.paused ? <Play size={13} /> : <Pause size={13} />}
                <span>{frame?.paused ? 'Başlat' : 'Duraklat'}</span>
              </button>
              <button className="wt-btn wt-btn-sm" onClick={() => step(5)}>
                <SkipForward size={13} /> +1s
              </button>
              <button className="wt-btn wt-btn-sm" onClick={() => step(25)}>
                +5s
              </button>
            </div>
          </div>

          <div className="wt-kpi-strip-6">
            <div className="wt-kpi">
              <label>Aktif Politika / Robot Kuralı</label>
              <strong style={{ color: '#34d399' }}>
                {activePolicy} · {data?.robot_rule ?? 'earliest_finish'}
              </strong>
            </div>
            <div className="wt-kpi">
              <label>Plan Sürümü</label>
              <strong>v{data?.plan_version ?? 0}</strong>
            </div>
            <div className="wt-kpi">
              <label>Plan / Onarım Kaydı</label>
              <strong>
                {data?.totals.plan_decisions ?? 0} / {data?.totals.repair_decisions ?? 0}
              </strong>
            </div>
            <div className="wt-kpi">
              <label>Toplam Görev Sırası Δ</label>
              <strong>{data?.totals.changed_task_positions ?? 0}</strong>
            </div>
            <div className="wt-kpi">
              <label>Toplam Konveyör Çıkış Δ</label>
              <strong>{data?.totals.changed_release_positions ?? 0}</strong>
            </div>
            <div className="wt-kpi">
              <label>Kaydedilen Karar / Olay</label>
              <strong>
                {data?.totals.total_decisions_logged ?? 0} / {data?.totals.total_events_logged ?? 0}
              </strong>
            </div>
          </div>

          {err && <div className="wt-error-banner">Karar kayıtları okunamadı: {err}</div>}
        </div>

        {/* Main 2-Column Decision & Constraint Layout */}
        <div className="wt-split-2">
          {/* Left Column: Objective J(X,t), Chart, Plan History */}
          <div className="wt-stack">
            <section className="wt-panel">
              <div className="wt-panel-hdr">
                <div>
                  <h3>
                    <Activity size={14} className="wt-ico-green" />
                    Amaç Fonksiyonu J(X, t) ve Son Planlama Kaydı
                  </h3>
                  <small>Ölçülmemiş etkiler için yapay gerekçe üretilmez; tüm değerler gerçek plan kaydıdır</small>
                </div>
                {planner && (
                  <span className={planner.accepted ? 'wt-tag-ok' : 'wt-tag-warn'}>
                    {planner.accepted ? 'Plan Kabul Edildi' : 'Mevcut Plan Korundu'}
                  </span>
                )}
              </div>

              <div className="wt-formula-box">
                J(X, t) = (1 / |O_t|) · Σ (Ĉ_o(X) − r_o) &nbsp;—&nbsp; Tahmini Ortalama Sipariş Tamamlanma Süresi
              </div>

              {!isGwo ? (
                <p className="wt-expl">
                  Aktif politika <b>{activePolicy}</b> kural tabanlıdır; kayan ufukta J(X, t) optimizasyonu çalıştırmaz,
                  her adımda doğrudan görev atama (<code>assign</code>) ve konveyör çıkışı (<code>release</code>) kararı
                  üretir. Amaç değeri geçmişini ve zamanlı plan değişikliklerini görmek için yukarıdan <b>B3</b>,{' '}
                  <b>P1</b>, <b>P1g</b> veya <b>P1r</b> seçebilirsiniz.
                </p>
              ) : planner ? (
                <>
                  <div className="wt-kpi-grid wt-kpi-grid-4">
                    <div className="wt-kpi">
                      <label>J_best (Aktif)</label>
                      <strong style={{ color: '#34d399' }}>{fmtNum(planner.J_best, 2, ' s')}</strong>
                    </div>
                    <div className="wt-kpi">
                      <label>J_incumbent</label>
                      <strong>{fmtNum(planner.J_incumbent, 2, ' s')}</strong>
                    </div>
                    <div className="wt-kpi">
                      <label>J_B1 / J_B2</label>
                      <strong>
                        {fmtNum(planner.J_B1, 1)} / {fmtNum(planner.J_B2, 1)} s
                      </strong>
                    </div>
                    <div className="wt-kpi">
                      <label>Hesaplama Süresi</label>
                      <strong>{fmtNum(planner.wall_ms, 0, ' ms')}</strong>
                    </div>
                  </div>
                  <div className="wt-decision-meta">
                    <span>Tetikleyici: {planner.trigger ?? '—'}</span>
                    <span>·</span>
                    <span>Değerlendirme: {planner.evaluations}</span>
                    <span>·</span>
                    <span>İterasyon: {planner.iterations}</span>
                    <span>·</span>
                    <span>Karar Anı: t={planner.time_s ?? '—'}s</span>
                  </div>
                  <div className="wt-plan-diff-pill">
                    Son Plan Değişimi: <b>{planner.changed_task_positions}</b> hazırlama görev sırası değişimi ·{' '}
                    <b>{planner.changed_release_positions}</b> konveyör çıkış sırası değişimi
                  </div>
                </>
              ) : (
                <p className="wt-expl">İlk GWO planlama döngüsünün tamamlanması bekleniyor…</p>
              )}

              <ObjectiveChart history={data?.plan_history ?? []} />
            </section>

            {/* Plan & Repair Change History Table */}
            <section className="wt-panel">
              <div className="wt-panel-hdr">
                <div>
                  <h3>Plan ve Onarım Değişiklik Geçmişi ({data?.plan_history.length ?? 0})</h3>
                  <small>decision_log içindeki tüm plan ve repair kayıtları (en yeni üstte)</small>
                </div>
              </div>
              <div className="wt-table-scroll">
                <table className="wt-table">
                  <thead>
                    <tr>
                      <th>Zaman</th>
                      <th>Sürüm</th>
                      <th>Tür / Tetik</th>
                      <th>J_best</th>
                      <th>Δ vs B1</th>
                      <th>Durum</th>
                      <th>Görev Δ</th>
                      <th>Çıkış Δ</th>
                      <th>Süre</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.plan_history ?? []).length === 0 ? (
                      <tr>
                        <td colSpan={9} className="wt-empty-cell">
                          Henüz plan veya onarım kaydı oluşmadı.
                        </td>
                      </tr>
                    ) : (
                      [...(data?.plan_history ?? [])].reverse().map((p, idx) => {
                        const diffB1 =
                          p.J_best !== null && p.J_B1 !== null ? p.J_best - p.J_B1 : null;
                        return (
                          <tr key={`${p.time_s}-${p.kind}-${idx}`}>
                            <td>t={p.time_s.toFixed(1)}s</td>
                            <td>{p.plan_version !== null ? `v${p.plan_version}` : '—'}</td>
                            <td>
                              {p.kind} · {p.trigger ?? '—'}
                            </td>
                            <td>{fmtNum(p.J_best, 1, 's')}</td>
                            <td className={diffB1 !== null && diffB1 < -0.05 ? 'wt-text-ok' : ''}>
                              {diffB1 !== null ? `${diffB1 > 0 ? '+' : ''}${diffB1.toFixed(1)}s` : '—'}
                            </td>
                            <td>
                              {p.kind === 'repair' ? (
                                <span className="wt-tag-info">Onarım</span>
                              ) : p.accepted ? (
                                <span className="wt-tag-ok">Kabul</span>
                              ) : (
                                <span className="wt-tag-warn">Korundu</span>
                              )}
                            </td>
                            <td>{p.changed_task_positions}</td>
                            <td>{p.changed_release_positions}</td>
                            <td>{p.wall_ms !== null ? `${p.wall_ms.toFixed(0)}ms` : '—'}</td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          </div>

          {/* Right Column: Active Physical Constraints, Planned Reservations, Raw Logs */}
          <div className="wt-stack">
            <section className="wt-panel">
              <div className="wt-panel-hdr">
                <div>
                  <h3>
                    <ShieldCheck size={14} className="wt-ico-green" />
                    Aktif Fiziksel Kısıtlar (Canlı Durum)
                  </h3>
                  <small>Sert kısıtlar ceza terimine çevrilmez; her kararda denetlenir</small>
                </div>
                {constraints && constraints.active_disruptions.length > 0 ? (
                  <span className="wt-tag-err">
                    <AlertOctagon size={11} /> {constraints.active_disruptions.length} Aktif Kesinti
                  </span>
                ) : (
                  <span className="wt-tag-ok">
                    <CheckCircle2 size={11} /> Kısıtlar Sağlanıyor
                  </span>
                )}
              </div>

              {constraints && (
                <>
                  <div className="wt-inv-list">
                    <div className="wt-inv-row">
                      <span>Güvenli Konveyör Mesafesi (Headway)</span>
                      <span className="wt-tag-ok">
                        Eşik ≥ {constraints.headway_m.toFixed(1)} m · Gözlenen Min:{' '}
                        {constraints.min_observed_headway_m !== null
                          ? `${constraints.min_observed_headway_m.toFixed(2)} m`
                          : '—'}{' '}
                        ({constraints.on_belt_count} taşıyıcı)
                      </span>
                    </div>
                    <div className="wt-inv-row">
                      <span>Ortak Konveyör Durumu</span>
                      <span className={constraints.belt_stopped ? 'wt-tag-err' : 'wt-tag-ok'}>
                        {constraints.belt_stopped
                          ? `DURDURULDU (açılış: t=${constraints.belt_restore_at_s ?? '—'}s)`
                          : `${constraints.belt_speed_mps} m/s · ${constraints.belt_length_m} m`}
                      </span>
                    </div>
                    <div className="wt-inv-row">
                      <span>Bütün-Sipariş Konsolidasyon Kabulü</span>
                      <span className={consPct >= 85 ? 'wt-tag-warn' : 'wt-tag-ok'}>
                        {constraints.consolidation_reserved} / {constraints.consolidation_capacity} slot ·{' '}
                        {constraints.admitted_open_orders} açık sipariş kabul edildi
                      </span>
                    </div>
                    <div className="wt-zbar-track">
                      <div
                        className="wt-zbar-fill"
                        style={{
                          width: `${consPct}%`,
                          background: consPct >= 85 ? '#f59e0b' : '#10b981',
                        }}
                      />
                    </div>
                    <div className="wt-inv-row">
                      <span>Paketleme İstasyonları</span>
                      <span className={constraints.packing_failed > 0 ? 'wt-tag-warn' : 'wt-tag-ok'}>
                        {constraints.packing_busy}/{constraints.packing_total} meşgul · {constraints.packing_failed}{' '}
                        arızalı · {constraints.complete_waiting_pack} tam sipariş bekliyor
                      </span>
                    </div>
                    <div className="wt-inv-row">
                      <span>Kıtlık Koruması (Starvation Guard)</span>
                      <span className={constraints.starvation_guard_s !== null ? 'wt-tag-info' : 'wt-tag-muted'}>
                        {constraints.starvation_guard_s !== null
                          ? `Aktif (≥${constraints.starvation_guard_s}s) · ${constraints.starvation_promoted_orders} sipariş öne alındı`
                          : 'Kapalı (politika varsayılanı)'}
                      </span>
                    </div>
                  </div>

                  {/* Zone Buffer Constraints */}
                  <div className="wt-zone-bars">
                    {constraints.zones.map((z) => {
                      const pct = Math.min(100, (z.local_claims / Math.max(1, z.buffer_slots)) * 100);
                      const col = ZONE_COLOR_MAP[z.id] ?? '#38bdf8';
                      return (
                        <div key={z.id}>
                          <div className="wt-zbar-top">
                            <strong style={{ color: col }}>
                              {z.id} {z.saturated ? '· DOLU' : ''}
                            </strong>
                            <span>
                              Tampon {z.local_claims}/{z.buffer_slots} · Kuyruk {z.queued_tasks} · Hazır {z.ready_carriers}{' '}
                              · Robot {z.active_robots}/{z.total_robots}
                              {z.failed_robots > 0 ? ` (${z.failed_robots} arızalı)` : ''}
                            </span>
                          </div>
                          <div className="wt-zbar-track">
                            <div
                              className="wt-zbar-fill"
                              style={{ width: `${pct}%`, background: z.saturated ? '#ef4444' : col }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {constraints.active_disruptions.length > 0 && (
                    <div className="wt-disruption-box">
                      {constraints.active_disruptions.map((d, i) => (
                        <div key={`${d.kind}-${d.target}-${i}`} className="wt-inv-row">
                          <span className="wt-text-err">
                            {d.kind} · {d.target}
                          </span>
                          <span className="wt-tag-err">Kalan {d.remaining_s}s</span>
                        </div>
                      ))}
                    </div>
                  )}
                </>
              )}
            </section>

            {/* Active Planned Belt Reservations */}
            <section className="wt-panel">
              <div className="wt-panel-hdr">
                <div>
                  <h3>Aktif Plan Konveyör Rezervasyonları ({data?.planned_reservations.length ?? 0})</h3>
                  <small>Sipariş izleme ekranına gitmek için satıra tıklayın</small>
                </div>
              </div>
              <div className="wt-table-scroll wt-table-short">
                <table className="wt-table">
                  <thead>
                    <tr>
                      <th>Sipariş</th>
                      <th>Ürün</th>
                      <th>Bölge</th>
                      <th>Giriş (m)</th>
                      <th>Giriş t</th>
                      <th>Çıkış t</th>
                      <th>Durum</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.planned_reservations ?? []).length === 0 ? (
                      <tr>
                        <td colSpan={7} className="wt-empty-cell">
                          Aktif planlı rezervasyon yok (GWO planlayıcı politikası seçili olduğunda dolar).
                        </td>
                      </tr>
                    ) : (
                      (data?.planned_reservations ?? []).slice(0, 60).map((r) => (
                        <tr key={`${r.item_id}-${r.entry_time_s}`} onClick={() => openOrderTracking(r.order_id)}>
                          <td>{r.order_id}</td>
                          <td>{r.item_id}</td>
                          <td>{r.zone_id}</td>
                          <td>{r.entry_position_m.toFixed(1)}</td>
                          <td>t={r.entry_time_s.toFixed(1)}s</td>
                          <td>t={r.exit_time_s.toFixed(1)}s</td>
                          <td>
                            <span className={r.realized ? 'wt-tag-ok' : 'wt-tag-info'}>
                              {r.realized ? 'Gerçekleşti' : 'Planlı'}
                            </span>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </section>

            {/* Raw Decision & Event Records Stream */}
            <section className="wt-panel">
              <div className="wt-panel-hdr wt-hdr-center">
                <div>
                  <h3>Gerçek Kayıt Akışı (Ek B)</h3>
                  <small>Zaman damgalı decision_log ve event_log kayıtları</small>
                </div>
                <div className="wt-seg-group">
                  <button
                    className={`wt-btn wt-btn-sm ${logMode === 'decisions' ? 'active' : ''}`}
                    onClick={() => setLogMode('decisions')}
                  >
                    Kararlar ({data?.recent_decisions.length ?? 0})
                  </button>
                  <button
                    className={`wt-btn wt-btn-sm ${logMode === 'events' ? 'active' : ''}`}
                    onClick={() => setLogMode('events')}
                  >
                    Olaylar ({data?.recent_events.length ?? 0})
                  </button>
                </div>
              </div>

              <div className="wt-filter-row">
                <input
                  style={{ flex: 1 }}
                  placeholder="Sipariş, görev, robot, tür ara..."
                  value={logSearch}
                  onChange={(e) => setLogSearch(e.target.value)}
                />
                {logMode === 'decisions' && (
                  <select
                    className="wt-select-sm"
                    value={decisionKindFilter}
                    onChange={(e) =>
                      setDecisionKindFilter(e.target.value as 'all' | 'plan' | 'repair' | 'assign' | 'release')
                    }
                  >
                    <option value="all">Tür: Tümü</option>
                    <option value="plan">plan</option>
                    <option value="repair">repair</option>
                    <option value="assign">assign</option>
                    <option value="release">release</option>
                  </select>
                )}
              </div>

              <div className="wt-event-stream">
                {logMode === 'decisions' ? (
                  filteredDecisions.length === 0 ? (
                    <div className="wt-empty-cell">Eşleşen karar kaydı yok.</div>
                  ) : (
                    filteredDecisions.slice(0, 80).map((d, idx) => {
                      const det = d.details;
                      const summaryText =
                        d.kind === 'plan'
                          ? `v${det.plan_version ?? '-'} · J=${det.J_best ?? '-'}s · ${det.accepted ? 'accepted' : 'kept'} · Δ(${det.changed_task_positions ?? 0}/${det.changed_release_positions ?? 0}) · ${det.wall_ms ?? '-'}ms`
                          : d.kind === 'repair'
                            ? `v${det.plan_version ?? '-'} · ${det.trigger ?? 'repair'} · moved(${det.moved_tasks ?? 0}/${det.moved_releases ?? 0})`
                            : d.kind === 'assign'
                              ? `${det.order_id ?? ''} · ${det.task_id ?? ''} → ${det.robot_id ?? ''} (eta=${det.expected_finish_s ?? '-'}s)`
                              : `${det.order_id ?? ''} · ${det.carrier_id ?? ''} @ ${det.entry_m ?? '-'}m (${det.zone_id ?? ''})`;
                      return (
                        <div key={`${d.time_s}-${d.kind}-${idx}`} className="wt-event-row">
                          <span className="wt-ev-time">t={d.time_s.toFixed(1)}s</span>
                          <span className="wt-ev-kind">
                            {d.policy}:{d.kind}
                          </span>
                          <span className="wt-ev-meta">{summaryText}</span>
                        </div>
                      );
                    })
                  )
                ) : filteredEvents.length === 0 ? (
                  <div className="wt-empty-cell">Eşleşen olay kaydı yok.</div>
                ) : (
                  filteredEvents.slice(0, 80).map((ev, idx) => (
                    <div key={`${ev.time_s}-${ev.type}-${idx}`} className="wt-event-row">
                      <span className="wt-ev-time">t={ev.time_s.toFixed(1)}s</span>
                      <span className="wt-ev-kind">{ev.type}</span>
                      <span className="wt-ev-meta">
                        {[
                          ev.order_id,
                          ev.item_id,
                          ev.resource_id,
                          ev.from_state && ev.to_state ? `${ev.from_state} → ${ev.to_state}` : ev.to_state,
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      </span>
                    </div>
                  ))
                )}
              </div>
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}

