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
  warning?: string | null;
}

interface PatternQueryResponse {
  encoder_id: string;
  classification?: { top_pattern: string; similarity: number } | null;
  statistics: { sample_count: number; horizons: Record<string, HorizonStats> };
  matches: Array<DetectedPattern & { outcomes?: Record<string, { return_pct: number; mfe_pct: number; mae_pct: number }> }>;
  query_geometry?: DetectedPattern['geometry'];
}

interface PatternScanResponse {
  encoder_id: string;
  detections: Array<DetectedPattern & { outcomes?: Record<string, { return_pct: number }> }>;
}

const SCALE_BARS: Record<'short' | 'mid' | 'long', number> = { short: 16, mid: 48, long: 128 };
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

  const scaleSelect = h(
    'select',
    { class: 'ql-chart-select', 'aria-label': '패턴 스케일' },
    h('option', { value: 'short' }, '단기 캔들 (16봉)'),
    h('option', { value: 'mid', selected: true }, '중기 차트 (48봉)'),
    h('option', { value: 'long' }, '장기 차트 (128봉)'),
  );
  const topKInput = h('input', { type: 'number', value: '15', min: '1', max: '50', style: 'width:64px', 'aria-label': '검색 개수' });
  const minSimInput = h('input', { type: 'number', value: '0.80', min: '0.1', max: '1.0', step: '0.05', style: 'width:70px', 'aria-label': '최소 유사도' });
  const queryBtn = h('button', { class: 'btn btn-primary', type: 'button' }, '최근 구간 유사 검색');
  const scanBtn = h('button', { class: 'btn', type: 'button' }, '등록 패턴 스캔');
  const clearBtn = h('button', { class: 'ql-chart-button', type: 'button' }, '패턴 지우기');

  const statusEl = h('p', { class: 'ql-pattern-status', role: 'status' }, 'QuantLab 로컬 스냅샷에서 순수 OHLCV 기반 퍼지 유사 패턴을 검색합니다.');
  const outputEl = h('div');

  const controls = h(
    'div',
    { class: 'ql-pattern-controls' },
    h('label', {}, '스케일', scaleSelect),
    h('label', {}, 'Top-K', topKInput),
    h('label', {}, '최소 유사도', minSimInput),
    queryBtn,
    scanBtn,
    clearBtn,
  );

  const body = h('div', { class: 'ql-pattern-body', hidden: true }, controls, statusEl, outputEl);
  const titleSpan = h('span', {}, `AI 패턴 연구 · ${currentSymbol} ${currentTimeframe}`);
  const toggleHint = h('span', {}, '열기 ▴');
  const toggle = h('button', { class: 'ql-pattern-toggle', 'aria-expanded': 'false' }, titleSpan, toggleHint);
  const root = h('section', { class: 'ql-pattern', 'aria-label': 'QuantLab AI 패턴 연구' }, toggle, body);

  const renderQueryResult = (data: PatternQueryResponse) => {
    const h24 = data.statistics.horizons['24'] ?? Object.values(data.statistics.horizons)[0];
    const statCard = (label: string, val: string) => h('div', { class: 'ql-metric' }, h('span', {}, label), h('strong', {}, val));
    const clsText = data.classification ? `${data.classification.top_pattern} (${(data.classification.similarity * 100).toFixed(1)}%)` : '임의 구간 검색';

    const statsRow = h(
      'div',
      { class: 'ql-pattern-stats' },
      statCard('패턴 분류', clsText),
      statCard('독립 표본 수', `${data.statistics.sample_count}건`),
      statCard('승률 (+24봉)', h24?.win_rate != null ? `${(h24.win_rate * 100).toFixed(1)}%` : '—'),
      statCard('중앙 수익률', h24?.median_return_pct != null ? `${h24.median_return_pct.toFixed(2)}%` : '—'),
      statCard('평균 MFE / MAE', h24?.avg_mfe_pct != null && h24?.avg_mae_pct != null ? `+${h24.avg_mfe_pct.toFixed(2)}% / ${h24.avg_mae_pct.toFixed(2)}%` : '—'),
    );

    const rows = data.matches.map((m) => {
      const o24 = m.outcomes?.['24']?.return_pct;
      return h(
        'tr',
        { class: 'ql-pattern-row', title: '클릭하면 차트가 해당 과거 시점으로 이동합니다', onclick: () => ctx.onFocusTime(m.end_time) },
        h('td', {}, `${formatKst(m.start_time)} – ${formatKst(m.end_time)}`),
        h('td', {}, `${(m.similarity * 100).toFixed(1)}%`),
        h('td', { class: o24 !== undefined && o24 < 0 ? 'ql-negative' : '' }, o24 !== undefined ? `${o24.toFixed(2)}%` : '—'),
      );
    });

    const table = h(
      'div',
      { class: 'ql-trades-scroll' },
      h(
        'table',
        { class: 'ql-pattern-table' },
        h('thead', {}, h('tr', {}, h('th', {}, '과거 구간 (KST, 클릭 이동)'), h('th', {}, '유사도'), h('th', {}, '+24봉 수익률'))),
        h('tbody', {}, ...rows),
      ),
    );
    outputEl.replaceChildren(statsRow, table);
  };

  const renderScanResult = (data: PatternScanResponse) => {
    const rows = data.detections.map((d) => {
      const o24 = d.outcomes?.['24']?.return_pct;
      return h(
        'tr',
        { class: 'ql-pattern-row', title: '클릭하면 차트가 해당 시점으로 이동합니다', onclick: () => ctx.onFocusTime(d.end_time) },
        h('td', {}, `${d.pattern_name ?? 'pattern'} (${formatKst(d.start_time)} – ${formatKst(d.end_time)})`),
        h('td', {}, `${(d.similarity * 100).toFixed(1)}%`),
        h('td', { class: o24 !== undefined && o24 < 0 ? 'ql-negative' : '' }, o24 !== undefined ? `${o24.toFixed(2)}%` : '—'),
      );
    });
    outputEl.replaceChildren(
      h(
        'div',
        { class: 'ql-trades-scroll' },
        h(
          'table',
          { class: 'ql-pattern-table' },
          h('thead', {}, h('tr', {}, h('th', {}, '검출 패턴 · 구간 (KST)'), h('th', {}, '유사도'), h('th', {}, '+24봉 수익률'))),
          h('tbody', {}, ...rows),
        ),
      ),
    );
  };

  queryBtn.addEventListener('click', async () => {
    if (currentSource !== 'quantlab') {
      statusEl.textContent = '패턴 검색은 QuantLab 로컬 데이터 소스 선택 시에만 동작합니다.';
      return;
    }
    const bars = ctx.bars();
    const scale = scaleSelect.value as 'short' | 'mid' | 'long';
    const w = SCALE_BARS[scale];
    if (bars.length < w) {
      statusEl.textContent = `로드된 봉(${bars.length}개)이 선택한 윈도우(${w}봉)보다 적습니다.`;
      return;
    }
    const startBar = bars[bars.length - w];
    const endBar = bars[bars.length - 1];
    const stepMs = bars.length >= 2 ? bars[1].timestamp - bars[0].timestamp : 300_000;
    queryBtn.disabled = true;
    statusEl.textContent = '유사 패턴 검색 및 사후 수익률 분포 계산 중…';
    try {
      const res = await fetch(`${API_BASE}/patterns/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          symbol: currentSymbol,
          timeframe: currentTimeframe,
          start_time: startBar.timestamp,
          end_time: endBar.timestamp + stepMs,
          scale,
          window_bars: w,
          top_k: Number(topKInput.value) || 15,
          horizons: [12, 24, 48],
          exclude_future: true,
        }),
        signal: AbortSignal.timeout(30_000),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      const data = (await res.json()) as PatternQueryResponse;
      renderQueryResult(data);
      const overlays: DetectedPattern[] = [...data.matches];
      if (data.query_geometry) {
        overlays.unshift({
          pattern_name: data.classification?.top_pattern ?? 'Query',
          similarity: data.classification?.similarity ?? 1.0,
          start_time: startBar.timestamp,
          end_time: endBar.timestamp,
          geometry: data.query_geometry,
        });
      }
      ctx.onDetections(overlays);
      statusEl.textContent = `완료 (${data.encoder_id}) · 유사 구간 ${data.matches.length}건 · 과거 행을 클릭하면 차트가 이동합니다.`;
    } catch (error) {
      statusEl.textContent = `검색 실패: ${error instanceof Error ? error.message : String(error)}`;
    } finally {
      queryBtn.disabled = false;
    }
  });

  scanBtn.addEventListener('click', async () => {
    if (currentSource !== 'quantlab') {
      statusEl.textContent = '패턴 스캔은 QuantLab 로컬 데이터 소스 선택 시에만 동작합니다.';
      return;
    }
    scanBtn.disabled = true;
    statusEl.textContent = '등록된 프로토타입 패턴 스캔 중…';
    try {
      const params = new URLSearchParams({
        symbol: currentSymbol,
        timeframe: currentTimeframe,
        min_sim: String(Number(minSimInput.value) || 0.8),
        limit: String(Number(topKInput.value) || 20),
      });
      const res = await fetch(`${API_BASE}/patterns/scan?${params}`, { signal: AbortSignal.timeout(30_000) });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      const data = (await res.json()) as PatternScanResponse;
      renderScanResult(data);
      ctx.onDetections(data.detections);
      statusEl.textContent = data.detections.length
        ? `스캔 완료 (${data.encoder_id}) · ${data.detections.length}건 검출`
        : '조건을 만족하는 등록 패턴이 없습니다. 먼저 프로토타입을 등록하거나 최소 유사도를 낮춰보세요.';
    } catch (error) {
      statusEl.textContent = `스캔 실패: ${error instanceof Error ? error.message : String(error)}`;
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
    ctx.onResize();
  });

  const setContext = (source: string, symbol: string, timeframe: string) => {
    currentSource = source;
    currentSymbol = symbol;
    currentTimeframe = timeframe;
    titleSpan.textContent = `AI 패턴 연구 · ${symbol} ${timeframe}`;
  };

  return { root, setContext };
}
