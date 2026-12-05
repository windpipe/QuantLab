import { h } from './dom';
import './patternPanel.css';
import type { KLineData } from 'klinecharts';
import type { DetectedPattern } from '../chart/quantlabPatterns';
import type { KronosForecastResult } from '../chart/quantlabForecast';
import { KronosWebPredictor, loadOrtWeb } from '../ai/kronosWeb';

export interface PatternPanelContext {
  symbol: string;
  timeframe: string;
  source: string;
  bars: () => readonly KLineData[];
  onDetections: (detections: DetectedPattern[]) => void;
  onForecast: (forecast: KronosForecastResult | null) => void;
  onFocusTime: (timestamp: number) => void;
  onResize: () => void;
}

interface HorizonStats {
  horizon_bars: number;
  sample_count: number;
  win_rate: number | null;
  median_return_pct: number | null;
  avg_mfe_pct: number | null;
  avg_mae_pct: number | null;
}

interface PatternScanDetection extends DetectedPattern {
  scale?: string;
  snapshot_revision?: string;
  outcomes?: Record<string, { return_pct: number }>;
}

interface PatternScanResponse {
  encoder_id: string;
  detections: PatternScanDetection[];
  statistics?: { sample_count: number; horizons: Record<string, HorizonStats> } | null;
}

interface PrototypeMeta {
  name: string;
  scale: string;
  category: string;
  description: string;
}

const DEFAULT_PATTERNS: Array<{ name: string; label: string }> = [
  { name: 'bullish_flag', label: '상승 깃발형 (Bullish Flag)' },
  { name: 'bearish_flag', label: '하락 깃발형 (Bearish Flag)' },
  { name: 'head_and_shoulders', label: '헤드앤숄더 (Head & Shoulders)' },
  { name: 'inverse_head_and_shoulders', label: '역헤드앤숄더 W형 (Inverse H&S)' },
  { name: 'double_bottom', label: '이중바닥 W형 (Double Bottom)' },
  { name: 'double_top', label: '이중천장 M형 (Double Top)' },
  { name: 'hammer', label: '망치형 (Hammer)' },
  { name: 'hanging_man', label: '교수형 (Hanging Man)' },
  { name: 'inverted_hammer', label: '역망치형 (Inverted Hammer)' },
  { name: 'shooting_star', label: '유성형 (Shooting Star)' },
  { name: 'bullish_engulfing', label: '상승 장악형 (Bullish Engulfing)' },
  { name: 'bearish_engulfing', label: '하락 장악형 (Bearish Engulfing)' },
];

const formatKst = (ts: number) =>
  new Intl.DateTimeFormat('ko-KR', {
    timeZone: 'Asia/Seoul',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(ts);

const API_BASE = 'http://127.0.0.1:8765';
const DEFAULT_KOFI_URL = 'https://ko-fi.com/iotalabs';
const DEFAULT_PATREON_URL = 'https://www.patreon.com/c/u58521853';

function isLocalOrigin(): boolean {
  if (typeof window === 'undefined') return true;
  const host = window.location.hostname;
  return host === '127.0.0.1' || host === 'localhost';
}

export function createPatternPanel(ctx: PatternPanelContext) {
  const localMode = isLocalOrigin();
  const kofiUrl = (import.meta.env?.VITE_KOFI_URL as string | undefined) || DEFAULT_KOFI_URL;
  const patreonUrl = (import.meta.env?.VITE_PATREON_URL as string | undefined) || DEFAULT_PATREON_URL;
  const staticOnnxBase = (import.meta.env?.VITE_KRONOS_ONNX_BASE as string | undefined) || './onnx/kronos-mini';
  let currentSymbol = ctx.symbol;
  let currentTimeframe = ctx.timeframe;
  let currentSource = ctx.source;
  let prototypesLoaded = false;

  const patternSelect = h(
    'select',
    { class: 'ql-chart-select', 'aria-label': '검출 패턴 선택' },
    h('option', { value: '__all__' }, '전체 패턴 (12종)'),
    ...DEFAULT_PATTERNS.map((p) => h('option', { value: p.name }, p.label)),
  );
  const rangeSelect = h(
    'select',
    { class: 'ql-chart-select', 'aria-label': '스캔 범위' },
    h('option', { value: 'loaded', selected: true }, '현재 차트 구간'),
    h('option', { value: 'full' }, '전체 저장 스냅샷'),
  );
  const minSimInput = h('input', {
    type: 'number',
    value: '0.78',
    min: '0.30',
    max: '1.00',
    step: '0.02',
    style: 'width:70px',
    'aria-label': '최소 유사도',
  });
  const limitInput = h('input', {
    type: 'number',
    value: '25',
    min: '1',
    max: '100',
    style: 'width:62px',
    'aria-label': '최대 검출 수',
  });

  const scanBtn = h('button', { class: 'btn btn-primary', type: 'button' }, '패턴 찾기');
  const clearBtn = h('button', { class: 'ql-chart-button', type: 'button' }, '패턴 지우기');

  const kronosModelSelect = h(
    'select',
    { class: 'ql-chart-select', 'aria-label': 'Kronos 모델 선택' },
    h('option', { value: 'web-mini', selected: true }, 'Kronos-mini (브라우저 WASM · 8.4MB)'),
    ...(localMode
      ? [
          h('option', { value: 'base' }, 'Kronos-base (서버 GPU · 102M · 512봉)'),
          h('option', { value: 'small' }, 'Kronos-small (서버 GPU · 25M · 512봉)'),
          h('option', { value: 'mini' }, 'Kronos-mini (서버 GPU · 4M · 2048봉)'),
        ]
      : []),
  );
  const predLenSelect = h(
    'select',
    { class: 'ql-chart-select', 'aria-label': '예측 봉 수' },
    h('option', { value: '12' }, '향후 12봉'),
    h('option', { value: '24', selected: true }, '향후 24봉'),
    h('option', { value: '48' }, '향후 48봉'),
  );
  const sampleSelect = h(
    'select',
    { class: 'ql-chart-select', 'aria-label': '몬테카를로 경로 수' },
    h('option', { value: '1' }, '1경로 (빠름)'),
    h('option', { value: '5', selected: true }, '5경로 (P10-P90)'),
    h('option', { value: '10' }, '10경로 (정밀)'),
  );
  const forecastBtn = h('button', { class: 'btn btn-primary', type: 'button' }, 'Kronos 미래 예측');
  const clearForecastBtn = h('button', { class: 'ql-chart-button', type: 'button' }, '예측 지우기');

  const supportLinks: HTMLElement[] = [];
  if (kofiUrl) {
    supportLinks.push(
      h(
        'a',
        {
          class: 'ql-support-btn ql-kofi-btn',
          href: kofiUrl,
          target: '_blank',
          rel: 'noopener noreferrer',
          title: 'Ko-fi로 QuantLab 개발 후원하기',
        },
        '☕ Ko-fi 후원',
      ),
    );
  }
  if (patreonUrl) {
    supportLinks.push(
      h(
        'a',
        {
          class: 'ql-support-btn ql-patreon-btn',
          href: patreonUrl,
          target: '_blank',
          rel: 'noopener noreferrer',
          title: 'Patreon으로 QuantLab 후원하기',
        },
        'Patreon',
      ),
    );
  }

  const statusEl = h(
    'p',
    { class: 'ql-pattern-status', role: 'status' },
    localMode
      ? '불 플래그·헤드앤숄더·망치형 등 패턴 검출과 Kronos 미래 캔들 예측(탐색 참고용)을 차트에 표시합니다.'
      : '브라우저 WASM으로 Kronos-mini AI 미래 캔들 예측(P10~P90, 탐색 참고용)을 서버 없이 바로 실행합니다.',
  );
  const outputEl = h('div');

  const controls = h(
    'div',
    { class: 'ql-pattern-controls', hidden: !localMode },
    h('label', {}, '패턴', patternSelect),
    h('label', {}, '범위', rangeSelect),
    h('label', {}, '최소 유사도', minSimInput),
    h('label', {}, '최대 건수', limitInput),
    scanBtn,
    clearBtn,
  );
  const forecastControls = h(
    'div',
    { class: 'ql-pattern-controls' },
    h('label', {}, 'Kronos', kronosModelSelect),
    h('label', {}, '예측', predLenSelect),
    h('label', {}, '샘플', sampleSelect),
    forecastBtn,
    clearForecastBtn,
    ...(supportLinks.length ? [h('span', { class: 'ql-support-group' }, ...supportLinks)] : []),
  );

  const initialExpanded = !localMode;
  const body = h('div', { class: 'ql-pattern-body', hidden: !initialExpanded }, controls, forecastControls, statusEl, outputEl);
  const titleSpan = h(
    'span',
    {},
    localMode ? `AI 패턴 검출기 · ${currentSymbol} ${currentTimeframe}` : `Kronos AI 미래 예측 · ${currentSymbol} ${currentTimeframe}`,
  );
  const toggleHint = h('span', {}, initialExpanded ? '닫기 ▾' : '열기 ▴');
  const toggle = h('button', { class: 'ql-pattern-toggle', 'aria-expanded': String(initialExpanded) }, titleSpan, toggleHint);
  const root = h('section', { class: 'ql-pattern', 'aria-label': 'QuantLab AI 패턴 검출기' }, toggle, body);

  const loadPrototypes = async () => {
    if (!localMode || prototypesLoaded) return;
    try {
      const res = await fetch(`${API_BASE}/patterns/prototypes`, { signal: AbortSignal.timeout(5_000) });
      if (!res.ok) return;
      const data = (await res.json()) as { prototypes?: PrototypeMeta[] };
      if (!data.prototypes?.length) return;
      const selected = patternSelect.value;
      patternSelect.replaceChildren(
        h('option', { value: '__all__' }, `전체 패턴 (${data.prototypes.length}종)`),
        ...data.prototypes.map((p) => h('option', { value: p.name }, p.description || p.name)),
      );
      if ([...patternSelect.options].some((o) => o.value === selected)) patternSelect.value = selected;
      prototypesLoaded = true;
    } catch {
      // Keep built-in fallback list when API is offline
    }
  };

  const submitFeedback = async (
    det: PatternScanDetection,
    encoderId: string,
    verdict: 'positive' | 'negative',
    posBtn: HTMLButtonElement,
    negBtn: HTMLButtonElement,
  ) => {
    posBtn.disabled = true;
    negBtn.disabled = true;
    try {
      const res = await fetch(`${API_BASE}/patterns/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          symbol: currentSymbol,
          timeframe: currentTimeframe,
          pattern_name: det.pattern_name ?? 'unknown',
          scale: det.scale ?? 'mid',
          category: det.geometry?.pattern_type ?? 'arbitrary',
          start_time: det.start_time,
          end_time: det.end_time,
          verdict,
          similarity: det.similarity,
          encoder_id: encoderId,
          revision: det.snapshot_revision ?? null,
        }),
        signal: AbortSignal.timeout(10_000),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const payload = (await res.json()) as { summary?: { positive: number; negative: number; total: number } };
      posBtn.classList.toggle('active-pos', verdict === 'positive');
      negBtn.classList.toggle('active-neg', verdict === 'negative');
      const sum = payload.summary;
      if (sum) {
        statusEl.textContent = `피드백 저장 완료 (누적 👍 ${sum.positive} / 👎 ${sum.negative}, 총 ${sum.total}건) · LoRA 재학습 시 Hard Negative로 자동 반영됩니다.`;
      }
    } catch (error) {
      statusEl.textContent = `피드백 저장 실패: ${error instanceof Error ? error.message : String(error)}`;
    } finally {
      posBtn.disabled = false;
      negBtn.disabled = false;
    }
  };

  const renderScanResult = (data: PatternScanResponse) => {
    const h24 = data.statistics?.horizons?.['24'];
    const statCard = (label: string, val: string) => h('div', { class: 'ql-metric' }, h('span', {}, label), h('strong', {}, val));
    const statsRow = h(
      'div',
      { class: 'ql-pattern-stats' },
      statCard('검출 건수', `${data.detections.length}건`),
      statCard('승률 (+24봉)', h24?.win_rate != null ? `${(h24.win_rate * 100).toFixed(1)}%` : '—'),
      statCard('중앙 수익률', h24?.median_return_pct != null ? `${h24.median_return_pct.toFixed(2)}%` : '—'),
      statCard(
        '평균 MFE / MAE',
        h24?.avg_mfe_pct != null && h24?.avg_mae_pct != null
          ? `+${h24.avg_mfe_pct.toFixed(2)}% / ${h24.avg_mae_pct.toFixed(2)}%`
          : '—',
      ),
    );

    const rows = data.detections.map((d) => {
      const o24 = d.outcomes?.['24']?.return_pct;
      const posBtn = h('button', { class: 'ql-fb-btn', type: 'button', title: '진짜 패턴으로 저장 (Positive)' }, '👍');
      const negBtn = h('button', { class: 'ql-fb-btn', type: 'button', title: '가짜 오탐으로 저장 (Hard Negative)' }, '👎');
      posBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        void submitFeedback(d, data.encoder_id, 'positive', posBtn, negBtn);
      });
      negBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        void submitFeedback(d, data.encoder_id, 'negative', posBtn, negBtn);
      });
      return h(
        'tr',
        {
          class: 'ql-pattern-row',
          title: '클릭하면 차트가 해당 패턴 위치로 이동합니다',
          onclick: () => ctx.onFocusTime(d.end_time),
        },
        h('td', {}, `${d.pattern_name ?? 'pattern'} · ${formatKst(d.start_time)} – ${formatKst(d.end_time)}`),
        h('td', {}, `${(d.similarity * 100).toFixed(1)}%`),
        h('td', { class: o24 !== undefined && o24 < 0 ? 'ql-negative' : '' }, o24 !== undefined ? `${o24.toFixed(2)}%` : '—'),
        h('td', {}, h('span', { class: 'ql-fb-group' }, posBtn, negBtn)),
      );
    });

    outputEl.replaceChildren(
      statsRow,
      h(
        'div',
        { class: 'ql-trades-scroll' },
        h(
          'table',
          { class: 'ql-pattern-table' },
          h(
            'thead',
            {},
            h(
              'tr',
              {},
              h('th', {}, '검출 패턴 · 구간 (KST, 클릭 이동)'),
              h('th', {}, '유사도'),
              h('th', {}, '+24봉 수익률'),
              h('th', {}, '학습 피드백'),
            ),
          ),
          h('tbody', {}, ...rows),
        ),
      ),
    );
  };

  scanBtn.addEventListener('click', async () => {
    if (currentSource !== 'quantlab') {
      statusEl.textContent = '패턴 검출은 QuantLab 로컬 데이터 소스 선택 시에만 동작합니다.';
      return;
    }
    const bars = ctx.bars();
    const params = new URLSearchParams({
      symbol: currentSymbol,
      timeframe: currentTimeframe,
      min_sim: String(Number(minSimInput.value) || 0.78),
      limit: String(Number(limitInput.value) || 25),
    });
    if (patternSelect.value !== '__all__') {
      params.set('patterns', patternSelect.value);
    }
    if (rangeSelect.value === 'loaded' && bars.length >= 2) {
      const stepMs = bars[1].timestamp - bars[0].timestamp;
      params.set('start', String(bars[0].timestamp));
      params.set('end', String(bars[bars.length - 1].timestamp + stepMs));
    }

    scanBtn.disabled = true;
    statusEl.textContent = '패턴 스캔 및 차트 좌표 추출 중…';
    try {
      const res = await fetch(`${API_BASE}/patterns/scan?${params}`, { signal: AbortSignal.timeout(45_000) });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      const data = (await res.json()) as PatternScanResponse;
      renderScanResult(data);
      ctx.onDetections(data.detections);
      statusEl.textContent = data.detections.length
        ? `검출 완료 (${data.encoder_id}) · ${data.detections.length}건 · 차트에 표시되었으며 행을 클릭하면 이동합니다.`
        : '조건을 만족하는 패턴이 없습니다. 최소 유사도를 낮추거나 범위를 전체 저장 스냅샷으로 넓혀보세요.';
    } catch (error) {
      statusEl.textContent = `검출 실패: ${error instanceof Error ? error.message : String(error)}`;
    } finally {
      scanBtn.disabled = false;
    }
  });

  clearBtn.addEventListener('click', () => {
    ctx.onDetections([]);
    outputEl.replaceChildren();
    statusEl.textContent = '차트 패턴 오버레이를 지웠습니다.';
  });

  let webMiniPredictor: KronosWebPredictor | null = null;

  forecastBtn.addEventListener('click', async () => {
    const bars = ctx.bars();
    if (bars.length < 16) {
      statusEl.textContent = `Kronos 예측에는 최소 16봉이 필요합니다 (현재 ${bars.length}봉).`;
      return;
    }
    const model = kronosModelSelect.value;
    const predLen = Number(predLenSelect.value) || 24;
    const sampleCount = Number(sampleSelect.value) || 5;
    const maxCtx = model === 'mini' ? 2048 : model === 'web-mini' ? 512 : 512;
    const sliced = bars.slice(-maxCtx).map((b) => ({
      time: b.timestamp,
      open: b.open,
      high: b.high,
      low: b.low,
      close: b.close,
      volume: b.volume ?? 0,
    }));
    forecastBtn.disabled = true;
    try {
      let data: KronosForecastResult;
      if (model === 'web-mini') {
        if (!webMiniPredictor) {
          statusEl.textContent = '브라우저 WASM 런타임 및 Kronos-mini INT8 ONNX(8.4MB) 로딩 중… (최초 1회 캐시)';
          const ort = await loadOrtWeb();
          if (localMode) {
            try {
              webMiniPredictor = await KronosWebPredictor.load(`${API_BASE}/kronos/onnx/mini`, ort);
            } catch {
              webMiniPredictor = await KronosWebPredictor.load(staticOnnxBase, ort);
            }
          } else {
            webMiniPredictor = await KronosWebPredictor.load(staticOnnxBase, ort);
          }
        }
        statusEl.textContent = `브라우저 ${webMiniPredictor.providers[0].toUpperCase()} KV-Cache 추론 중 (${sliced.length}봉 → 향후 ${predLen}봉, ${sampleCount}경로)…`;
        data = await webMiniPredictor.forecast(sliced, predLen, { sampleCount });
      } else {
        statusEl.textContent = `Kronos-${model} 서버 예측 실행 중 (${sliced.length}봉 입력 → 향후 ${predLen}봉)… 첫 실행 시 모델 다운로드로 수 초 걸릴 수 있습니다.`;
        const res = await fetch(`${API_BASE}/kronos/forecast`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            model,
            pred_len: predLen,
            sample_count: sampleCount,
            candles: sliced,
          }),
          signal: AbortSignal.timeout(120_000),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${res.status}`);
        }
        data = (await res.json()) as KronosForecastResult;
      }
      ctx.onForecast(data);
      const s = data.summary;
      const sign = s.expected_change_pct >= 0 ? '+' : '';
      statusEl.textContent = `Kronos-${data.model_key} 완료 (${data.device}, ${data.elapsed_ms.toFixed(0)}ms) · 예상 변화 ${sign}${s.expected_change_pct.toFixed(2)}% (P10 ${s.p10_end_pct.toFixed(2)}% ~ P90 ${s.p90_end_pct.toFixed(2)}%) · 상승 경로 ${(s.upside_prob * 100).toFixed(0)}% [참고용·실제 시세 아님]`;
    } catch (error) {
      statusEl.textContent = `Kronos 예측 실패: ${error instanceof Error ? error.message : String(error)}`;
    } finally {
      forecastBtn.disabled = false;
    }
  });

  clearForecastBtn.addEventListener('click', () => {
    ctx.onForecast(null);
    statusEl.textContent = 'Kronos 미래 예측 오버레이를 지웠습니다.';
  });

  toggle.addEventListener('click', () => {
    body.hidden = !body.hidden;
    toggle.setAttribute('aria-expanded', String(!body.hidden));
    toggleHint.textContent = body.hidden ? '열기 ▴' : '닫기 ▾';
    if (!body.hidden) void loadPrototypes();
    ctx.onResize();
  });

  const setContext = (source: string, symbol: string, timeframe: string) => {
    currentSource = source;
    currentSymbol = symbol;
    currentTimeframe = timeframe;
    titleSpan.textContent = localMode
      ? `AI 패턴 검출기 · ${symbol} ${timeframe}`
      : `Kronos AI 미래 예측 · ${symbol} ${timeframe}`;
  };

  const setReplay = (active: boolean) => {
    controls.hidden = !localMode || active;
    if (active) {
      outputEl.replaceChildren();
      statusEl.textContent = '리플레이 모드: 현재 시점까지의 캔들만 사용해 Kronos 미래 예측을 실행합니다. 세로 기준선 오른쪽에 예측이 표시됩니다.';
    } else {
      statusEl.textContent = localMode
        ? '불 플래그·헤드앤숄더·망치형 등 패턴 검출과 Kronos 미래 캔들 예측(탐색 참고용)을 차트에 표시합니다.'
        : '브라우저 WASM으로 Kronos-mini AI 미래 캔들 예측(P10~P90, 탐색 참고용)을 서버 없이 바로 실행합니다.';
    }
  };

  return { root, setContext, setReplay };
}
