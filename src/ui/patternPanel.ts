import { h } from './dom';
import './patternPanel.css';
import type { KLineData } from 'klinecharts';
import type { DetectedPattern } from '../chart/quantlabPatterns';

export interface PatternPanelContext {
  symbol: string;
  timeframe: string;
  source: string;
  bars: () => readonly KLineData[];
  onDetections: (detections: DetectedPattern[]) => void;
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

export function createPatternPanel(ctx: PatternPanelContext) {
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

  const statusEl = h(
    'p',
    { class: 'ql-pattern-status', role: 'status' },
    '불 플래그·헤드앤숄더·망치형 등 차트/캔들 패턴을 퍼지 유사도로 검출해 차트에 표시합니다.',
  );
  const outputEl = h('div');

  const controls = h(
    'div',
    { class: 'ql-pattern-controls' },
    h('label', {}, '패턴', patternSelect),
    h('label', {}, '범위', rangeSelect),
    h('label', {}, '최소 유사도', minSimInput),
    h('label', {}, '최대 건수', limitInput),
    scanBtn,
    clearBtn,
  );

  const body = h('div', { class: 'ql-pattern-body', hidden: true }, controls, statusEl, outputEl);
  const titleSpan = h('span', {}, `AI 패턴 검출기 · ${currentSymbol} ${currentTimeframe}`);
  const toggleHint = h('span', {}, '열기 ▴');
  const toggle = h('button', { class: 'ql-pattern-toggle', 'aria-expanded': 'false' }, titleSpan, toggleHint);
  const root = h('section', { class: 'ql-pattern', 'aria-label': 'QuantLab AI 패턴 검출기' }, toggle, body);

  const loadPrototypes = async () => {
    if (prototypesLoaded) return;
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
    titleSpan.textContent = `AI 패턴 검출기 · ${symbol} ${timeframe}`;
  };

  return { root, setContext };
}
