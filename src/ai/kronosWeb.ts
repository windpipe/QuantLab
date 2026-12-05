/**
 * Browser-side Kronos ONNX runtime with WebGPU-first + WASM fallback,
 * Cache API binary persistence, and O(1)-per-step KV-Cache autoregressive decoding.
 *
 * Compatible with `onnxruntime-web` (pass `ort` or load lazily via dynamic import)
 * and outputs `KronosForecastResult` directly consumable by `quantlabForecast` overlays.
 */
import type { ForecastBand, ForecastCandle, KronosForecastResult } from '../chart/quantlabForecast';

export interface OrtTensorLike {
  readonly dims: readonly number[];
  readonly data: Float32Array | BigInt64Array | Int32Array | number[];
}

export interface OrtSessionLike {
  run(feeds: Record<string, OrtTensorLike>): Promise<Record<string, OrtTensorLike>>;
}

export interface OrtLike {
  Tensor: new (type: string, data: Float32Array | BigInt64Array, dims: readonly number[]) => OrtTensorLike;
  InferenceSession: {
    create(buffer: ArrayBuffer, options?: { executionProviders?: string[] }): Promise<OrtSessionLike>;
  };
}

export interface KronosOnnxManifest {
  model_key: string;
  model_id: string;
  tokenizer_id: string;
  max_context: number;
  n_layers: number;
  n_heads: number;
  d_model: number;
  head_dim: number;
  s1_vocab_size: number;
  s2_vocab_size: number;
  kv_cache: boolean;
  files: Record<string, { active_file: string; active_mb: number; sha256: string }>;
}

export interface RawCandleInput {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

const CACHE_NAME = 'quantlab-kronos-onnx-v1';

/** Detect WebGPU availability and return execution providers in priority order: ['webgpu', 'wasm'] or ['wasm']. */
export async function detectExecutionProviders(
  nav: { gpu?: { requestAdapter?: () => Promise<unknown | null> } } | undefined = typeof navigator !== 'undefined' ? (navigator as unknown as { gpu?: { requestAdapter?: () => Promise<unknown | null> } }) : undefined,
): Promise<Array<'webgpu' | 'wasm'>> {
  try {
    if (nav?.gpu?.requestAdapter) {
      const adapter = await nav.gpu.requestAdapter();
      if (adapter) return ['webgpu', 'wasm'];
    }
  } catch {
    // Fall back cleanly to WASM
  }
  return ['wasm'];
}

/** Fetch an ONNX binary with browser Cache API persistence so models download only once. */
export async function fetchCachedModelBuffer(url: string, fetcher: typeof fetch = fetch): Promise<ArrayBuffer> {
  if (typeof caches !== 'undefined') {
    try {
      const cache = await caches.open(CACHE_NAME);
      const cached = await cache.match(url);
      if (cached && cached.ok) return cached.arrayBuffer();
      const fresh = await fetcher(url);
      if (!fresh.ok) throw new Error(`Failed to fetch ONNX asset ${url} (HTTP ${fresh.status})`);
      await cache.put(url, fresh.clone());
      return fresh.arrayBuffer();
    } catch {
      // Fallback to direct fetch if Cache API is unavailable (e.g. private browsing or Node test)
    }
  }
  const response = await fetcher(url);
  if (!response.ok) throw new Error(`Failed to fetch ONNX asset ${url} (HTTP ${response.status})`);
  return response.arrayBuffer();
}

/** Window-internal 6-channel [O,H,L,C,V,Amount] normalization clipped to [-5, 5] (zero lookahead). */
export function prepareKronos6ch(candles: readonly RawCandleInput[], clip = 5.0): {
  norm: Float32Array;
  mean: Float64Array;
  std: Float64Array;
} {
  const n = candles.length;
  const raw = new Float64Array(n * 6);
  for (let i = 0; i < n; i++) {
    const c = candles[i];
    const v = Math.max(0, c.volume ?? 0);
    const amt = v * ((c.open + c.high + c.low + c.close) / 4);
    raw[i * 6 + 0] = c.open;
    raw[i * 6 + 1] = c.high;
    raw[i * 6 + 2] = c.low;
    raw[i * 6 + 3] = c.close;
    raw[i * 6 + 4] = v;
    raw[i * 6 + 5] = amt;
  }

  const mean = new Float64Array(6);
  const std = new Float64Array(6);
  for (let col = 0; col < 6; col++) {
    let sum = 0;
    for (let i = 0; i < n; i++) sum += raw[i * 6 + col];
    mean[col] = sum / n;
    let sq = 0;
    for (let i = 0; i < n; i++) {
      const d = raw[i * 6 + col] - mean[col];
      sq += d * d;
    }
    std[col] = Math.sqrt(sq / n);
  }

  const norm = new Float32Array(n * 6);
  for (let i = 0; i < n; i++) {
    for (let col = 0; col < 6; col++) {
      const val = (raw[i * 6 + col] - mean[col]) / (std[col] + 1e-5);
      norm[i * 6 + col] = Math.max(-clip, Math.min(clip, val));
    }
  }
  return { norm, mean, std };
}

/** Build Kronos 5-feature UTC timestamp matrix [minute, hour, weekday, day, month]. */
export function buildTimeStamps(timesMs: readonly number[]): Float32Array {
  const out = new Float32Array(timesMs.length * 5);
  for (let i = 0; i < timesMs.length; i++) {
    const d = new Date(timesMs[i]);
    const jsDay = d.getUTCDay();
    const pyWeekday = (jsDay + 6) % 7; // Monday=0 .. Sunday=6
    out[i * 5 + 0] = d.getUTCMinutes();
    out[i * 5 + 1] = d.getUTCHours();
    out[i * 5 + 2] = pyWeekday;
    out[i * 5 + 3] = d.getUTCDate();
    out[i * 5 + 4] = d.getUTCMonth() + 1;
  }
  return out;
}

/** Top-p (nucleus) sampling from a 1D logits slice. */
export function sampleTopP(
  logits: ArrayLike<number>,
  offset: number,
  vocabSize: number,
  temperature = 1.0,
  topP = 0.9,
  rng: () => number = Math.random,
): number {
  const invT = 1.0 / Math.max(temperature, 1e-4);
  let maxLogit = -Infinity;
  for (let i = 0; i < vocabSize; i++) {
    const v = logits[offset + i] * invT;
    if (v > maxLogit) maxLogit = v;
  }
  const items: Array<{ id: number; prob: number }> = new Array(vocabSize);
  let sum = 0;
  for (let i = 0; i < vocabSize; i++) {
    const p = Math.exp(logits[offset + i] * invT - maxLogit);
    items[i] = { id: i, prob: p };
    sum += p;
  }
  for (let i = 0; i < vocabSize; i++) items[i].prob /= sum;
  items.sort((a, b) => b.prob - a.prob);

  let cum = 0;
  let cutoff = items.length;
  for (let i = 0; i < items.length; i++) {
    cum += items[i].prob;
    if (cum >= topP) {
      cutoff = i + 1;
      break;
    }
  }
  let keptSum = 0;
  for (let i = 0; i < cutoff; i++) keptSum += items[i].prob;
  const r = rng() * keptSum;
  let acc = 0;
  for (let i = 0; i < cutoff; i++) {
    acc += items[i].prob;
    if (r <= acc) return items[i].id;
  }
  return items[0].id;
}

export class KronosWebPredictor {
  private constructor(
    private readonly ort: OrtLike,
    readonly manifest: KronosOnnxManifest,
    readonly providers: readonly string[],
    private readonly encSession: OrtSessionLike,
    private readonly s1KvSession: OrtSessionLike,
    private readonly s2Session: OrtSessionLike,
    private readonly decSession: OrtSessionLike,
  ) {}

  static async load(
    baseUrl: string,
    ort: OrtLike,
    options: { fetcher?: typeof fetch; providers?: Array<'webgpu' | 'wasm'> } = {},
  ): Promise<KronosWebPredictor> {
    const fetcher = options.fetcher ?? fetch;
    const base = baseUrl.replace(/\/$/, '');
    const manifestRes = await fetcher(`${base}/manifest.json`);
    if (!manifestRes.ok) throw new Error(`Failed to load Kronos ONNX manifest (${manifestRes.status})`);
    const manifest = (await manifestRes.json()) as KronosOnnxManifest;
    const providers = options.providers ?? (await detectExecutionProviders());

    const loadSession = async (name: string) => {
      const file = manifest.files[name]?.active_file;
      if (!file) throw new Error(`Missing ONNX entry '${name}' in manifest`);
      const buf = await fetchCachedModelBuffer(`${base}/${file}`, fetcher);
      return ort.InferenceSession.create(buf, { executionProviders: [...providers] });
    };

    const [encSession, s1KvSession, s2Session, decSession] = await Promise.all([
      loadSession('tokenizer_encode'),
      loadSession('kronos_decode_s1_kv'),
      loadSession('kronos_decode_s2'),
      loadSession('tokenizer_decode'),
    ]);
    return new KronosWebPredictor(ort, manifest, providers, encSession, s1KvSession, s2Session, decSession);
  }

  /** Run KV-Cache autoregressive K-line forecast directly in the browser (WebGPU / WASM). */
  async forecast(
    candles: readonly RawCandleInput[],
    predLen = 24,
    options: { temperature?: number; topP?: number; rng?: () => number } = {},
  ): Promise<KronosForecastResult> {
    if (candles.length < 16) throw new Error('KronosWebPredictor requires at least 16 candles');
    const t0 = performance.now();
    const temp = options.temperature ?? 1.0;
    const topP = options.topP ?? 0.9;
    const rng = options.rng ?? Math.random;

    const sliced = candles.slice(-this.manifest.max_context);
    const seqLen = sliced.length;
    const stepMs = sliced[seqLen - 1].time - sliced[seqLen - 2].time;
    const { norm, mean, std } = prepareKronos6ch(sliced);

    // 1. Tokenize historical window
    const xTensor = new this.ort.Tensor('float32', norm, [1, seqLen, 6]);
    const tokOut = await this.encSession.run({ x_norm: xTensor });
    const histS1 = tokOut.s1_ids.data as BigInt64Array;
    const histS2 = tokOut.s2_ids.data as BigInt64Array;

    // 2. Prefill KV-Cache with full historical tokens (past_len = 0)
    const { n_layers, n_heads, head_dim, s1_vocab_size, s2_vocab_size } = this.manifest;
    let pastK: OrtTensorLike = new this.ort.Tensor('float32', new Float32Array(0), [n_layers, 1, n_heads, 0, head_dim]);
    let pastV: OrtTensorLike = new this.ort.Tensor('float32', new Float32Array(0), [n_layers, 1, n_heads, 0, head_dim]);

    const histTimes = sliced.map((c) => c.time);
    const histStamp = new this.ort.Tensor('float32', buildTimeStamps(histTimes), [1, seqLen, 5]);
    const prefillOut = await this.s1KvSession.run({
      s1_ids: new this.ort.Tensor('int64', BigInt64Array.from(histS1), [1, seqLen]),
      s2_ids: new this.ort.Tensor('int64', BigInt64Array.from(histS2), [1, seqLen]),
      stamp: histStamp,
      past_k: pastK,
      past_v: pastV,
    });
    pastK = prefillOut.present_k;
    pastV = prefillOut.present_v;
    let curS1Logits = prefillOut.s1_logits.data as Float32Array;
    let curContext = prefillOut.context_last;

    // 3. O(1)-per-step KV-Cache autoregressive decode loop
    const genS1 = new BigInt64Array(predLen);
    const genS2 = new BigInt64Array(predLen);
    const futureTimes: number[] = [];

    for (let step = 0; step < predLen; step++) {
      const fTime = histTimes[seqLen - 1] + (step + 1) * stepMs;
      futureTimes.push(fTime);

      const lastOffset = curS1Logits.length - s1_vocab_size;
      const nextS1 = sampleTopP(curS1Logits, lastOffset, s1_vocab_size, temp, topP, rng);
      const s1NextTensor = new this.ort.Tensor('int64', BigInt64Array.from([BigInt(nextS1)]), [1, 1]);
      const s2Out = await this.s2Session.run({ context_last: curContext, s1_next: s1NextTensor });
      const s2Logits = s2Out.s2_logits.data as Float32Array;
      const nextS2 = sampleTopP(s2Logits, 0, s2_vocab_size, temp, topP, rng);

      genS1[step] = BigInt(nextS1);
      genS2[step] = BigInt(nextS2);

      if (step + 1 < predLen) {
        const stepOut = await this.s1KvSession.run({
          s1_ids: s1NextTensor,
          s2_ids: new this.ort.Tensor('int64', BigInt64Array.from([BigInt(nextS2)]), [1, 1]),
          stamp: new this.ort.Tensor('float32', buildTimeStamps([fTime]), [1, 1, 5]),
          past_k: pastK,
          past_v: pastV,
        });
        pastK = stepOut.present_k;
        pastV = stepOut.present_v;
        curS1Logits = stepOut.s1_logits.data as Float32Array;
        curContext = stepOut.context_last;
      }
    }

    // 4. Decode generated tokens back to OHLCV and inverse-normalize
    const decOut = await this.decSession.run({
      s1_ids: new this.ort.Tensor('int64', genS1, [1, predLen]),
      s2_ids: new this.ort.Tensor('int64', genS2, [1, predLen]),
    });
    const decoded = decOut.x_norm.data as Float32Array;

    const forecastCandles: ForecastCandle[] = [];
    const bands: ForecastBand[] = [];
    for (let k = 0; k < predLen; k++) {
      const o = decoded[k * 6 + 0] * (std[0] + 1e-5) + mean[0];
      const h = decoded[k * 6 + 1] * (std[1] + 1e-5) + mean[1];
      const l = decoded[k * 6 + 2] * (std[2] + 1e-5) + mean[2];
      const c = decoded[k * 6 + 3] * (std[3] + 1e-5) + mean[3];
      const v = Math.max(0, decoded[k * 6 + 4] * (std[4] + 1e-5) + mean[4]);
      const hi = Math.max(h, o, c);
      const lo = Math.min(l, o, c);
      forecastCandles.push({ time: futureTimes[k], open: o, high: hi, low: lo, close: c, volume: v });
      bands.push({ time: futureTimes[k], p10: lo, p50: c, p90: hi });
    }

    const lastClose = sliced[seqLen - 1].close;
    const endClose = forecastCandles[predLen - 1].close;
    const expectedChangePct = ((endClose / lastClose) - 1) * 100;

    return {
      model_key: this.manifest.model_key,
      model_id: this.manifest.model_id,
      device: this.providers[0] ?? 'wasm',
      context_bars: seqLen,
      pred_len: predLen,
      sample_count: 1,
      step_ms: stepMs,
      anchor_times: [sliced[seqLen - 2].time, sliced[seqLen - 1].time],
      anchor_closes: [sliced[seqLen - 2].close, lastClose],
      elapsed_ms: Math.round((performance.now() - t0) * 100) / 100,
      summary: {
        last_close: lastClose,
        predicted_end_close: endClose,
        expected_change_pct: Math.round(expectedChangePct * 1000) / 1000,
        upside_prob: endClose > lastClose ? 1 : 0,
        p10_end_pct: Math.round(((bands[predLen - 1].p10 / lastClose) - 1) * 100000) / 1000,
        p90_end_pct: Math.round(((bands[predLen - 1].p90 / lastClose) - 1) * 100000) / 1000,
      },
      candles: forecastCandles,
      bands,
    };
  }
}
