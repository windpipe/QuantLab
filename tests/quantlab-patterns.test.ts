import { describe, expect, it } from 'vitest';
import { patternOverlays, QUANTLAB_PATTERN_GROUP, type DetectedPattern } from '../src/chart/quantlabPatterns';
import { forecastOverlays, QUANTLAB_FORECAST_GROUP, type KronosForecastResult } from '../src/chart/quantlabForecast';

const bars = [
  { timestamp: 1000, open: 100, high: 102, low: 99, close: 101 },
  { timestamp: 2000, open: 101, high: 105, low: 100, close: 104 },
  { timestamp: 3000, open: 104, high: 106, low: 101, close: 102 },
  { timestamp: 4000, open: 102, high: 110, low: 101, close: 109 },
  { timestamp: 5000, open: 109, high: 109, low: 103, close: 104 },
];

const hnsDetection: DetectedPattern = {
  pattern_name: 'head_and_shoulders',
  similarity: 0.912,
  start_time: 1000,
  end_time: 5000,
  geometry: {
    pattern_type: 'wave',
    box: { start_time: 1000, end_time: 5000, high: 110, low: 99 },
    polyline: [
      { label: 'Start', time: 1000, price: 101 },
      { label: 'LS', time: 2000, price: 105 },
      { label: 'Neck1', time: 3000, price: 101 },
      { label: 'Head', time: 4000, price: 110 },
      { label: 'End', time: 5000, price: 104 },
    ],
    guides: [
      {
        kind: 'neckline',
        points: [
          { time: 3000, price: 101 },
          { time: 5000, price: 104 },
        ],
      },
    ],
  },
};

describe('patternOverlays', () => {
  it('converts unified pattern geometry into a single locked quantlabPattern overlay', () => {
    const overlays = patternOverlays([hnsDetection], bars);
    expect(overlays).toHaveLength(1);
    const ov = overlays[0];
    expect(ov.name).toBe('quantlabPattern');
    expect(ov.groupId).toBe(QUANTLAB_PATTERN_GROUP);
    expect(ov.lock).toBe(true);
    // 2 box corners + 5 polyline landmarks + 2 neckline guide points
    expect(ov.points).toHaveLength(9);
    expect(ov.extendData.patternType).toBe('wave');
    expect(ov.extendData.polylineCount).toBe(5);
    expect(ov.extendData.landmarkLabels).toEqual(['Start', 'LS', 'Neck1', 'Head', 'End']);
    expect(ov.extendData.guides).toEqual([{ kind: 'neckline', count: 2 }]);
    expect(ov.extendData.badgeText).toBe('head_and_shoulders · 91.2%');
  });

  it('hides pattern overlays while Replay is active', () => {
    expect(patternOverlays([hnsDetection], bars, { replayActive: true })).toEqual([]);
  });

  it('rejects out-of-range or invalid geometries', () => {
    const outOfRange: DetectedPattern = {
      ...hnsDetection,
      geometry: {
        ...hnsDetection.geometry!,
        box: { start_time: 9000, end_time: 12000, high: 110, low: 99 },
      },
    };
    const invalidBox: DetectedPattern = {
      ...hnsDetection,
      geometry: {
        ...hnsDetection.geometry!,
        box: { start_time: 5000, end_time: 1000, high: 110, low: 99 },
      },
    };
    expect(patternOverlays([outOfRange, invalidBox], bars)).toEqual([]);
  });
});

describe('forecastOverlays', () => {
  const forecast: KronosForecastResult = {
    model_key: 'base',
    model_id: 'NeoQuasar/Kronos-base',
    device: 'cuda:0',
    context_bars: 512,
    pred_len: 2,
    sample_count: 5,
    step_ms: 1000,
    anchor_times: [4000, 5000],
    anchor_closes: [109, 104],
    elapsed_ms: 420,
    summary: {
      last_close: 104,
      predicted_end_close: 106.5,
      expected_change_pct: 2.404,
      upside_prob: 0.8,
      p10_end_pct: -0.5,
      p90_end_pct: 4.2,
    },
    candles: [
      { time: 6000, open: 104, high: 106, low: 103.5, close: 105.2, volume: 20 },
      { time: 7000, open: 105.2, high: 107.2, low: 104.8, close: 106.5, volume: 22 },
    ],
    bands: [
      { time: 6000, p10: 103.8, p50: 105.2, p90: 106.1 },
      { time: 7000, p10: 103.5, p50: 106.5, p90: 108.4 },
    ],
  };

  it('anchors quantlabForecast to the last two real bars without mutating bars', () => {
    const overlays = forecastOverlays(forecast, bars);
    expect(overlays).toHaveLength(1);
    expect(overlays[0].name).toBe('quantlabForecast');
    expect(overlays[0].groupId).toBe(QUANTLAB_FORECAST_GROUP);
    expect(overlays[0].points).toEqual([
      { timestamp: 4000, value: 109 },
      { timestamp: 5000, value: 104 },
    ]);
    expect(overlays[0].extendData.badgeText).toContain('Kronos-base');
    expect(overlays[0].extendData.candles).toHaveLength(2);
  });

  it('keeps forecast anchored at the origin vertical line during Replay as new real bars arrive', () => {
    const advancedBars = [
      ...bars,
      { timestamp: 6000, open: 104, high: 106, low: 103, close: 105.5 },
      { timestamp: 7000, open: 105.5, high: 107, low: 104.5, close: 106.8 },
    ];
    const overlays = forecastOverlays(forecast, advancedBars, { replayActive: true });
    expect(overlays).toHaveLength(1);
    expect(overlays[0].points).toEqual([
      { timestamp: 4000, value: 109 },
      { timestamp: 5000, value: 104 },
    ]);
    expect(overlays[0].extendData.originLabel).toContain('리플레이');
    // Still rejects when the forecast's anchor bars do not exist in the loaded bars
    expect(forecastOverlays({ ...forecast, anchor_times: [8000, 9000] }, advancedBars, { replayActive: true })).toEqual([]);
  });
});
