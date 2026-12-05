import { describe, expect, it } from 'vitest';
import {
  buildTimeStamps,
  detectExecutionProviders,
  KronosWebPredictor,
  prepareKronos6ch,
  sampleTopP,
  type KronosOnnxManifest,
  type OrtLike,
  type OrtTensorLike,
} from '../src/ai/kronosWeb';

describe('kronosWeb runtime', () => {
  it('prefers WebGPU for FP models, uses WASM for INT8 models, and falls back to WASM without GPU', async () => {
    const mockGpu = { gpu: { requestAdapter: async () => ({ name: 'mock-gpu' }) } };
    const withGpu = await detectExecutionProviders(mockGpu);
    expect(withGpu).toEqual(['webgpu', 'wasm']);

    const int8WithGpu = await detectExecutionProviders(mockGpu, { quantizedInt8: true });
    expect(int8WithGpu).toEqual(['wasm']);

    const noAdapter = await detectExecutionProviders({ gpu: { requestAdapter: async () => null } });
    expect(noAdapter).toEqual(['wasm']);

    const noGpu = await detectExecutionProviders({});
    expect(noGpu).toEqual(['wasm']);
  });

  it('normalizes 6-channel OHLCV+Amount strictly within the window and clips to [-5, 5]', () => {
    const candles = Array.from({ length: 20 }, (_, i) => ({
      time: (i + 1) * 300_000,
      open: 100 + i,
      high: 101 + i,
      low: 99 + i,
      close: 100.5 + i,
      volume: 10 + i,
    }));
    const { norm, mean, std } = prepareKronos6ch(candles);
    expect(norm.length).toBe(20 * 6);
    expect(mean[3]).toBeCloseTo(110, 4);
    expect(std[3]).toBeGreaterThan(0);
    for (const v of norm) {
      expect(Number.isFinite(v)).toBe(true);
      expect(v).toBeGreaterThanOrEqual(-5);
      expect(v).toBeLessThanOrEqual(5);
    }
    const stamps = buildTimeStamps([Date.UTC(2026, 11, 5, 6, 30)]);
    expect([...stamps]).toEqual([30, 6, 5, 5, 12]); // Saturday -> pyWeekday=5, Dec -> 12
  });

  it('samples deterministically with sampleTopP and runs full KV-Cache prefill + step loop', async () => {
    const picked = sampleTopP([0.1, 10.0, 0.2, 0.1], 0, 4, 0.5, 0.9, () => 0.2);
    expect(picked).toBe(1);

    const manifest: KronosOnnxManifest = {
      model_key: 'mini',
      model_id: 'NeoQuasar/Kronos-mini',
      tokenizer_id: 'NeoQuasar/Kronos-Tokenizer-2k',
      max_context: 2048,
      n_layers: 2,
      n_heads: 2,
      d_model: 8,
      head_dim: 4,
      s1_vocab_size: 4,
      s2_vocab_size: 4,
      kv_cache: true,
      files: {
        tokenizer_encode: { active_file: 'enc.onnx', active_mb: 0.5, sha256: 'a' },
        kronos_decode_s1_kv: { active_file: 's1.onnx', active_mb: 2.0, sha256: 'b' },
        kronos_decode_s2: { active_file: 's2.onnx', active_mb: 0.5, sha256: 'c' },
        tokenizer_decode: { active_file: 'dec.onnx', active_mb: 0.5, sha256: 'd' },
      },
    };

    const s1CallLens: number[] = [];
    const pastLens: number[] = [];
    const decCallLens: number[] = [];

    class MockTensor implements OrtTensorLike {
      constructor(
        readonly type: string,
        readonly data: Float32Array | BigInt64Array,
        readonly dims: readonly number[],
      ) {}
    }

    let sessionIdx = 0;
    const mockOrt: OrtLike = {
      Tensor: MockTensor,
      InferenceSession: {
        create: async () => {
          const which = sessionIdx++;
          return {
            run: async (feeds): Promise<Record<string, OrtTensorLike>> => {
              if (which === 0) {
                const seq = feeds.x_norm.dims[1];
                return {
                  s1_ids: new MockTensor('int64', new BigInt64Array(seq), [1, seq]),
                  s2_ids: new MockTensor('int64', new BigInt64Array(seq), [1, seq]),
                };
              }
              if (which === 1) {
                const qLen = feeds.s1_ids.dims[1];
                const pLen = feeds.past_k.dims[3];
                s1CallLens.push(qLen);
                pastLens.push(pLen);
                const total = pLen + qLen;
                return {
                  s1_logits: new MockTensor('float32', new Float32Array(qLen * 4).fill(1), [1, qLen, 4]),
                  context_last: new MockTensor('float32', new Float32Array(8), [1, 1, 8]),
                  present_k: new MockTensor('float32', new Float32Array(2 * 1 * 2 * total * 4), [2, 1, 2, total, 4]),
                  present_v: new MockTensor('float32', new Float32Array(2 * 1 * 2 * total * 4), [2, 1, 2, total, 4]),
                };
              }
              if (which === 2) {
                return { s2_logits: new MockTensor('float32', new Float32Array(4).fill(1), [1, 1, 4]) };
              }
              const decLen = feeds.s1_ids.dims[1];
              decCallLens.push(decLen);
              return { x_norm: new MockTensor('float32', new Float32Array(decLen * 6).fill(0.2), [1, decLen, 6]) };
            },
          };
        },
      },
    };

    const mockFetch = (async (url: string) => {
      if (url.endsWith('manifest.json')) {
        return { ok: true, status: 200, json: async () => manifest } as Response;
      }
      return { ok: true, status: 200, arrayBuffer: async () => new ArrayBuffer(8), clone: () => ({ ok: true }) } as unknown as Response;
    }) as typeof fetch;

    const predictor = await KronosWebPredictor.load('https://example.local/kronos-mini', mockOrt, {
      fetcher: mockFetch,
      providers: ['webgpu', 'wasm'],
    });
    const candles = Array.from({ length: 20 }, (_, i) => ({
      time: (i + 1) * 300_000,
      open: 100 + i * 0.2,
      high: 101 + i * 0.2,
      low: 99 + i * 0.2,
      close: 100.5 + i * 0.2,
      volume: 10,
    }));
    const res = await predictor.forecast(candles, 4, { rng: () => 0.1 });

    // Verify 1 prefill (qLen=20, pastLen=0) followed by 3 KV-Cache 1-step decodes (qLen=1, pastLen=20,21,22)
    expect(s1CallLens).toEqual([20, 1, 1, 1]);
    expect(pastLens).toEqual([0, 20, 21, 22]);
    // Verify tokenizer_decode receives full context (20 hist + 4 gen = 24)
    expect(decCallLens).toEqual([24]);
    expect(res.device).toBe('webgpu');
    expect(res.candles).toHaveLength(4);
    expect(res.bands).toHaveLength(4);
  });
});
