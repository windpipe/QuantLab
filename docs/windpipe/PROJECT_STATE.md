# Project state

Updated 2026-11-27. Repository: https://github.com/windpipe/QuantLab ; integration branch develop.
Phase: P0 verified; initial independent market engine and interactive BTC backtesting implemented locally, integration review pending. Design baseline commit 8961b5cc171c2996618ba573cb923e61c371b407.

## Current verification — 2026-11-27 KST

- Audited clean `codex/bootstrap-market-engine` at `1a6293f`, matching the open, mergeable draft targeting `develop` at `136ef96`. Both `test` and `market-engine` passed. [Draft PR #1](https://github.com/windpipe/QuantLab/pull/1) · [CI run 4](https://github.com/windpipe/QuantLab/actions/runs/45967463489)
- Vitest passed 665 tests across 49 files, including all three real-data tests. Pytest passed 16 tests. TypeScript, the Vite production build and the MCP TypeScript compile passed.
- The API on a local audit copy served both saved annual reports and Baseline #001. Annual execution coverage was `VALID` for all 105,120 slots. The real-data tests reproduced the recorded results using the existing Binance snapshots, with no new download.
- The managed session could read `E:/QuantLabData` but could not create `catalog/writer.lock` there. Requests succeeded once the required catalog, Parquet files and reports were copied to an ignored workspace test directory. The browser automation host was unavailable, so fresh-entry and Replay UI verification remain pending.
- The local Windows `Start-QuantLab.bat` starts the API and Vite from one window. The audit data copy verified startup, the saved annual report, busy-port handling and Enter shutdown. Default-browser opening remains unverified in this session.

## Implemented scope and historical checkpoints

Completed: upstream 649 tests/build/browser audit; Python 3.11 environment; immutable Parquet snapshots, DuckDB catalog, interval evidence/retry journal, Binance REST collection, strict validation, complete crypto resampling, read-only loopback API and Kandle adapter. Not a production-complete Coverage Map or entire ROADMAP.
Baseline #001 measured on 6,684 actual bars: final equity 7,814.337042 USDT, net return -21.856630%, MDD 25.480357%, 58 closed trades. Same snapshot agrees with Kandle on fills, fees and every execution equity point.
UI: QuantLab name, real BUY/SELL marks, KST/USDT equity axes/grid/crosshair, zoom/pan/reset, optional equity fill markers, no-code strategy settings and CPU execution over the requested snapshot interval. Original editor remains a separate loaded-chart engine; Pine compatibility expansion deferred by user.
Trailing-year BTC 5m run completed: 2025-11-24 through 2026-11-23 KST, 105,120 execution bars plus 60 warm-up, zero missing slots. SMA final 914.588893 USDT (-90.854111%); Double B experimental final 2,985.723597 USDT (-70.142764%). SMA fills and every equity point match the independent Decimal reference. Double B is our mechanical hypothesis, not the author's complete discretionary system. KRX work deferred by user.
Direct URL entry now shows the BTC research panel expanded regardless of the main chart provider; it automatically loads saved annual results. Browser layout storage is separate between browsers and localhost/127.0.0.1 origins. Replay still hides completed results. Latest visual browser verification pending because Computer Use stopped on URL-policy detection.
Checks before the direct-entry visibility change included real annual/November parity. See the current verification above and WORKLOG for later checks.
See NEXT_TASK.md and ROADMAP.md. Update this state with actual results after every work session.
Replay now opens a KST date/time and speed dialog from the existing toolbar button, with optional chart-click selection. Speeds 0.25/0.5/1/2/3/5/10/20× (1× = one bar/second), play/pause/step, and KST progress. QuantLab history paging supports up to 200,000 bars instead of the old 10,000-bar reach.

## Codex local handoff

Replay position visibility: added a chart-corner card showing current candle open
time in KST, playing/paused/completed state, start/end, elapsed/total bars and a
progress bar. Follow-current is enabled by default; a current-bar button returns
the viewport after manual panning. Replay tests (15), TypeScript and Vite passed;
visual verification remains pending.
Verified source E:/Projects/QuantLab and external data E:/QuantLabData. Feature branch codex/bootstrap-market-engine, branched from clean develop at 136ef9673f15d130ac734cd4beffc85fa15057e0. P0 audit commit f1a9572. Main unchanged. Implementation commits c91bf53 (data engine) and 3b338e9 (UI/replay); publication status recorded below. See ENGINE_RUNBOOK.md and BASELINE_AUDIT.md.

## 2026-12-03 KST — Pattern detector Phase A implementation (`feature/pattern-research`)

- Added `docs/windpipe/PATTERN_DETECTION_BRIEFING.md`, `docs/windpipe/PATTERN_CLASSIFIER_STRATEGY.md` (`ADR-017`), and `docs/windpipe/PATTERN_DETECTOR_DESIGN.md`.
- Implemented Phase A pattern detector engine on branch `feature/pattern-research` (branched from `codex/bootstrap-market-engine` `1a6293f`; `main` and `develop` untouched):
  - Python `quantlab/research/`: `schema.py`, `windowing.py` (lookahead-free window-only normalization + fixed-length OHLCV resampling), `encoder.py` (`PatternEncoder` protocol + `NormalizedOhlcvEncoder` CPU baseline with short-scale recency candle ratios), `kronos_encoder.py` (`KronosPatternEncoder` lazy optional `[kronos]` adapter with recency/chart pooling & LoRA hook), `index.py` (`VectorIndex` using FAISS `IndexFlatIP` with exact NumPy fallback, checksummed manifests, NMS & future exclusion), `prototypes.py` (zero-retraining multi-prototype registry), `geometry.py` (PIP/channel/candle `geometry` extractor), `outcomes.py` (next-open forward return/MFE/MAE aggregator), `service.py`, `cli.py`.
  - FastAPI loopback routes in `quantlab/api.py`: `GET/POST /patterns/prototypes`, `POST /patterns/query`, `GET /patterns/scan`; optional `pattern` and `kronos` extras in `pyproject.toml`.
  - Frontend single-renderer KLineChart overlay `quantlabPattern` (`src/chart/overlays.ts`, `src/chart/quantlabPatterns.ts`) and collapsible `AI 패턴 연구` panel (`src/ui/patternPanel.ts`, `src/ui/patternPanel.css`, wired in `src/app.ts`; hidden during Replay).
  - Phase A evaluation (`quantlab/research/eval.py` + `cli.py eval`) measured head-to-head on the real BTC 5m annual snapshot (`67876e9deab04608b96f2f9793cb2df2`, 105,180 bars, `faiss-cpu 1.16.0` `faiss-flat-ip`, RTX 3090 `torch 2.14.1+cu126`, uncapped full-year rule reference set: 91 hammers, 91 hanging men, 20 bullish flags):
    - `cpu-ohlcv-l32` (160d): `short` 17.19s / 64.19 MB, `mid` 6.19s / 64.18 MB, avg query `3.62 ms`, Hammer/Hanging margin `+1.3022`, `Precision@20`: hammer `0.105`, hanging_man `0.0783`, bullish_flag `0.1525`.
    - `kronos-kronos-small-zeroshot` (256d, RTX 3090 `batch_size=512`): `short` 21.93s / 102.70 MB, `mid` 26.67s / 102.69 MB, avg query `26.00 ms`, Hammer/Hanging margin `+0.7541`, `Precision@20`: hammer `0.09`, hanging_man `0.0567`, bullish_flag `0.09`.
    - `kronos-small-lora-v1` (Phase B pure-PyTorch LoRA `r=16, alpha=32`, 1.90M trainable params, trained 10 epochs / 12.88s on chronological Train 70% = 73,626 bars with 128-bar embargo, `short_loss 2.402->1.759`, `mid_loss 2.155->1.503`): `short` 22.17s, `mid` 25.70s, avg query `25.55 ms`, Hammer/Hanging margin `+0.6531`, `Precision@20`: hammer `0.0933`, hanging_man `0.055`, bullish_flag `0.095`.
    - Finding: Small-pool LoRA v1 nudged `hammer` (`0.09->0.0933`) and `bullish_flag` (`0.09->0.095`) slightly above zero-shot, but still trails `cpu-ohlcv-l32` (`0.105` / `0.1525`, margin `+1.3022`, `3.62 ms`). Keep `cpu-ohlcv-l32` + FAISS as the default production pattern scanner; scaling Kronos LoRA requires large multi-symbol real hard-negative mining or repurposing Kronos for downstream breakout probability / rollout filtering.
  - Active Learning & multi-symbol LoRA upgrade: added `quantlab/research/feedback.py` (`FeedbackStore`, `GET/POST /patterns/feedback`), UI `👍/👎` feedback buttons in `src/ui/patternPanel.ts`, `piecewise_time_warp` internal-ratio augmentation, Hard-Negative Repulsion Loss on `👎` rejects, and `--symbols`/`--timeframes`/`--all-stored` multi-series support in `quantlab/research/train_lora.py` & `cli.py`.
  - Kronos 3-model Chart Forecast (`base` / `small` / `mini`): added `quantlab/research/forecast.py`, `GET /kronos/models`, `POST /kronos/forecast`, `src/chart/quantlabForecast.ts`, `quantlabForecast` KLineChart overlay in `src/chart/overlays.ts` (renders P10-P90 confidence band, semi-transparent forecast candles, P50 dashed median line without mutating real OHLCV `dataList`, hidden during Replay), and model/pred_len/sample controls in `src/ui/patternPanel.ts`. RTX 3090 smoke verified on 512 real BTC 5m bars (`NeoQuasar/Kronos-small`, 5 Monte Carlo paths -> 24 forecast bars).
  - Kronos Web/Mobile optimization (KV-Cache ONNX + WebGPU/WASM runtime): added `quantlab/research/export_onnx.py` (`cli.py export-onnx`) exporting 4 modular opset-17 ONNX graphs (`tokenizer_encode`, `kronos_decode_s1_kv`, `kronos_decode_s2`, `tokenizer_decode`) with explicit RoPE-offset KV-Cache + INT8 dynamic quantization, `GET /kronos/onnx/{model_key}/{filename}` in `quantlab/api.py`, and `src/ai/kronosWeb.ts` (`KronosWebPredictor`: WASM SIMD for `quantized_int8` models to avoid ORT WebGPU EP `MatMulInteger` corruption, WebGPU-first for FP models, Cache API persistence, full-history causal `tokenizer_decode`, O(1)-per-step KV-Cache decode loop). Verified on real `NeoQuasar/Kronos-mini`: KV-Cache parity `max_abs_diff = 6.2e-06` vs PyTorch, total INT8 size `8.411 MB` (vs `31.994 MB` FP32), ONNX Runtime CPU 512→24 bar forecast `405.78 ms`, headless Chrome WASM parity verified.
- Verified locally (2026-12-05): `.venv/Scripts/python.exe -m pytest -q` (**29 passed**), `node node_modules/vitest/vitest.mjs run` (**670 passed, 3 opt-in real-data tests skipped** across 51 files), `tsc --noEmit`, `vite build` (271ms), and `tsc -p packages/mcp/tsconfig.json` all passed.

## 2026-11-27 publication checkpoint
Validated before publication: JS 662 passed, 3 optional real-data tests skipped; Python 16 passed with one Starlette deprecation warning; TypeScript, Vite and MCP builds passed. No new actual-data backtest run performed today. Browser visual checks remain pending. Publish branch codex/bootstrap-market-engine, keep main/develop unchanged until PR review. Market datasets/results stay external.

2026-11-27 publication verified: origin/codex/bootstrap-market-engine contains c91bf53, 3b338e9 and 9de9430. Review PR #1 (draft): https://github.com/windpipe/QuantLab/pull/1. Not merged. Remote main remains 02eb2bc and develop 136ef96. Final documentation follow-up is pushed on the same branch.
