# Work log

## 2026-11-24 — Planning and repository setup
- Public fork from Kernel-Hunter/kandle, renamed windpipe/QuantLab.
- Created develop from main.
- Recorded seven planning documents and Mermaid diagrams in docs/windpipe, commit 8961b5cc171c2996618ba573cb923e61c371b407.
- Added session handoff instructions and next task P0.
- Verified GitHub write access and successful design ref update.
- Build/test: not run. Implementation: not started.
- Open issues: upstream audit, actual provider capabilities, coverage schema and storage transaction implementation.

## 2026-11-24 — Local implementation checkpoint
- Branch codex/bootstrap-market-engine from clean develop 136ef967. P0 audit
  committed as f1a9572; remaining local feature commits/PR pending active work.
- All thirteen windpipe Markdown documents and Mermaid diagrams reviewed.
- Node 24.20.0; official native pnpm 12.11.2 workaround for broken Windows global
  shim; frozen install succeeded without changing pnpm lockfile/dependencies.
- Original suite: 41 files / 649 tests passed; full TS/Vite/MCP build passed.
  Browser verified original chart. Python 3.11.2 .venv installed pinned dependencies.
- Added independent store, coverage journal/evidence, Binance collector, resampling,
  read-only FastAPI, CLI, strict Decimal reference engine and DataSource consumer.
- Actual Binance BTC 5m baseline: 7 HTTP pages, 6,684 validated bars including
  60 warm-up; no missing/duplicate/invalid/synthetic rows. Snapshot
  f666fe998fb14aaea8370c9b00bcf488; SHA-256
  174b63684e420566e55b07636bb036c8e9fe9203b3fb1c535427a196fabc3b6e.
  Repeat request made zero downloads (0.263s measured reuse check).
- Final equity 7,814.337042 USDT; -21.856630%; MDD 25.480357%; 58 completed trades;
  win rate 15.517241%; PF 0.229889; buy/hold -18.862966%; fees 1,057.038411 USDT.
  Raw/Parquet/results outside Git under E:/QuantLabData.
- Actual full-snapshot parity with existing Kandle: 117 fills, all 6,624 equity
  points, fees and summary matched. Kandle needs 100/(1+.001)% sizing to include
  entry fees in cash budget. No forced final liquidation; fractional Decimal sizing.
- UI verified QuantLab branding, MA(5,20,60), actual BUY/SELL labels, performance
  pane, KST time/value axes, grid, crosshair, zoom/reset, equity marker toggle.
- Python tests found and fixed a real Windows Arrow temporary-file mapped-handle
  rename failure by verifying buffer-backed Parquet before atomic publication.
- Full JS checkpoint 656 tests passed; Python checkpoint 15 tests passed (one
  Starlette/httpx deprecation warning). Latest Double B subset 3 passed. Final
  full validation must be recorded after annual-run/UI work completes.
- Samsung feasibility audits requested then explicitly deferred by user: yfinance
  1.8.0 returned 1,133 valid in-session rows vs 1,248 expected slots, 115 unresolved;
  no returns produced. Naver minute probe 3,757 rows, all missing full OHLC and
  only Nov16–23; Daum HTTP403. Evidence hashes/files external. No access bypass.
- Pine expansion explicitly deferred. Existing language is a subset, not full
  Pine v5/v6 compatibility. AI Agent bridge was not used/enabled for this work.
- User requested Double B research. Retrieved author video's public Korean auto
  captions (K3hrW4jEEnw), distinguished two-band setup from discretionary decisions.
  Independently authored mechanical spot experiment, not official author code:
  20/2 close + 4/4 open, optional close reentry, SMA20/upper-touch/close-stop exit,
  next-open fills. Actual Nov experiment: 9,161.456229 USDT, -8.385438%, MDD
  10.315268%, 47 closed trades; result is specific to our stated assumptions.
- Active: BTC 2026 annual interval/timeframe confirmation, data and experiments.

## Entry template
Date / branch / goal; changes and files; commands and actual results; commit/PR; decisions; blockers; next task. Never report unexecuted tests as passed.

## 2026-11-25 — Replay current position visibility
- User could not identify replay cursor. Added a prominent chart-corner card with
  current candle open time (KST), play/pause/completed state, chosen start, loaded
  end, elapsed/total playback bars, percent and progress bar. Counts exclude
  historical bars already visible before the chosen start; range ends at the
  latest loaded candle, not assumed live time.
- Follow-current enabled by default; each revealed bar scrolls to the replay edge.
  Optional toggle permits inspecting history, and current-bar button returns to
  that edge. Full future bars remain withheld by the existing loader.
- TypeScript passed, replay suite 15 passed, Vite build passed. Progress assertions
  cover 0%, intermediate and 100%. Visual browser checks still pending.
- Branch codex/bootstrap-market-engine; changes local, commit/PR pending; main
  unchanged. Next: visual position/follow/panning check and staged review commits.

## 2026-11-25 — Replay time entry and speed controls
- Extended upstream Replay instead of adding a second player. Existing topbar
  Replay button now opens a KST datetime/speed dialog, with the chart-click picker
  preserved. Playback controls also allow changing the starting time.
- Added 0.25/0.5/1/2/3/5/10/20×, explicitly one bar per second at 1×; KST progress,
  pause/play, single-step, keyboard shortcuts retained. No intrabar tick playback.
- Added bounded QuantLab paging (10,000/page, up to 200,000 total) so a year of
  stored 5m history can be selected; remote provider paging remains bounded to
  ten 1,000-bar requests. Empty history fails to cover the requested start rather
  than manufacturing bars. Reject duplicate/stalled cursors; cancel stale starts
  on changed context/new requests, dialog cancellation or replay stop.
- Future bars remain withheld by ReplaySession/SwitchingLoader; completed research
  panel and fill overlays stay hidden during Replay. No live orders are submitted.
- Checks: TypeScript passed; vitest full suite 662 passed / 3 opt-in real-data
  tests skipped; Vite build passed. Added KST/calendar, slow/fast speeds, annual
  paging and overlap/empty-response checks; existing replay future isolation tests
  passed. Visual checks still pending; previous Computer Use URL-policy stop.
- Branch codex/bootstrap-market-engine; replay and earlier changes remain local,
  feature commits/PR to develop pending. Main untouched.

## 2026-11-25 — Annual results and direct-entry visibility
- User confirmed trailing 12 months 2025-11-24 through 2026-11-23 KST, BTCUSDT
  spot 5m, Double B experimental vs SMA. Collected 99 additional Binance pages
  in 117.018 seconds, reusing existing data. Validated 105,180 rows including 60
  warm-up; zero missing slots. Snapshot 67876e9deab04608b96f2f9793cb2df2,
  Parquet SHA e0ad24ef92c49735c28f1d641158e8e2c34a0ec360538bdfe05d0c0b54f03619.
- SMA: final 914.588893 USDT, -90.854111%, MDD 91.600346%, 960 closed trades.
  Double B hypothesis: final 2,985.723597 USDT, -70.142764%, MDD 70.891093%,
  614 closed trades. Comparable buy/hold -27.401022%. Initial 10,000 USDT,
  .1% each-side fee, next-open fills; no forced final liquidation.
- Added independent annual Decimal reference, paginated pinned research loading,
  isolated CPU Worker and saved result API with checksum/snapshot verification.
  Corrected research net return to include open-position valuation. Annual test
  checks all SMA fills and 105,120 equity points against Python.
- Results/provenance outside Git: E:/QuantLabData/backtest_results/btc_12m_20251124_20261123.
  Reproduce: python -m quantlab.annual E:/QuantLabData, then with local API running,
  set QUANTLAB_ANNUAL_DIR to that folder and run vitest tests/annual-research.test.ts.
- Saved annual SMA/Double B buttons are connected in the UI. Direct browser entry
  previously hid the entire panel unless browser-local layout source was quantlab;
  changed visibility to depend only on Replay and default-expanded automatic load.
  Main chart source is preserved; panel explicitly identifies BTC/USDT 5m.
- Before visibility fix: JS 662 passed including all three opt-in real-data tests;
  Python 16 passed, one Starlette/httpx deprecation warning; TS/Vite/MCP passed.
  After visibility fix: node node_modules/typescript/bin/tsc --noEmit passed;
  node node_modules/vitest/vitest.mjs run: 659 passed, 3 optional data tests skipped;
  node node_modules/vite/bin/vite.js build passed. Existing Vite native-config
  warning remains. Browser visual verification pending: Computer Use stopped
  because current browser URL could not be determined reliably for policy checks.
- Feature remains on codex/bootstrap-market-engine; only P0 commit f1a9572 is
  published locally. Remaining changes/PR pending. Main untouched. Next: visual
  direct-entry verification and reviewable commits/PR to develop, then hardening.

## 2026-11-24 — Codex continuation
- User selected E: for local development. Suggested paths E:/Projects/QuantLab and E:/QuantLabData.
- BTC triple SMA baseline agreed; actual exchange-data run pending, no measured returns.
- Added local setup and baseline contracts. Local files and environment not verified from chat.

## 2026-11-27 — Commit/push preparation and cross-computer audit
- User requested GitHub commit/push, then asked to check Double B work from another computer. Fetched origin: main 02eb2bc and develop 136ef96 only; PR search returned none. No separate published Double B work found. Relevant chat reviewed (백테스트 데이터수집 방법) contains initial planning, not another measured Double B implementation. Other machine local filesystem is unavailable; asked user for repo/branch/chat identification.
- Validated today: node node_modules/typescript/bin/tsc --noEmit; full Vitest 662 passed / 3 optional real-data tests skipped; Vite build and MCP tsc passed. Python pytest 16 passed, one existing Starlette/httpx deprecation warning, using --basetemp .test-tmp/publish-20261127. Vite native-config warning remains. No fresh market collection/backtest or browser UI verification claimed.
- Commit c91bf53: independent market store/collector/reference/API/tests/CI. Commit 3b338e9: QuantLab adapter, actual report UI, strategies and Replay improvements. Documentation checkpoint committed separately. Secret-pattern scan found no matches; staged files contain source/test/docs only, no market data, .env, tokens or binary artifacts. Main and develop untouched.
- Next: publish feature branch and open review PR; record actual remote verification and PR URL afterward. Broader coverage/calendar/repair/query-scaling and visual verification remain follow-ups, KRX/Pine expansion deferred.

2026-11-27 publication verified: origin/codex/bootstrap-market-engine contains c91bf53, 3b338e9 and 9de9430. Review PR #1 (draft): https://github.com/windpipe/QuantLab/pull/1. Not merged. Remote main remains 02eb2bc and develop 136ef96. Final documentation follow-up is pushed on the same branch.

## 2026-11-27 KST — Repository and real-data status audit

- Audited an initially clean `codex/bootstrap-market-engine` worktree at `1a6293f`.
  GitHub confirmed the open, mergeable draft targeting `develop` at `136ef96`.
  The `test` and `market-engine` jobs passed. [Draft PR #1](https://github.com/windpipe/QuantLab/pull/1) · [CI run 4](https://github.com/windpipe/QuantLab/actions/runs/45967463489)
- The passing local commands were `.venv/Scripts/python -m pytest -q --basetemp .test-tmp/status-audit-20261127`
  (16 tests), `node node_modules/vitest/vitest.mjs run` (665 tests in 49 files,
  0 skipped), `node node_modules/typescript/bin/tsc --noEmit`,
  `node node_modules/vite/bin/vite.js build` and
  `node node_modules/typescript/bin/tsc -p packages/mcp/tsconfig.json`.
  The Starlette test-client and Vite native-config warnings remain.
- To reproduce the real-data checks, serve with `.venv/Scripts/python -m quantlab.cli --data-root .test-tmp/status-market-20261127 serve`.
  Set `QUANTLAB_BASELINE_DIR` and `QUANTLAB_ANNUAL_DIR` to the corresponding
  `backtest_results` subdirectories under that audit root before running Vitest.
  The ignored copy contains the DuckDB catalog, the two pinned Parquet revisions
  and the baseline and annual result directories. `GET /symbols` against the
  original `E:/QuantLabData` root returned HTTP 500 because this session lacked
  write access to create `catalog/writer.lock`. The original data and reports
  were left untouched, including the annual reports that Vitest rewrites in its
  configured result directory.
- API checks on the audit copy succeeded for `/health`, `/symbols`, annual
  `/coverage`, `/backtests/baseline-001` and both strategies at `/backtests/btc-12m`.
  All 105,120 annual execution slots were `VALID`. The annual SMA test matched
  the independent Decimal reference, and recomputed annual returns matched the
  recorded SMA −90.854111% and experimental Double B −70.142764%. Baseline #001
  returned −21.856630%. No fresh exchange requests were made.
- The Vite preview returned HTTP 200. The browser automation host was unavailable
  when opening `http://127.0.0.1:4173/`, leaving fresh-entry and Replay visual
  checks pending before review. This audit changed handoff documentation only.

## 2026-11-27 KST — Windows launcher

- Added the local `Start-QuantLab.bat` on `codex/bootstrap-market-engine` at
  `1a6293f` ([draft PR #1](https://github.com/windpipe/QuantLab/pull/1)). It starts
  the loopback API on 8765 and Vite on 5173, waits for HTTP readiness, opens the
  default browser and stops both services when Enter is pressed in its console.
  It uses the installed dependencies and honors `QUANTLAB_DATA_ROOT`.
- Ran `cmd.exe /d /c .\Start-QuantLab.bat` with `QUANTLAB_DATA_ROOT` set to
  `.test-tmp/status-market-20261127` and `QUANTLAB_NO_BROWSER=1`. Confirmed the
  QuantLab page, BTCUSDT symbol, 105,120-point saved SMA report, busy-port error
  on a second launch, exit code 0 on Enter and closure of both loopback ports.
  Default-browser opening and visual QA were outside the headless check. No
  engine or frontend source changed during this launcher work.

## 2026-12-03 KST — Project inspection & pattern detection briefing

- Inspected current branch `codex/bootstrap-market-engine` (`1a6293f`, draft PR #1
  open toward `develop`) and verified implemented Python/TypeScript/MCP modules vs
  design-only `quantlab/research/` items (`PATTERN.md`, `ROADMAP.md` P10).
- Added briefing document `docs/windpipe/PATTERN_DETECTION_BRIEFING.md` covering
  current project status, non-AI Bullish Flag detection methods (rule-based script,
  pivot/regression channel, DTW/Matrix Profile), AI approaches (LightGBM meta-labeling,
  1D-CNN/Transformer embeddings + FAISS, Vision/YOLO, VLM + existing MCP `screenshot`/`draw`),
  Kronos foundation model adaptation/tuning strategies, a full comparison matrix
  (reliability, elasticity, cost, pros/cons), and a phased CPU-first roadmap.
- Added `docs/windpipe/PATTERN_CLASSIFIER_STRATEGY.md` and provisional `ADR-017`
  in `docs/windpipe/DECISIONS.md` capturing the agreed pattern classifier strategy:
  pure-OHLCV context-window inputs (indicators excluded in core), fuzzy cosine-similarity
  matching via multi-prototypes on Kronos Contrastive Embedding + multi-scale FAISS
  (short candle vs mid/long chart patterns), zero-retraining new-pattern registration,
  one-time/domain-expansion LoRA policy, strict anti-leakage rules, unified chart
  drawing output contract (`geometry`: `box`/`polyline`/`guides` -> single
  `quantlabPattern` KLineChart overlay across wave/channel/candle/arbitrary
  patterns), pluggable `PatternEncoder` CPU-baseline-first Phase A with Precision@20
  Go/No-Go gate, short-candle recency pooling, time-resampling duration normalization,
  and `feature/pattern-research` branch separation.
- Added detailed engineering design spec `docs/windpipe/PATTERN_DETECTOR_DESIGN.md`
  covering `quantlab/research/` module layout, external `pattern_research/` storage,
  optional `pyproject.toml` dependency groups (`pattern`, `kronos`), lookahead-free
  window normalization, `PatternEncoder` (`NormalizedOhlcvEncoder` CPU baseline +
  `KronosPatternEncoder`), multi-scale FAISS + NMS + multi-prototype matching,
  `OutcomeAggregator`, PIP/ZigZag `GeometryExtractor`, Phase B Contrastive LoRA
  training rules, loopback FastAPI routes, `quantlabPattern` overlay, and test plan.
- Implemented Phase A pattern detector on branch `feature/pattern-research`
  (branched from `codex/bootstrap-market-engine` `1a6293f`; `main` and `develop`
  untouched):
  - Added `quantlab/research/` (`__init__.py`, `schema.py`, `windowing.py`,
    `encoder.py`, `kronos_encoder.py`, `index.py`, `prototypes.py`, `geometry.py`,
    `outcomes.py`, `service.py`, `cli.py`).
  - Added optional `pattern` and `kronos` dependency groups in `pyproject.toml`
    and loopback pattern endpoints (`GET/POST /patterns/prototypes`,
    `POST /patterns/query`, `GET /patterns/scan`) in `quantlab/api.py`.
  - Registered `quantlabPattern` single custom overlay in `src/chart/overlays.ts`
    and added `src/chart/quantlabPatterns.ts`.
  - Added `tests_python/test_pattern_detector.py` (8 tests: lookahead invariance,
    Hammer vs Hanging Man separation, wave/channel/candle PIP geometry, FAISS/NumPy
    index round-trip & checksum, NMS & future exclusion, `Store.strict` gap rejection,
    next-open outcomes, FastAPI end-to-end, Kronos lazy error) and
    `tests/quantlab-patterns.test.ts` (3 tests).
- Verification results:
- Added `quantlab/research/eval.py` (`cli.py eval`), `src/ui/patternPanel.ts` /
  `src/ui/patternPanel.css`, and `src/app.ts` integration (`AI 패턴 연구` collapsible
  panel, `/patterns/query` & `/patterns/scan` actions, `quantlabPattern` overlays,
  chart timestamp jump on match click, Replay isolation).
- Ran real-data Phase A CPU baseline benchmark on BTC 5m annual snapshot
  (`67876e9deab04608b96f2f9793cb2df2`, 105,180 bars, `.test-tmp/status-market-20261127`):
  `short` (105,165 x 160d, 64.188 MB, 16.95s build), `mid` (105,149 x 160d, 64.178 MB,
  5.24s build), avg query latency 3.059 ms, Hammer vs Hanging Man cosine margin +1.2709
  (0.7663 intra vs -0.5045 cross). Against the first-25 mined-sample cap, full-year
  Precision@20 registered 0.028/0.006/0.1525 (undercounted by other real occurrences
  outside the 25-sample cap; uncapped evaluation + Kronos-small swap pending).
- Added built-in 12-pattern presets (`quantlab/research/presets.py`: Bullish/Bearish
  Flag, H&S, Inverse H&S, Double Bottom/Top, Hammer, Hanging Man, Inverted Hammer,
  Shooting Star, Bullish/Bearish Engulfing) wired into `PatternService.scan()` and
  `list_prototypes()` so named pattern scanning works out of the box without manual
  registration; simplified `src/ui/patternPanel.ts` to focus on named pattern
  selection, loaded vs full-snapshot range, and `패턴 찾기`.
- Aligned `quantlab/research/kronos_encoder.py` to upstream `shiyu-coder/Kronos`
  (`d_in=6` [O,H,L,C,V,Amount], per-window z-score clipped to [-5, 5],
  `tokenizer.encode(x, half=True)` + `backbone.decode_s1(s1, s2)`), added
  `--encoder kronos --device auto` to `cli.py eval`, and uncapped reference mining
  in `eval.py`.
- Installed `faiss-cpu 1.16.0`, `einops 0.8.2`, `huggingface_hub 2.5.0`,
  `safetensors 0.8.0`, and `torch 2.14.1+cu126` (RTX 3090 CUDA verified) in local `.venv`
  (not committed to `requirements.lock.txt`).
- Head-to-head real BTC 5m annual benchmark (105,180 bars, `67876e9deab04608b96f2f9793cb2df2`,
  `faiss-flat-ip`, 91 hammers / 91 hanging men / 20 bullish flags):
  - `cpu-ohlcv-l32`: Hammer/Hanging margin +1.3022, Precision@20 = 0.105 / 0.0783 / 0.1525,
    avg query 3.616 ms.
  - `kronos-kronos-small-zeroshot` (RTX 3090): Hammer/Hanging margin +0.7541,
    Precision@20 = 0.09 / 0.0567 / 0.09, avg query 25.995 ms, full-year encode 17.3s/22.7s.
- Implemented pure-PyTorch LoRA + scale-aware Projection Head (`quantlab/research/lora.py`)
  and chronological purged Contrastive LoRA trainer (`quantlab/research/train_lora.py`,
  `cli.py train-lora`). Trained `kronos-small-lora-v1` on RTX 3090 (Train 70% = 73,626
  bars, 128-bar embargo, 10 epochs, 1.90M params, 12.88s; `short_loss` 2.402->1.759,
  `mid_loss` 2.155->1.503).
- Evaluated `kronos-small-lora-v1` on the same 105,180-bar BTC 5m snapshot:
  Hammer/Hanging margin +0.6531, Precision@20 = 0.0933 / 0.055 / 0.095, avg query
  25.554 ms. Slight lift over zero-shot on hammer/bullish_flag, still behind
  `cpu-ohlcv-l32` (0.105 / 0.0783 / 0.1525, +1.3022 margin, 3.616 ms). Keeping
  `cpu-ohlcv-l32` + FAISS as default scanner.
- Added Active Learning feedback loop (`quantlab/research/feedback.py`,
  `GET/POST /patterns/feedback`, UI `👍/👎` buttons in `src/ui/patternPanel.ts`),
  Piecewise Time-Warp internal-ratio augmentation (`piecewise_time_warp`),
  Hard-Negative Repulsion Loss on user-rejected `👎` samples, and multi-symbol /
  multi-timeframe (`--symbols`, `--timeframes`, `--all-stored`) support in
  `train_lora.py` and `cli.py`.
- Verified locally: `pytest -q` (28 passed), `tsc --noEmit`, `vitest run`
  (665 passed, 3 opt-in skipped), `vite build` (1.59s), and MCP `tsc` all passed.

## 2026-12-04 KST — Kronos 3-model chart forecast overlay (`feature/pattern-research`)

- Added `quantlab/research/forecast.py` supporting `Kronos-base` (102M, 512),
  `Kronos-small` (25M, 512), and `Kronos-mini` (4M, 2048) with cached predictor
  loading and parallel Monte Carlo P10/P50/P90 trajectory bands.
- Added `GET /kronos/models` and `POST /kronos/forecast` in `quantlab/api.py`.
- Added `src/chart/quantlabForecast.ts`, registered `quantlabForecast` overlay in
  `src/chart/overlays.ts` (never mutates real `dataList`, hidden during Replay),
  and wired 3-model/horizon/sample controls in `src/ui/patternPanel.ts` & `src/app.ts`.
- Verified locally: `pytest -q` (29 passed), RTX 3090 live forecast smoke test on
  512 real BTC 5m bars (`NeoQuasar/Kronos-small`, 5 paths -> 24 bars), `tsc --noEmit`,
  `vitest run` (667 passed, 3 opt-in skipped), `vite build` (349ms), and MCP `tsc`.

## 2026-12-05 KST — Replay-anchored Kronos forecast & vertical origin line

- Added vertical dashed forecast origin line (`리플레이 기준 ▶ 예측` / `예측 기준 ▶`)
  to `quantlabForecast` in `src/chart/overlays.ts` separating past candles (left)
  from Kronos predictions (right).
- Updated `src/chart/quantlabForecast.ts`, `src/ui/patternPanel.ts`, and `src/app.ts`
  so Kronos forecast controls remain usable during Replay (using strictly bars up to
  the replay cursor, while full-period backtests and snapshot pattern scans remain
  isolated), and the forecast stays anchored at its origin vertical line as Replay
  steps forward so real candles overlay the forecast directly.
- Verified locally: `tsc --noEmit`, `vitest run` (667 passed, 3 opt-in skipped),
  `vite build` (256ms), and MCP `tsc` all passed.

## 2026-12-05 KST — Kronos Web/Mobile optimization (KV-Cache ONNX + WebGPU/WASM runtime)

- Added `quantlab/research/export_onnx.py` and `cli.py export-onnx`:
  - Exports 4 opset-17 ONNX subgraphs (`tokenizer_encode`, `kronos_decode_s1_kv`,
    `kronos_decode_s2`, `tokenizer_decode` with arithmetic bit-unpacking for opset-17
    WebGPU/WASM compatibility) + RoPE-offset KV-Cache + INT8 dynamic quantization.
  - Real `NeoQuasar/Kronos-mini` export verified: `kv_parity_max_abs_diff = 6.2e-06`,
    total INT8 size `8.411 MB` (`31.994 MB` FP32), ONNX Runtime CPU 512->24 bar
    forecast elapsed `405.78 ms`.
- Added `src/ai/kronosWeb.ts` (`detectExecutionProviders` WebGPU-first + WASM fallback,
  Cache API model caching, `prepareKronos6ch`, `sampleTopP`, `KronosWebPredictor`
  KV-Cache decode loop returning `KronosForecastResult`) and `tests/kronos-web.test.ts`.
- Verified locally: `pytest -q` (29 passed), `tsc --noEmit`, `vitest run`
  (670 passed, 3 opt-in skipped), `vite build` (346ms), and MCP `tsc` all passed.
- Wired browser-side `Kronos-mini` INT8 KV-Cache ONNX serving into QuantLab web app:
  - Added `GET /kronos/onnx/{model_key}/{filename}` in `quantlab/api.py` (loopback,
    strict filename validation, serves from `{data_root}/pattern_research/onnx/` or
    `.test-tmp/onnx-export/`).
  - Added lazy CDN `loadOrtWeb()` and multi-path P10-P90 Monte Carlo trajectory
    aggregation to `src/ai/kronosWeb.ts`.
  - Added `Kronos-mini (브라우저 WebGPU/WASM · 8.4MB)` option (default) in
    `src/ui/patternPanel.ts` with static `./onnx/kronos-mini` fallback.
  - Re-verified: `pytest -q` (29 passed), `tsc --noEmit`, `vitest run` (670 passed,
    3 opt-in skipped), `vite build` (314ms), and MCP `tsc` all passed.
- Fixed browser `Kronos-mini` INT8 vertical-line chart artifacts (`src/ai/kronosWeb.ts`, `tests/kronos-web.test.ts`):
  - Root cause #1 (verified in headless Chrome with RTX 3090 WebGPU): `onnxruntime-web@1.21.0` WebGPU EP corrupts dynamic INT8 (`DynamicQuantizeLinear` + `MatMulInteger`) models (`O=-2.54e8`, `C=+1.01e8`, `genS2=0`), drawing full-height vertical wicks across the forecast zone; pure WASM SIMD produces exact BTC 5m candles matching Python ORT CPU. Updated `detectExecutionProviders()` and `KronosWebPredictor.load()` to route `manifest.quantized_int8` models directly to `['wasm']` while keeping WebGPU-first for FP32/FP16 models.
  - Root cause #2: `tokenizer_decode` is a causal Transformer decoder; passing only `genS1`/`genS2` shifted `bar0` by ~$288. Updated `KronosWebPredictor.forecast()` to concatenate `[histS1, genS1]` / `[histS2, genS2]` (capped to `max_context`) before decoding and slice the last `predLen` bars (`bar0 O=62894.7` vs `last_close=62895.36`).
  - Verified: `pytest -q` (29 passed), `tsc --noEmit`, `vitest run` (670 passed, 3 opt-in skipped), `vite build` (271ms), and MCP `tsc` all passed.
- Public static web deployment on Cloudflare Pages (`https://quantlab-kronos.pages.dev`, preview `https://6f9ca6ff.quantlab-kronos.pages.dev`):
  - Added automatic public-web mode detection in `src/app.ts`, `src/ui/quantlabResults.ts`, and `src/ui/patternPanel.ts`: on non-loopback origins, skips `127.0.0.1:8765` calls, hides local-only backtest/pattern-scan/server-GPU controls, defaults to live Binance candles, expands Kronos WASM panel by default, and loads `./onnx/kronos-mini` directly.
  - Added Ko-fi (`https://ko-fi.com/iotalabs`) and Patreon (`https://www.patreon.com/c/u58521853`) support links in `src/ui/patternPanel.ts` & `src/ui/patternPanel.css` (configurable via `VITE_KOFI_URL` / `VITE_PATREON_URL`).
  - Packaged `dist/` with `dist/onnx/kronos-mini/` (8.41 MB INT8 ONNX + `manifest.json`, gitignored) and `dist/_headers` (immutable 1-year CDN cache for `/onnx/*`), and deployed via `wrangler pages deploy dist --project-name quantlab-kronos --branch main` (17 files uploaded).
  - Verified: `pytest -q` (29 passed), `tsc --noEmit`, `vitest run` (670 passed, 3 opt-in skipped), `vite build` (287ms), and MCP `tsc` all passed.
