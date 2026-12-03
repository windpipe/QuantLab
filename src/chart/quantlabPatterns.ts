import type { KLineData } from 'klinecharts';

export interface PatternBox {
  start_time: number;
  end_time: number;
  high: number;
  low: number;
}

export interface PatternLandmark {
  label: string;
  time: number;
  price: number;
}

export interface PatternGuidePoint {
  time: number;
  price: number;
}

export interface PatternGuide {
  kind: string;
  points: PatternGuidePoint[];
}

export interface PatternGeometry {
  pattern_type: 'wave' | 'channel' | 'candle' | 'arbitrary' | string;
  box: PatternBox;
  polyline: PatternLandmark[];
  guides: PatternGuide[];
}

export interface DetectedPattern {
  pattern_name?: string | null;
  similarity: number;
  start_time: number;
  end_time: number;
  geometry?: PatternGeometry | null;
}

export interface QuantLabPatternExtendData {
  patternType: string;
  badgeText: string;
  polylineCount: number;
  landmarkLabels: string[];
  guides: Array<{ kind: string; count: number }>;
}

export const QUANTLAB_PATTERN_GROUP = 'quantlab-patterns';

const isValidPoint = (time: number, value: number) =>
  Number.isFinite(time) && Number.isFinite(value) && value > 0;

/** Convert backend PatternMatch geometry into locked KLineChart `quantlabPattern` overlays.
 *
 * Returns an empty list while Replay is active so future pattern detections never leak.
 */
export function patternOverlays(
  detections: readonly DetectedPattern[],
  bars: readonly KLineData[],
  options: { replayActive?: boolean } = {},
) {
  if (options.replayActive || !bars.length || !detections.length) return [];
  const minTime = bars[0].timestamp;
  const maxTime = bars[bars.length - 1].timestamp;

  return detections.flatMap((det, idx) => {
    const geom = det.geometry;
    if (!geom || !geom.box) return [];
    const { box } = geom;
    if (
      !isValidPoint(box.start_time, box.high) ||
      !isValidPoint(box.end_time, box.low) ||
      box.end_time < box.start_time ||
      box.high < box.low
    ) {
      return [];
    }
    // Only render patterns that intersect the loaded chart time range
    if (box.end_time < minTime || box.start_time > maxTime) return [];

    const points: Array<{ timestamp: number; value: number }> = [
      { timestamp: box.start_time, value: box.high },
      { timestamp: box.end_time, value: box.low },
    ];

    const landmarkLabels: string[] = [];
    for (const lm of geom.polyline ?? []) {
      if (!isValidPoint(lm.time, lm.price)) continue;
      points.push({ timestamp: lm.time, value: lm.price });
      landmarkLabels.push(lm.label);
    }

    const guides: Array<{ kind: string; count: number }> = [];
    for (const g of geom.guides ?? []) {
      const validPts = (g.points ?? []).filter((p) => isValidPoint(p.time, p.price));
      if (!validPts.length) continue;
      for (const p of validPts) {
        points.push({ timestamp: p.time, value: p.price });
      }
      guides.push({ kind: g.kind, count: validPts.length });
    }

    const simPct = Number.isFinite(det.similarity) ? `${(det.similarity * 100).toFixed(1)}%` : '';
    const title = det.pattern_name || geom.pattern_type;
    const badgeText = simPct ? `${title} · ${simPct}` : title;

    const extendData: QuantLabPatternExtendData = {
      patternType: geom.pattern_type,
      badgeText,
      polylineCount: landmarkLabels.length,
      landmarkLabels,
      guides,
    };

    return [
      {
        name: 'quantlabPattern',
        id: `ql-pattern-${idx}-${box.start_time}-${box.end_time}`,
        groupId: QUANTLAB_PATTERN_GROUP,
        lock: true,
        points,
        extendData,
      },
    ];
  });
}
