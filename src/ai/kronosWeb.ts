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
  quantized_int8?: boolean;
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
const ORT_CDN_BASE = 'https://cdn.jsdelivr.net/npm/onnxruntime-web@1.21.0/dist';

let cachedOrt: Promise<OrtLike> | null = null;

/** Lazily load `onnxruntime-web` (WebGPU + WASM) from CDN only when browser inference is requested. */
export async function loadOrtWeb(cdnBase = ORT_CDN_BASE): Promise<OrtLike> {
  if (!cachedOrt) {
    cachedOrt = (async () => {
      const mod = (await import(/* @vite-ignore */ `${cdnBase}/ort.webgpu.min.mjs`)) as unknown as OrtLike & {
        env?: { wasm?: { wasmPaths?: string } };
      };
      if (mod.env?.wasm) {
        mod.env.wasm.wasmPaths = `${cdnBase}/`;
      }
      return mod;
    })().catch((err) => {
      cachedOrt = null;
      throw err;
    });
  }
  return cachedOrt;
}

/**
 * Detect execution providers in priority order.
 *
 * Dynamic INT8 ONNX models (`DynamicQuantizeLinear` + `MatMulInteger`) must run on WASM SIMD
 * because `onnxruntime-web` WebGPU EP does not natively support those INT8 CPU ops and can
 * corrupt mixed-EP outputs. FP32/FP16 models prefer WebGPU with WASM fallback.
 */
export async function detectExecutionProviders(
  nav: { gpu?: { requestAdapter?: () => Promise<unknown | null> } } | undefined = typeof navigator !== 'undefined' ? (navigator as unknown as { gpu?: { requestAdapter?: () => Promise<unknown | null> } }) : undefined,
  options: { quantizedInt8?: boolean } = {},
): Promise<Array<'webgpu' | 'wasm'>> {
  if (options.quantizedInt8) return ['wasm'];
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
    const providers = options.providers ?? (await detectExecutionProviders(undefined, { quantizedInt8: Boolean(manifest.quantized_int8) }));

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
    options: { sampleCount?: number; temperature?: number; topP?: number; rng?: () => number } = {},
  ): Promise<KronosForecastResult> {
    if (candles.length < 16) throw new Error('KronosWebPredictor requires at least 16 candles');
    const t0 = performance.now();
    const sampleCount = Math.max(1, Math.min(options.sampleCount ?? 1, 10));
    const temp = options.temperature ?? 1.0;
    const topP = options.topP ?? 0.9;
    const rng = options.rng ?? Math.random;

    const sliced = candles.slice(-this.manifest.max_context);
    const seqLen = sliced.length;
    const stepMs = sliced[seqLen - 1].time - sliced[seqLen - 2].time;
    const { norm, mean, std } = prepareKronos6ch(sliced);

    // 1. Tokenize historical window once
    const xTensor = new this.ort.Tensor('float32', norm, [1, seqLen, 6]);
    const tokOut = await this.encSession.run({ x_norm: xTensor });
    const histS1 = tokOut.s1_ids.data as BigInt64Array;
    const histS2 = tokOut.s2_ids.data as BigInt64Array;

    // 2. Prefill KV-Cache once with full historical tokens (past_len = 0)
    const { n_layers, n_heads, head_dim, s1_vocab_size, s2_vocab_size } = this.manifest;
    const emptyK: OrtTensorLike = new this.ort.Tensor('float32', new Float32Array(0), [n_layers, 1, n_heads, 0, head_dim]);
    const emptyV: OrtTensorLike = new this.ort.Tensor('float32', new Float32Array(0), [n_layers, 1, n_heads, 0, head_dim]);

    const histTimes = sliced.map((c) => c.time);
    const histStamp = new this.ort.Tensor('float32', buildTimeStamps(histTimes), [1, seqLen, 5]);
    const prefillOut = await this.s1KvSession.run({
      s1_ids: new this.ort.Tensor('int64', BigInt64Array.from(histS1), [1, seqLen]),
      s2_ids: new this.ort.Tensor('int64', BigInt64Array.from(histS2), [1, seqLen]),
      stamp: histStamp,
      past_k: emptyK,
      past_v: emptyV,
    });
    const futureTimes: number[] = Array.from({ length: predLen }, (_, step) => histTimes[seqLen - 1] + (step + 1) * stepMs);

    // 3. Run `sampleCount` KV-Cache trajectories reusing the prefilled KV-Cache!
    const allPaths: Float32Array[] = [];
    for (let s = 0; s < sampleCount; s++) {
      let pastK = prefillOut.present_k;
      let pastV = prefillOut.present_v;
      let curS1Logits = prefillOut.s1_logits.data as Float32Array;
      let curContext = prefillOut.context_last;

      const genS1 = new BigInt64Array(predLen);
      const genS2 = new BigInt64Array(predLen);

      for (let step = 0; step < predLen; step++) {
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
            stamp: new this.ort.Tensor('float32', buildTimeStamps([futureTimes[step]]), [1, 1, 5]),
            past_k: pastK,
            past_v: pastV,
          });
          pastK = stepOut.present_k;
          pastV = stepOut.present_v;
          curS1Logits = stepOut.s1_logits.data as Float32Array;
          curContext = stepOut.context_last;
        }
      }

      // Concatenate historical tokens + generated tokens (capped to max_context from the right)
      // because Kronos tokenizer_decode is a causal Transformer decoder that needs history context.
      const totalLen = seqLen + predLen;
      const fullLen = Math.min(totalLen, this.manifest.max_context);
      const histKeep = fullLen - predLen;
      const histOffset = seqLen - histKeep;
      const fullS1 = new BigInt64Array(fullLen);
      const fullS2 = new BigInt64Array(fullLen);
      if (histKeep > 0) {
        fullS1.set(histS1.subarray(histOffset, seqLen), 0);
        fullS2.set(histS2.subarray(histOffset, seqLen), 0);
      }
      fullS1.set(genS1, histKeep);
      fullS2.set(genS2, histKeep);

      const decOut = await this.decSession.run({
        s1_ids: new this.ort.Tensor('int64', fullS1, [1, fullLen]),
        s2_ids: new this.ort.Tensor('int64', fullS2, [1, fullLen]),
      });
      const decData = decOut.x_norm.data as Float32Array;
      const tailStart = (fullLen - predLen) * 6;
      allPaths.push(Float32Array.from(decData.subarray(tailStart, tailStart + predLen * 6)));
    }

    // 4. Average predicted candles & compute P10/P50/P90 across trajectories
    const percentile = (vals: number[], p: number) => {
      const sorted = [...vals].sort((a, b) => a - b);
      const idx = (p / 100) * (sorted.length - 1);
      const lo = Math.floor(idx);
      const hi = Math.ceil(idx);
      return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
    };

    const forecastCandles: ForecastCandle[] = [];
    const bands: ForecastBand[] = [];
    const endCloses: number[] = [];

    for (let k = 0; k < predLen; k++) {
      let sumO = 0, sumH = 0, sumL = 0, sumC = 0, sumV = 0;
      const stepCloses: number[] = [];
      for (const decoded of allPaths) {
        const o = decoded[k * 6 + 0] * (std[0] + 1e-5) + mean[0];
        const h = decoded[k * 6 + 1] * (std[1] + 1e-5) + mean[1];
        const l = decoded[k * 6 + 2] * (std[2] + 1e-5) + mean[2];
        const c = decoded[k * 6 + 3] * (std[3] + 1e-5) + mean[3];
        const v = Math.max(0, decoded[k * 6 + 4] * (std[4] + 1e-5) + mean[4]);
        sumO += o; sumH += h; sumL += l; sumC += c; sumV += v;
        stepCloses.push(c);
      }
      if (k === predLen - 1) endCloses.push(...stepCloses);
      const o = sumO / sampleCount;
      const c = sumC / sampleCount;
      const hi = Math.max(sumH / sampleCount, o, c);
      const lo = Math.min(sumL / sampleCount, o, c);
      forecastCandles.push({ time: futureTimes[k], open: o, high: hi, low: lo, close: c, volume: sumV / sampleCount });
      bands.push({
        time: futureTimes[k],
        p10: sampleCount > 1 ? percentile(stepCloses, 10) : lo,
        p50: sampleCount > 1 ? percentile(stepCloses, 50) : c,
        p90: sampleCount > 1 ? percentile(stepCloses, 90) : hi,
      });
    }

    const lastClose = sliced[seqLen - 1].close;
    const endClose = bands[predLen - 1].p50;
    const expectedChangePct = ((endClose / lastClose) - 1) * 100;
    const upsideProb = endCloses.filter((c) => c > lastClose).length / Math.max(1, endCloses.length);

    return {
      model_key: `${this.manifest.model_key}-web`,
      model_id: this.manifest.model_id,
      device: this.providers[0] ?? 'wasm',
      context_bars: seqLen,
      pred_len: predLen,
      sample_count: sampleCount,
      step_ms: stepMs,
      anchor_times: [sliced[seqLen - 2].time, sliced[seqLen - 1].time],
      anchor_closes: [sliced[seqLen - 2].close, lastClose],
      elapsed_ms: Math.round((performance.now() - t0) * 100) / 100,
      summary: {
        last_close: lastClose,
        predicted_end_close: endClose,
        expected_change_pct: Math.round(expectedChangePct * 1000) / 1000,
        upside_prob: Math.round(upsideProb * 10000) / 10000,
        p10_end_pct: Math.round(((bands[predLen - 1].p10 / lastClose) - 1) * 100000) / 1000,
        p90_end_pct: Math.round(((bands[predLen - 1].p90 / lastClose) - 1) * 100000) / 1000,
      },
      candles: forecastCandles,
      bands,
    };
  }
}
