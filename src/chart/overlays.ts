import { registerOverlay, type OverlayFigure } from 'klinecharts';
import type { QuantLabPatternExtendData } from './quantlabPatterns';
import type { QuantLabForecastExtendData } from './quantlabForecast';

export interface DrawingTool {
  /** Chart engine overlay name. */
  overlay: string;
  label: string;
  /** KeyboardEvent.code used with Alt. */
  shortcut?: string;
  icon: string;
}

const svg = (body: string) =>
  `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;

export const DRAWING_TOOLS: readonly DrawingTool[] = [
  { overlay: 'segment', label: 'Trend line', shortcut: 'KeyT', icon: svg('<path d="M4 19 20 5"/><circle cx="4" cy="19" r="1.6" fill="currentColor"/><circle cx="20" cy="5" r="1.6" fill="currentColor"/>') },
  { overlay: 'rayLine', label: 'Ray', shortcut: 'KeyR', icon: svg('<path d="M4 18 21 6"/><circle cx="4" cy="18" r="1.6" fill="currentColor"/>') },
  { overlay: 'straightLine', label: 'Extended line', icon: svg('<path d="M2 19 22 5"/>') },
  { overlay: 'horizontalStraightLine', label: 'Horizontal line', shortcut: 'KeyH', icon: svg('<path d="M2 12h20"/><circle cx="12" cy="12" r="1.6" fill="currentColor"/>') },
  { overlay: 'horizontalRayLine', label: 'Horizontal ray', icon: svg('<path d="M6 12h16"/><circle cx="6" cy="12" r="1.6" fill="currentColor"/>') },
  { overlay: 'verticalStraightLine', label: 'Vertical line', shortcut: 'KeyV', icon: svg('<path d="M12 2v20"/>') },
  { overlay: 'parallelStraightLine', label: 'Parallel channel', icon: svg('<path d="M3 16 17 4M7 20 21 8"/>') },
  { overlay: 'rectangle', label: 'Rectangle', shortcut: 'KeyB', icon: svg('<rect x="4" y="6" width="16" height="12" rx="1"/>') },
  { overlay: 'fibRetracement', label: 'Fibonacci retracement', shortcut: 'KeyF', icon: svg('<path d="M3 5h18M3 10h18M3 14h18M3 19h18" stroke-dasharray="2 2"/><path d="M5 19 19 5"/>') },
  { overlay: 'priceRange', label: 'Price range', shortcut: 'KeyP', icon: svg('<path d="M12 4v16M8 8l4-4 4 4M8 16l4 4 4-4"/><path d="M4 4h16M4 20h16" opacity=".5"/>') },
  { overlay: 'textNote', label: 'Text note', shortcut: 'KeyN', icon: svg('<path d="M6 6h12M12 6v13M9 19h6"/>') },
  { overlay: 'priceLine', label: 'Price label', icon: svg('<path d="M3 14h12"/><path d="M15 10h6v8h-6z"/>') },
];

const ACCENT = '#2f80ed';

const FIB_LEVELS: Array<[number, string]> = [
  [0, 'rgb(138, 146, 158)'],
  [0.236, 'rgb(242, 54, 69)'],
  [0.382, 'rgb(255, 152, 0)'],
  [0.5, 'rgb(76, 175, 80)'],
  [0.618, 'rgb(8, 153, 129)'],
  [0.786, 'rgb(47, 128, 237)'],
  [1, 'rgb(138, 146, 158)'],
];

const PERIOD_MS: Record<string, number> = {
  second: 1000,
  minute: 60_000,
  hour: 3_600_000,
  day: 86_400_000,
  week: 604_800_000,
};

/** Bars between two timestamps for the chart's current period (data indexes are unreliable off-screen). */
function barsBetween(a: number | undefined, b: number | undefined, period: { type: string; span: number } | null): number {
  if (a === undefined || b === undefined || !period) return 0;
  const unit = PERIOD_MS[period.type];
  if (!unit) return 0;
  return Math.round((b - a) / (unit * period.span));
}

let registered = false;

/** Registers drawing overlays that the chart engine does not ship. Safe to call more than once. */
export function registerCustomOverlays(): void {
  if (registered) return;
  registered = true;

  registerOverlay<{ side: string; price: number; quantity: number }>({
    name: 'quantlabFill', totalStep: 2, needDefaultPointFigure: false,
    needDefaultXAxisFigure: false, needDefaultYAxisFigure: false,
    createPointFigures: ({ coordinates, overlay }): OverlayFigure[] => {
      const p = coordinates[0], data = overlay.extendData;
      if (!p || !data) return [];
      const buy = data.side === 'BUY';
      const color = buy ? '#2962ff' : '#e91e63';
      const labelY = p.y + (buy ? 30 : -30);
      return [
        { type: 'circle', ignoreEvent: true, attrs: { x: p.x, y: p.y, r: 4 }, styles: { style: 'fill', color } },
        { type: 'line', ignoreEvent: true, attrs: { coordinates: [{ x: p.x, y: p.y }, { x: p.x, y: labelY }] }, styles: { color, size: 1 } },
        { type: 'text', ignoreEvent: true, attrs: { x: p.x, y: labelY, text: `${buy ? '▲ BUY' : '▼ SELL'} ${data.price.toFixed(2)}`, align: 'center', baseline: 'middle' },
          styles: { color: '#fff', size: 11, backgroundColor: color, borderRadius: 3, paddingLeft: 5, paddingRight: 5, paddingTop: 3, paddingBottom: 3 } },
      ];
    },
  });

  registerOverlay<QuantLabPatternExtendData>({
    name: 'quantlabPattern',
    totalStep: 2,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ coordinates, overlay }): OverlayFigure[] => {
      const data = overlay.extendData;
      if (!data || coordinates.length < 2) return [];
      const [topLeft, bottomRight] = coordinates;
      const left = Math.min(topLeft.x, bottomRight.x);
      const top = Math.min(topLeft.y, bottomRight.y);
      const width = Math.max(2, Math.abs(bottomRight.x - topLeft.x));
      const height = Math.max(2, Math.abs(bottomRight.y - topLeft.y));
      const accent = data.patternType === 'candle' ? '#ff9800' : data.patternType === 'channel' ? '#00b8d4' : '#7c4dff';
      const fill = data.patternType === 'candle' ? 'rgba(255, 152, 0, 0.14)' : data.patternType === 'channel' ? 'rgba(0, 184, 212, 0.12)' : 'rgba(124, 77, 255, 0.12)';

      const figures: OverlayFigure[] = [
        {
          type: 'rect',
          ignoreEvent: true,
          attrs: { x: left, y: top, width, height },
          styles: { style: 'stroke_fill', color: fill, borderColor: accent, borderSize: 1 },
        },
        {
          type: 'text',
          ignoreEvent: true,
          attrs: { x: left + 4, y: top - 6, text: data.badgeText, align: 'left', baseline: 'bottom' },
          styles: {
            color: '#ffffff',
            size: 11,
            backgroundColor: accent,
            borderRadius: 3,
            paddingLeft: 5,
            paddingRight: 5,
            paddingTop: 2,
            paddingBottom: 2,
          },
        },
      ];

      let cursor = 2;
      const polyCoords = coordinates.slice(cursor, cursor + data.polylineCount);
      cursor += data.polylineCount;
      if (polyCoords.length >= 2) {
        figures.push({
          type: 'line',
          ignoreEvent: true,
          attrs: { coordinates: polyCoords },
          styles: { color: accent, size: 2 },
        });
      }
      polyCoords.forEach((pt, i) => {
        figures.push({
          type: 'circle',
          ignoreEvent: true,
          attrs: { x: pt.x, y: pt.y, r: 3.5 },
          styles: { style: 'fill', color: accent },
        });
        const label = data.landmarkLabels[i];
        if (label) {
          figures.push({
            type: 'text',
            ignoreEvent: true,
            attrs: { x: pt.x, y: pt.y - 8, text: label, align: 'center', baseline: 'bottom' },
            styles: { color: accent, size: 10, backgroundColor: 'transparent', paddingLeft: 0, paddingRight: 0, paddingTop: 0, paddingBottom: 0, borderSize: 0 },
          });
        }
      });

      for (const guide of data.guides) {
        const gCoords = coordinates.slice(cursor, cursor + guide.count);
        cursor += guide.count;
        if (gCoords.length >= 2) {
          figures.push({
            type: 'line',
            ignoreEvent: true,
            attrs: { coordinates: gCoords },
            styles: { style: 'dashed', color: '#ffd600', size: 1.5 },
          });
        } else if (gCoords.length === 1) {
          figures.push({
            type: 'circle',
            ignoreEvent: true,
            attrs: { x: gCoords[0].x, y: gCoords[0].y + 8, r: 4 },
            styles: { style: 'fill', color: '#ffd600' },
          });
        }
      }

      return figures;
    },
  });

  registerOverlay<QuantLabForecastExtendData>({
    name: 'quantlabForecast',
    totalStep: 2,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ coordinates, overlay, bounding, chart }): OverlayFigure[] => {
      const data = overlay.extendData;
      if (!data || coordinates.length < 2 || !data.candles.length) return [];
      const [prevPt, lastPt] = coordinates;
      const barSpacing = Math.max(4, lastPt.x - prevPt.x);
      const bodyWidth = Math.max(2, Math.min(barSpacing * 0.62, 10));

      const toY = (value: number): number | null => {
        const px = chart.convertToPixel({ value }, { paneId: 'candle_pane' }) as { y?: number } | Array<{ y?: number }>;
        const y = Array.isArray(px) ? px[0]?.y : px?.y;
        return typeof y === 'number' && Number.isFinite(y) ? y : null;
      };

      const figures: OverlayFigure[] = [
        // Subtle gray right-side zone so left = real candles (black), right = forecast zone (gray)
        {
          type: 'rect',
          ignoreEvent: true,
          attrs: {
            x: lastPt.x,
            y: 0,
            width: Math.max(0, bounding.width - lastPt.x),
            height: bounding.height,
          },
          styles: { style: 'fill', color: 'rgba(130, 145, 165, 0.14)' },
        },
        // Vertical origin line separating past (left) from Kronos forecast (right)
        {
          type: 'line',
          ignoreEvent: true,
          attrs: {
            coordinates: [
              { x: lastPt.x, y: 0 },
              { x: lastPt.x, y: bounding.height },
            ],
          },
          styles: { style: 'dashed', color: 'rgba(0, 229, 255, 0.85)', size: 1.5 },
        },
        {
          type: 'text',
          ignoreEvent: true,
          attrs: { x: lastPt.x + 6, y: 12, text: data.originLabel || '예측 기준 ▶', align: 'left', baseline: 'top' },
          styles: {
            color: '#ffffff',
            size: 11,
            backgroundColor: 'rgba(0, 131, 143, 0.9)',
            borderRadius: 3,
            paddingLeft: 6,
            paddingRight: 6,
            paddingTop: 2,
            paddingBottom: 2,
          },
        },
      ];
      const upperBand: Array<{ x: number; y: number }> = [{ x: lastPt.x, y: lastPt.y }];
      const lowerBand: Array<{ x: number; y: number }> = [{ x: lastPt.x, y: lastPt.y }];
      const medianLine: Array<{ x: number; y: number }> = [{ x: lastPt.x, y: lastPt.y }];

      data.bands.forEach((b, i) => {
        const x = lastPt.x + (i + 1) * barSpacing;
        const y90 = toY(b.p90);
        const y50 = toY(b.p50);
        const y10 = toY(b.p10);
        if (y90 !== null) upperBand.push({ x, y: y90 });
        if (y50 !== null) medianLine.push({ x, y: y50 });
        if (y10 !== null) lowerBand.push({ x, y: y10 });
      });

      if (upperBand.length >= 2 && lowerBand.length >= 2) {
        figures.push({
          type: 'polygon',
          ignoreEvent: true,
          attrs: { coordinates: [...upperBand, ...lowerBand.reverse()] },
          styles: { style: 'fill', color: 'rgba(0, 184, 212, 0.14)' },
        });
      }

      data.candles.forEach((c, i) => {
        const x = lastPt.x + (i + 1) * barSpacing;
        const yO = toY(c.open);
        const yH = toY(c.high);
        const yL = toY(c.low);
        const yC = toY(c.close);
        if (yO === null || yH === null || yL === null || yC === null) return;
        const up = c.close >= c.open;
        const color = up ? 'rgba(34, 171, 148, 0.65)' : 'rgba(242, 54, 69, 0.65)';
        figures.push({
          type: 'line',
          ignoreEvent: true,
          attrs: { coordinates: [{ x, y: yH }, { x, y: yL }] },
          styles: { color, size: 1 },
        });
        const top = Math.min(yO, yC);
        const height = Math.max(1.5, Math.abs(yC - yO));
        figures.push({
          type: 'rect',
          ignoreEvent: true,
          attrs: { x: x - bodyWidth / 2, y: top, width: bodyWidth, height },
          styles: { style: 'stroke_fill', color: up ? 'rgba(34, 171, 148, 0.35)' : 'rgba(242, 54, 69, 0.35)', borderColor: color, borderSize: 1 },
        });
      });

      if (medianLine.length >= 2) {
        figures.push({
          type: 'line',
          ignoreEvent: true,
          attrs: { coordinates: medianLine },
          styles: { style: 'dashed', color: '#00e5ff', size: 1.8 },
        });
        const tip = medianLine[medianLine.length - 1];
        figures.push({
          type: 'text',
          ignoreEvent: true,
          attrs: { x: tip.x + 6, y: tip.y, text: data.badgeText, align: 'left', baseline: 'middle' },
          styles: {
            color: '#ffffff',
            size: 11,
            backgroundColor: '#00838f',
            borderRadius: 3,
            paddingLeft: 6,
            paddingRight: 6,
            paddingTop: 3,
            paddingBottom: 3,
          },
        });
      }

      return figures;
    },
  });

  registerOverlay({
    name: 'rectangle',
    totalStep: 3,
    needDefaultPointFigure: true,
    needDefaultXAxisFigure: true,
    needDefaultYAxisFigure: true,
    createPointFigures: ({ coordinates }): OverlayFigure[] => {
      if (coordinates.length < 2) return [];
      const [a, b] = coordinates;
      return [
        {
          type: 'rect',
          attrs: { x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), width: Math.abs(b.x - a.x), height: Math.abs(b.y - a.y) },
          styles: { style: 'stroke_fill', color: 'rgba(47, 128, 237, 0.14)', borderColor: ACCENT, borderSize: 1 },
        },
      ];
    },
  });

  registerOverlay({
    name: 'fibRetracement',
    totalStep: 3,
    needDefaultPointFigure: true,
    needDefaultXAxisFigure: true,
    needDefaultYAxisFigure: true,
    createPointFigures: ({ coordinates, overlay, bounding, chart }): OverlayFigure[] => {
      if (coordinates.length < 2) return [];
      const [a, b] = coordinates;
      const v1 = overlay.points[0]?.value;
      const v2 = overlay.points[1]?.value;
      if (v1 === undefined || v2 === undefined) return [];
      const precision = chart.getSymbol()?.pricePrecision ?? 2;
      const startX = Math.min(a.x, b.x);
      const figures: OverlayFigure[] = [
        { type: 'line', attrs: { coordinates: [a, b] }, styles: { style: 'dashed', color: 'rgba(138, 146, 158, 0.7)' } },
      ];
      FIB_LEVELS.forEach(([level, color], i) => {
        // Level 0 sits at the second point (the move's end), level 1 at the first.
        const y = b.y + (a.y - b.y) * level;
        const value = v2 + (v1 - v2) * level;
        const next = FIB_LEVELS[i + 1];
        if (next) {
          const y2 = b.y + (a.y - b.y) * next[0];
          figures.push({
            type: 'rect',
            ignoreEvent: true,
            attrs: { x: startX, y: Math.min(y, y2), width: Math.max(0, bounding.width - startX), height: Math.abs(y2 - y) },
            styles: { style: 'fill', color: color.replace('rgb(', 'rgba(').replace(')', ', 0.06)') },
          });
        }
        figures.push({
          type: 'line',
          attrs: { coordinates: [{ x: startX, y }, { x: bounding.width, y }] },
          styles: { color, size: 1 },
        });
        figures.push({
          type: 'text',
          ignoreEvent: true,
          attrs: { x: startX + 4, y: y - 2, text: `${level} (${value.toFixed(precision)})`, align: 'left', baseline: 'bottom' },
          styles: { color, size: 11, backgroundColor: 'transparent', paddingLeft: 0, paddingRight: 0, paddingTop: 0, paddingBottom: 0, borderSize: 0 },
        });
      });
      return figures;
    },
  });

  registerOverlay<{ text?: string }>({
    name: 'textNote',
    totalStep: 2,
    needDefaultPointFigure: false,
    createPointFigures: ({ coordinates, overlay }): OverlayFigure[] => {
      if (coordinates.length < 1) return [];
      const text = overlay.extendData?.text || 'Note';
      const { x, y } = coordinates[0];
      return [
        {
          type: 'text',
          attrs: { x, y, text, align: 'left', baseline: 'middle' },
          styles: {
            color: '#ffffff',
            size: 13,
            backgroundColor: ACCENT,
            borderRadius: 4,
            paddingLeft: 8,
            paddingRight: 8,
            paddingTop: 5,
            paddingBottom: 5,
          },
        },
      ];
    },
  });

  registerOverlay({
    name: 'priceRange',
    totalStep: 3,
    needDefaultPointFigure: true,
    needDefaultXAxisFigure: true,
    needDefaultYAxisFigure: true,
    createPointFigures: ({ coordinates, overlay, chart }): OverlayFigure[] => {
      if (coordinates.length < 2) return [];
      const [a, b] = coordinates;
      const [p1, p2] = overlay.points;
      const v1 = p1?.value;
      const v2 = p2?.value;
      if (v1 === undefined || v2 === undefined) return [];
      const diff = v2 - v1;
      const pct = v1 !== 0 ? (diff / v1) * 100 : 0;
      const bars = barsBetween(p1.timestamp, p2.timestamp, chart.getPeriod());
      const up = diff >= 0;
      const color = up ? '34, 171, 148' : '242, 54, 69';
      const precision = chart.getSymbol()?.pricePrecision ?? 2;
      const left = Math.min(a.x, b.x);
      const right = Math.max(a.x, b.x);
      const midX = (left + right) / 2;
      const sign = up ? '+' : '';
      const label = `${sign}${diff.toFixed(precision)} (${sign}${pct.toFixed(2)}%)  ${Math.abs(bars)} bars`;
      const arrowY = b.y;
      const dir = b.y < a.y ? 1 : -1;
      return [
        {
          type: 'rect',
          attrs: { x: left, y: Math.min(a.y, b.y), width: Math.max(1, right - left), height: Math.abs(b.y - a.y) },
          styles: { style: 'fill', color: `rgba(${color}, 0.16)` },
        },
        {
          type: 'line',
          attrs: { coordinates: [{ x: midX, y: a.y }, { x: midX, y: b.y }] },
          styles: { color: `rgb(${color})`, size: 1 },
        },
        {
          type: 'polygon',
          attrs: {
            coordinates: [
              { x: midX, y: arrowY },
              { x: midX - 5, y: arrowY + 7 * dir },
              { x: midX + 5, y: arrowY + 7 * dir },
            ],
          },
          styles: { style: 'fill', color: `rgb(${color})` },
        },
        {
          type: 'text',
          ignoreEvent: true,
          attrs: { x: midX, y: b.y - 8 * dir, text: label, align: 'center', baseline: dir === 1 ? 'bottom' : 'top' },
          styles: {
            color: '#ffffff',
            size: 12,
            backgroundColor: `rgb(${color})`,
            borderRadius: 3,
            paddingLeft: 6,
            paddingRight: 6,
            paddingTop: 3,
            paddingBottom: 3,
          },
        },
      ];
    },
  });
}
