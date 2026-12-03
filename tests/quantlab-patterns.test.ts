import { describe, expect, it } from 'vitest';
import { patternOverlays, QUANTLAB_PATTERN_GROUP, type DetectedPattern } from '../src/chart/quantlabPatterns';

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
