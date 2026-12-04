import type { KLineData } from 'klinecharts';

export interface ForecastCandle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface ForecastBand {
  time: number;
  p10: number;
  p50: number;
  p90: number;
}

export interface KronosForecastResult {
  model_key: 'base' | 'small' | 'mini' | string;
  model_id: string;
  device: string;
  context_bars: number;
  pred_len: number;
  sample_count: number;
  step_ms: number;
  anchor_times: [number, number];
  anchor_closes: [number, number];
  elapsed_ms: number;
  summary: {
    last_close: number;
    predicted_end_close: number;
    expected_change_pct: number;
    upside_prob: number;
    p10_end_pct: number;
    p90_end_pct: number;
  };
  candles: ForecastCandle[];
  bands: ForecastBand[];
}

export interface QuantLabForecastExtendData {
  badgeText: string;
  originLabel: string;
  anchorClose: number;
  candles: ForecastCandle[];
  bands: ForecastBand[];
}

export const QUANTLAB_FORECAST_GROUP = 'quantlab-kronos-forecast';

/** Build a locked `quantlabForecast` overlay anchored to the forecast origin bars.
 *
 * Matches `anchor_times` anywhere in `bars` so during Replay the vertical origin line
 * and predicted candles stay fixed while subsequent real candles advance over them.
 * Never mutates real OHLCV `dataList`.
 */
export function forecastOverlays(
  result: KronosForecastResult | null,
  bars: readonly KLineData[],
  options: { replayActive?: boolean } = {},
) {
  if (!result || bars.length < 2 || !result.candles.length) return [];

  const [tPrev, tLast] = result.anchor_times;
  let prevBar: KLineData | undefined;
  let lastBar: KLineData | undefined;
  for (let i = bars.length - 1; i >= 1; i--) {
    if (bars[i].timestamp === tLast && bars[i - 1].timestamp === tPrev) {
      lastBar = bars[i];
      prevBar = bars[i - 1];
      break;
    }
  }
  if (!prevBar || !lastBar) return [];

  const sign = result.summary.expected_change_pct >= 0 ? '+' : '';
  const upPct = Math.round(result.summary.upside_prob * 100);
  const badgeText = `Kronos-${result.model_key} (${result.pred_len}봉) · ${sign}${result.summary.expected_change_pct.toFixed(2)}% · 상승 ${upPct}%`;
  const originLabel = options.replayActive ? '리플레이 기준 ▶ 예측' : '예측 기준 ▶';

  const extendData: QuantLabForecastExtendData = {
    badgeText,
    originLabel,
    anchorClose: lastBar.close,
    candles: result.candles,
    bands: result.bands,
  };

  return [
    {
      name: 'quantlabForecast',
      id: `ql-forecast-${result.model_key}-${tLast}`,
      groupId: QUANTLAB_FORECAST_GROUP,
      lock: true,
      points: [
        { timestamp: prevBar.timestamp, value: prevBar.close },
        { timestamp: lastBar.timestamp, value: lastBar.close },
      ],
      extendData,
    },
  ];
}
