# Active task — BTC annual research run, then review and hardening

Updated 2026-11-27 KST after the repository audit. P0 steps below are historical and completed.

1. Annual run completed for the user-selected trailing year 2025-11-24 through
   2026-11-23 KST, BTC spot 5m. Saved reports and source snapshot live outside Git
   at E:/QuantLabData/backtest_results/btc_12m_20251124_20261123. Verify direct-entry
   UI visibility in a fresh browser when browser automation is available again.
   Also visually verify Replay date selection, 0.25–20× playback, pause/step,
   context-change cancellation and return from replay. Pure regression checks pass.
   Include the new current-KST/progress card, follow-current toggle and current-bar
   return button in visual verification after panning away from the replay cursor.
2. Keep Double B bands separate from discretionary decision-making. Clearly label
   any automated entry/exit model as a QuantLab experiment. Provide a no-code
   selector and plain-language settings; broad Pine expansion is deferred.
3. Review the existing draft for `develop` after browser verification. At
   `1a6293f`, local Vitest passed
   all 665 tests including real-data checks, Pytest passed all 16 tests, builds
   passed and both GitHub CI jobs passed. Repeat checks after code changes and
   merge after review. [Draft PR #1](https://github.com/windpipe/QuantLab/pull/1)
4. Next production tasks: catalog range-query scaling/partition compaction,
   explicit correction/repair workflow, retry/rate-limit hardening, provider and
   calendar automation, real Data Manager coverage UI, richer research engine.
5. Pattern classifier & Kronos forecast research (branch `feature/pattern-research`, stacked on
   `codex/bootstrap-market-engine` until PR #1 merges to `develop`): Phase A pattern scanner
   (`cpu-ohlcv-l32` + FAISS default), Active Learning (`👍/👎`), Phase B LoRA trainer,
   3-model server Kronos forecast (`base`/`small`/`mini`) with Replay-anchored vertical origin line,
   and browser-side `Kronos-mini` INT8 KV-Cache ONNX (`src/ai/kronosWeb.ts`, 8.4MB WASM SIMD)
   are implemented and verified (29 Pytest + 670 Vitest passing). Next:
   - Deployed public static Kronos WASM chart to Cloudflare Pages (`https://quantlab-kronos.pages.dev`) with Ko-fi and Patreon links. Next:
     - Open `https://quantlab-kronos.pages.dev` on desktop/mobile to verify live Binance chart, Kronos-mini WASM forecast, and Ko-fi/Patreon buttons.
     - Optionally attach a custom domain or add Cloudflare Pages Functions for Patreon/Ko-fi member-gated features later.
   - See `docs/windpipe/PATTERN_DETECTOR_DESIGN.md` and `PATTERN_CLASSIFIER_STRATEGY.md`.

Use a writable `--data-root` for local API checks. The managed audit session could
read `E:/QuantLabData` but could not create `catalog/writer.lock` there. A test
copy under ignored `.test-tmp/` passed the local API and real-data checks.
For Windows browser verification, double-click `Start-QuantLab.bat` and use
`http://127.0.0.1:5173/`. The launcher honors `QUANTLAB_DATA_ROOT` and stops both
services when Enter is pressed in its console.

User explicitly deferred KRX collection. Preserve Samsung audit evidence without
reporting returns: yfinance had 115 unresolved expected session slots; inspected
Naver legacy minute response had no full OHLC; Daum probe HTTP 403. Do not continue
KRX work until requested. KIS/Kiwoom documented candidates, not integrated or tested.

## Historical P0 acceptance plan

1. Fetch origin develop and inspect status, HEAD, upstream relationship, package manifests, lockfiles and documented commands.
2. Create feature/bootstrap-audit from develop (if not already present). Do not change main.
3. Inspect existing Kandle DataSource, CSV storage, Replay, strategy runtime, backtest and MCP entry points. Record real file paths, interfaces and reusable components.
4. Install dependencies using the documented package manager and pinned requirements; run the existing tests and build. Record commands, versions, exit status, failures and blockers. Do not silently change upstream dependencies to make tests pass.
5. Add baseline audit documentation and propose P1 implementation contracts: normalized candle schema, provider capability contract, interval coverage/evidence schema, manifest and atomic storage rules.
6. Update PROJECT_STATE, WORKLOG and NEXT_TASK with actual completion status, commit/PR, and the next actionable work. P1 begins after baseline findings are recorded; distinguish observed facts from proposals.

Acceptance: reproducible baseline commands and results, verified source map, identified extension points, no unintended upstream modifications. If environment cannot run tests, report not run and explain why.

## First local acceptance scenario
Verify E: paths with user, perform P0 audit, and run Baseline #001 against actual Binance data as an independent reference test where feasible. Record data provenance, missing intervals, exact execution policy and measured results. Do not report the production Coverage Map as implemented.

During publication preparation, no separate other-computer Double B work was found
in the remote branches checked at the time. Its repository, branch or chat is
still unidentified.
