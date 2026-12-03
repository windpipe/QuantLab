# QuantLab 점검 및 Bullish Flag 패턴 검출·AI 모델 검토 브리핑

2026-12-03 KST | 기준 브랜치: `codex/bootstrap-market-engine` (`1a6293f`)

이 문서는 QuantLab 저장소의 현재 구현 상태를 실제 소스 기준으로 점검하고, **Bullish Flag(상승 깃발형)** 등 차트 패턴을 검출하기 위한 알고리즘 및 AI 모델 도입 방안을 정리한 브리핑이다.
본 브리핑 작성 세션에서는 코드 수정이나 테스트 재실행을 수행하지 않았으며, 테스트 수치는 기존 기록([PROJECT_STATE.md](PROJECT_STATE.md), [WORKLOG.md](WORKLOG.md))을 인용한다.

---

## 1. 프로젝트 현재 상태 점검

### 1.1 저장소 및 작업 트리 상태
- **브랜치/PR**: `codex/bootstrap-market-engine` (`1a6293f`, `origin/codex/bootstrap-market-engine`와 동기화, `develop` 대상 Draft PR #1 열림).
- **로컬 미커밋 상태**: 기존 점검 기준 [NEXT_TASK.md](NEXT_TASK.md), [PROJECT_STATE.md](PROJECT_STATE.md), [WORKLOG.md](WORKLOG.md) 수정 및 [Start-QuantLab.bat](../../Start-QuantLab.bat) 존재.
- **기존 검증 기록 (`1a6293f`)**: Vitest 665개(49개 파일), Pytest 16개, TypeScript/Vite/MCP 빌드 통과가 문서에 기록되어 있으나, 실제 브라우저 시각 QA와 `E:/QuantLabData`의 `catalog/writer.lock` 권한 이슈는 미결 상태로 남아 있다.

### 1.2 실제 구현 vs 미구현 현황
| 구분 | 구현 상태 | 확인된 주요 모듈 및 기능 |
|---|---|---|
| **독립 시장 데이터 엔진** | **구현됨** | `quantlab/store.py` (`Store`: 불변 Parquet 스냅샷 + DuckDB 카탈로그 + Coverage 이벤트 저널), `quantlab/model.py` (`Candle`, `Status`, `TIMEFRAMES`), `quantlab/binance.py` (`Collector`), `quantlab/resample.py` (`resample`) |
| **기준 백테스트 & API** | **구현됨** | `quantlab/backtest.py` (`simulate`, `run_baseline`: 38자리 `Decimal` CPU 엔진, 신호 다음 봉 시가 체결), `quantlab/annual.py`, `quantlab/api.py` (loopback FastAPI: `/health`, `/symbols`, `/candles`, `/coverage`, `/backtests/baseline-001`, `/backtests/btc-12m`) |
| **프론트엔드 UI & Replay** | **구현됨** | `src/data/quantlab-source.ts` (`QuantLabSource`), `src/chart/overlays.ts` (`segment`, `parallelStraightLine`, `rectangle`, `fibRetracement`, `quantlabFill` 등), `src/script/strategyRunner.ts` (Web Worker 실행), `src/ui/quantlabResults.ts`, `src/replay/` |
| **Pine-subset 스크립트 엔진** | **부분 구현** | `src/script/builtins/ta.ts` (`ta.atr`, `ta.linreg`, `ta.pivothigh`, `ta.pivotlow`, `ta.stdev`, `ta.correlation` 등), `src/script/outputs.ts` & `compiler.ts` (`plot`, `plotshape`, `plotchar`, `bgcolor`, `barcolor`, `hline`, `fill`). 단, `line.new`·`box.new`·`label.new` 같은 동적 도형 객체는 미구현 |
| **MCP 에이전트 브리지** | **구현됨** | `packages/mcp/src/tools.ts` & `src/agent/handlers.ts` (`get_candles`, `draw`, `remove_drawing`, `clear_drawings`, `run_script`, `get_backtest`, `screenshot` 등) |
| **AI 패턴 연구 엔진** | **미구현 (설계만 존재)** | `quantlab/research/` 디렉터리 미생성. `pyproject.toml`에도 `numpy`, `scipy`, `stumpy`, `lightgbm`, `torch`, `faiss` 등 수치/ML 의존성 미포함 ([PATTERN.md](PATTERN.md), [ROADMAP.md](ROADMAP.md) P10) |

---

## 2. Bullish Flag 패턴 검출 방법 (비-AI / 알고리즘 기반)

Bullish Flag는 **(1) 급등 깃대(Flagpole) → (2) 완만한 하향·횡보 수렴(Flag) → (3) 상단 추세선 돌파(Breakout)** 의 3단계 구조를 가진다. QuantLab의 현재 구조에서는 아래 세 가지 접근이 현실적이다.

### 2.1 규칙 기반(Rule-based) 지표 조합 — *현재 구조에서 즉시 가능*
- **깃대 조건**: 최근 $N_1$봉 상승폭이 $k_1 \cdot \text{ATR}$ 이상이며 거래량이 최근 이동평균 대비 급증.
- **깃발 조건**: 이어지는 $N_2$봉 동안:
  - 종가 선형회귀 기울기(`ta.linreg` 차분)가 완만한 음수 또는 보합,
  - 고점 대비 되돌림 폭이 깃대 높이의 약 38.2~50% 이내,
  - ATR/캔들 범위 및 거래량이 점진적으로 수축.
- **돌파 조건**: 종가가 깃발 상단(최근 고점 또는 회귀 상단 밴드)을 상향 돌파.
- **QuantLab 적용성**: `src/script/builtins/ta.ts`에 `ta.atr`, `ta.linreg`, `ta.pivothigh`, `ta.pivotlow`, `ta.stdev`가 이미 있어 Pine-subset 스크립트로 시그널 마킹(`plotshape`, `bgcolor`)과 백테스트를 바로 작성할 수 있다. 다만 `line.new`/`box.new`가 없으므로, **깃발 채널선 자체를 차트에 그리려면** KLineChart 오버레이(`parallelStraightLine`, `segment`) 또는 MCP `draw` 도구를 연동해야 한다.

### 2.2 스윙 피벗(ZigZag / RDP / PIP) + 추세선 회귀 — *기하학적 정밀도·시각화 최적*
- **원리**: ZigZag, Ramer-Douglas-Peucker(RDP), 또는 Perceptually Important Points(PIP)로 캔들 잡음을 제거해 핵심 변곡점 $P_0 \rightarrow P_1$ (깃대)과 $P_1 \rightarrow P_2 \rightarrow P_3 \rightarrow \dots$ (깃발 내 스윙)을 추출한다.
- 깃발 구간의 고점군과 저점군에 각각 선형 회귀(또는 RANSAC / Quantile Regression)를 적합해 **상·하단 추세선의 평행성, 기울기 범위, 수렴도**를 정량화한다.
- **장점**: 시간봉이나 변동성 레짐이 달라져도 형태 판별이 일관되며, 산출된 시작·종료 `(time, price)` 좌표를 그대로 차트의 추세선/평행채널 오버레이로 렌더링할 수 있다.

### 2.3 Template Matching & DTW / Matrix Profile — *`PATTERN.md` 설계와 일치*
- **원리**: 이상적인 Bullish Flag 정규화 곡선(Z-score 또는 깃대 시작점 기준 로그수익률)을 템플릿으로 두거나 차트에서 사용자가 한 구간을 선택하면, **DTW(Dynamic Time Warping)** 또는 **Matrix Profile (`stumpy`)** 로 과거 Parquet 스냅샷 전역에서 유사 구간을 탐색한다.
- **장점**:
  - 깃발 길이가 8봉이든 25봉이든 DTW가 시간축 신축을 흡수한다.
  - 대규모 수동 라벨링 없이 CPU만으로 즉시 시작 가능하며, [PATTERN.md](PATTERN.md)의 **"CPU 기반 DTW/Matrix Profile부터 시작"** 원칙과 부합한다.

---

## 3. AI 모델을 동원하는 방법 검토

QuantLab 설계 원칙(`ADR-009`: CPU 백테스트 우선, GPU는 선택적 AI 학습; `ADR-010`: 재현성; [PATTERN.md](PATTERN.md): 시간순 분할 및 미래 정보 누수 차단)을 기준으로 네 가지 AI 접근법을 검토했다.

```mermaid
flowchart LR
  S[Parquet 스냅샷] --> C1[1차 후보 스캐너: 피벗/회귀/DTW]
  C1 --> F[정량 피처 + Triple-Barrier 라벨]
  F --> M1[LightGBM Meta-labeling: 가짜 돌파 필터링]
  S --> M2[선택적 1D-CNN / Transformer 임베딩 + FAISS]
  C1 --> V[선택적 MCP screenshot + VLM 2차 검수/주석]
```

### 3.1 2단계 하이브리드: 규칙·피벗 후보 추출 + Tabular ML (LightGBM / XGBoost) — *가장 추천*
- **구조**: 1단계에서 느슨한 규칙/피벗/DTW로 Bullish Flag 후보를 넓게(높은 Recall) 추출한 뒤, 2단계에서 각 후보의 정량 피처를 입력받아 **유효 돌파 vs 가짜 돌파(Bull Trap)** 를 분류한다(**Meta-labeling**).
- **주요 피처**: 깃대 수익률/ATR 배수, 깃대 대비 되돌림 비율, 상·하단 추세선 기울기 및 $R^2$, 깃발 구간 거래량 감소 기울기, RSI/이평선 이격도, 상위 타임프레임(1h/4h) 추세 정합성.
- **라벨링**: Triple-Barrier Method (신호 확정 다음 봉 시가 진입 기준, 목표 익절·손절·$N$봉 만기 도달 여부).
- **장점**: 금융 시계열에서 딥러닝 대비 데이터 효율과 과적합 제어력이 높고, CPU만으로 학습·추론이 빠르며, 피처 중요도 해석이 가능하다.

### 3.2 1D 시계열 딥러닝 & 자기지도 임베딩 (1D-CNN / Transformer + FAISS)
- **분류형**: 정규화된 OHLCV(+거래량, ATR) 시계열 텐서를 1D-CNN(ResNet-1D, InceptionTime 등)이나 PatchTST/Transformer에 입력해 패턴 확률을 예측한다.
- **자기지도 임베딩 검색형([PATTERN.md](PATTERN.md) 목표)**: Contrastive Learning(SimCLR, Triplet 등)으로 가격·거래량 윈도를 임베딩 벡터로 변환한 뒤 **FAISS**로 유사 구간 Top-$K$를 검색하고, 과거 유사 구간의 이후 $N$봉 수익률 분포·MFE/MAE·표본 수를 집계한다.
- **난점 및 대응**:
  - *라벨 부족*: 수천 개 수동 라벨링이 비현실적이므로 규칙/DTW pseudo-label 또는 자기지도 사전학습 후 소수 검수 샘플로 파인튜닝이 필요하다.
  - *길이 가변성*: 10봉~40봉 등 다양한 지속 기간을 포괄하려면 멀티스케일 윈도우 또는 가변 길이 인코딩이 필요하다.
  - *연산*: 학습은 GPU가 유리하나 추론과 FAISS 검색은 CPU에서도 실용적이다.

### 3.3 비전(Vision) 기반 객체 탐지 (YOLO / RT-DETR)
- **원리**: 캔들스틱 구간을 PNG로 렌더링해 2D 객체 탐지 모델로 깃발 바운딩 박스를 검출한다.
- **한계**: 차트 Y축 자동 스케일링에 따라 동일한 가격 패턴도 시각적 기울기가 달라지고, 수치 OHLCV·거래량을 픽셀로 변환할 때 정밀 정보가 손실된다. 정량 백테스트의 1차 엔진보다는 시각적 유사 UI 검색 보조 수단에 가깝다.

### 3.4 VLM(멀티모달 LLM) + 기존 MCP 브리지 활용
- QuantLab은 이미 [tools.ts](../../packages/mcp/src/tools.ts)에 `screenshot`, `get_candles`, `draw`, `run_script` 도구를 갖추고 있다.
- **적합한 역할**: 수만~수십만 봉 전수 스캔은 비용·속도·결정론적 재현성(`ADR-010`) 문제로 부적합하다. 대신 **알고리즘이 추린 후보 20~50건을 차트 스크린샷으로 2차 정성 검수하거나, 학습용 라벨링 검수를 가속하고, `draw` 도구로 차트 위에 추세선·메모를 자동 표기하는 에이전트 워크플로**에 적합하다.

---

## 4. Kronos 파운데이션 모델 변형 및 튜닝 검토

**Kronos**(`shiyu-coder/Kronos`)는 OHLCV+거래량(K-line) 시퀀스를 **BSQ(Binary Spherical Quantization)** 기반 `KronosTokenizer`로 계층적 이산 토큰(`s1` coarse / `s2` fine)으로 변환하고, Decoder-only Transformer가 다음 캔들 토큰을 자기회귀로 생성 예측하는 금융 시계열 파운데이션 모델이다.

### 4.1 원본 그대로 패턴 검출에 쓸 때의 한계
1. **목적 함수 불일치**: 기본 출력 헤드(Dual Head)가 `s1`/`s2` 다음 토큰 생성용이라 패턴 분류나 추세선 구간 탐지를 직접 수행하지 않는다.
2. **Causal Attention 제약**: 미래 참조를 막기 위해 단방향 마스크를 쓰므로, 깃대→깃발 전체 구조를 양방향으로 대조하는 표현이 마지막 은닉 상태 $h_t$에 압축 의존한다.
3. **컨텍스트 길이 제한**: 공개 모델 기준 `Kronos-small`(24.7M)·`Kronos-base`(102.3M)는 최대 512 토큰(캔들) 제한(`Kronos-mini` 4.1M은 2048)이 있어 단일 타임프레임만으로 장기 구조를 담기 어렵다.

### 4.2 Kronos 변형·튜닝 전략
1. **Pattern / Meta-Label Head 부착 + LoRA 튜닝 *(가장 실용적)***
   - `KronosTokenizer`는 동결(Freeze)하고, Transformer 은닉 상태(Attention Pooling) 위에 경량 헤드(패턴 분류, 깃대·깃발 기하 좌표 회귀, Triple-Barrier Meta-label 확률)를 부착해 **LoRA(또는 상위 블록 일부 Unfreeze)** + Focal Loss로 튜닝한다.
2. **Contrastive Embedding (`s1` / 은닉 상태) + FAISS 유사 검색 *(`PATTERN.md` 직결)***
   - 거시 형상을 담는 `s1` coarse 토큰 또는 은닉 상태에 Projection Head를 붙여 $L_2$ 정규화 임베딩을 추출하고, Contrastive Learning(InfoNCE/Triplet)으로 튜닝한 뒤 Parquet 전역 스냅샷을 FAISS 인덱스로 색인해 임의 드래그·신규 패턴 검색에 활용한다.
3. **Causal → Bidirectional Attention 전환 *(고정 윈도우 판별 전용)***
   - 시점 $t$까지 닫힌 윈도우 $[t-W+1, t]$ 내 패턴 판별에 한해 어텐션 마스크를 양방향으로 해제(윈도우 밖 미래 봉은 절대 미포함)해 깃대와 깃발 간 상호 참조를 강화한다.
4. **다중 타임프레임(MTF)·도메인 적응 & Generative Rollout**
   - `Kronos-mini`(2048 토큰) 활용 또는 동일 시점 $t$ 기준 상위봉(1h/4h) 토큰을 Prefix로 결합해 512봉 한계를 보완한다.
   - 타깃 시장(BTC 5m 등)으로 짧은 Continual Pretraining 후, 1차 스캐너 후보 시점에 한해 `KronosPredictor`로 향후 $M$회 경로를 샘플링 롤아웃해 돌파 지속 확률·꼬리 위험을 2차 필터링한다.

### 4.3 QuantLab 적용 시 주의사항
- `KronosTokenizer`의 정규화(instance norm)가 **반드시 윈도우 $[t-W+1, t]$ 내부 통계만** 사용하도록 검증해 Lookahead를 차단해야 한다(`ADR-007`).
- 신호 확정 후 체결은 [backtest.py](../../quantlab/backtest.py)와 동일하게 **$t+1$ 시가 체결**을 강제한다.
- [store.py](../../quantlab/store.py)의 `Store.strict()`로 누락 0이 검증된 구간만 입력하며, GPU 학습/임베딩 추출은 `quantlab/research/` 오프라인 배치로 분리해 API/백테스트 CPU 우선 원칙(`ADR-009`)을 유지한다.

---

## 5. 전체 방법론 비교 테이블 및 조합 가이드

> **범례** — **검출 신뢰도**: 정량적 형태 일치도 + 가짜 돌파(Bull Trap) 판별 안정성 / **탄력성**: 패턴 길이·기울기 변화 흡수력 + 신규 패턴 확장성

| 분류 | 방법 | 검출 신뢰도 | 탄력성 | 라벨/데이터 | 연산·하드웨어 | 장점 | 단점 및 주의점 | QuantLab 적용 위치 |
|---|---|---|---|---|---|---|---|---|
| **비-AI** | **① 규칙 기반 지표** (`ta.atr`, `ta.linreg` 등) | ★★☆☆☆ | ★☆☆☆☆ | 불필요 | 매우 가벼움 (CPU/브라우저) | 즉시 Pine-subset 스크립트 실행·검증 가능, Lookahead 검증 용이 | 임계치 민감, 가짜 돌파 다수, `line.new` 미지원 | `src/script/` (즉시 프로토타입) |
| **비-AI** | **② 스윙 피벗(ZigZag/RDP/PIP) + 회귀 채널** | ★★★☆☆ | ★★★☆☆ | 불필요 | 가벼움 (CPU 고속) | 깃대·추세선 좌표 추출 → 차트 오버레이 직결, 형태 정밀도 우수 | 피벗 민감도 설정 의존, 돌파 후 수익성 구분 불가 | `quantlab/research/` + KLineChart 오버레이 |
| **비-AI** | **③ Template + DTW / Matrix Profile** | ★★★☆☆ | ★★★★☆ | 불필요 (템플릿 1+) | 보통 (CPU 인덱싱) | 길이(8~40봉) 신축 흡수, [PATTERN.md](PATTERN.md) CPU 시작점 부합 | 정규화 시 거래량·변동폭 약화, 대량 스캔 비용 증가 | `quantlab/research/` (CPU 유사 검색 1차) |
| **범용 ML** | **④ 피벗/규칙 후보 + LightGBM Meta-labeling** | ★★★★☆ | ★★☆☆☆ | 중간 (후보+Triple-barrier) | 가벼움 (CPU 학습/추론) | 데이터 효율·과적합 방어 최상, 다중 피처 결합 용이 | 1차 후보 추출기 의존, 신규 패턴마다 재설계 필요 | `quantlab/research/` (실전 전략 필터) |
| **딥러닝** | **⑤ 1D-CNN / Transformer + FAISS (스크래치)** | ★★★☆☆ | ★★★★☆ | 많음 | 무거움 (학습 GPU / 추론 CPU) | 원시 OHLCV+거래량 직접 학습, FAISS 고속 유사 검색 | 단일 자산 과적합 위험, 가변 길이 설계 까다로움 | `quantlab/research/` (대규모 데이터 후) |
| **비전** | **⑥ 차트 이미지 YOLO / RT-DETR** | ★★☆☆☆ | ★★★☆☆ | 많음 (박스 태깅) | 무거움 (렌더+GPU) | 시각적 직관·UI 박스 위치 추출 용이 | Y축 오토스케일 왜곡·거래량/정밀 가격 손실 | 비추천 (UI 보조 한정) |
| **에이전트** | **⑦ VLM + MCP (`screenshot` / `draw`)** | ★★★☆☆ | ★★★★★ | 불필요 (Zero-shot) | 느림·고비용 (API) | [tools.ts](../../packages/mcp/src/tools.ts)로 즉시 실행, 후보 2차 검수·주석 최적 | 전수 스캔 불가, 비결정적(`ADR-010` 미충족) | `packages/mcp/` (2차 검수·라벨 보조) |
| **Kronos 변형** | **⑧ Kronos + Pattern/Meta Head + LoRA** | ★★★★☆ | ★★★☆☆ | 적음~중간 | 중간 (LoRA GPU / 경량 추론) | 사전학습 캔들 문법 재사용, 분류·좌표·수익률 동시 학습 | 512봉 한계(MTF 보완 필요), 윈도우 정규화 검증 필수 | `quantlab/research/` (고성능 패턴 분류기) |
| **Kronos 변형** | **⑨ Kronos Contrastive Embedding + FAISS** | ★★★★☆ | ★★★★★ | 적음~중간 | 중간 (오프라인 GPU → CPU FAISS) | `s1` 기반 노이즈 둔감 형상 임베딩, 신규 패턴 검색 최적 | 가변 길이 풀링 설계 필요, 세션 갭 처리 주의 | `quantlab/research/` + API `/patterns/similar` |
| **Kronos 변형** | **⑩ Kronos Generative Rollout** | ★★★☆☆ | ★★★★☆ | 적음 (LM 튜닝) | 느림 (후보당 $M$회 샘플링) | 별도 분류 라벨 없이 돌파 후 경로 확률/꼬리위험 추정 | 매 봉 추론 불가(1차 후보 필터 전용) | `quantlab/research/` (2차 확률 필터) |

### 권장 하이브리드 조합
1. **가성비 실전 조합 (CPU 우선)**: `② 스윙 피벗/회귀` 또는 `③ DTW`로 후보·좌표 추출 → `④ LightGBM Meta-labeling`으로 가짜 돌파 필터링 → 필요 시 `⑦ MCP VLM`으로 상위 후보 검수.
2. **QuantLab AI 연구 완성형 (`PATTERN.md`)**: `②/③`으로 초기 pseudo-label·좌표 확보 → `⑨ Kronos Contrastive Embedding + FAISS`로 전 종목/임의 구간 유사 검색 → `⑧ Kronos LoRA Meta-label Head`로 기대수익 분포 추정.

---

- **최종 전략 정리 문서**: [PATTERN_CLASSIFIER_STRATEGY.md](PATTERN_CLASSIFIER_STRATEGY.md) (`#9 Kronos Contrastive Embedding + FAISS` 기반 범용 퍼지 패턴 검출·분류기 전략)
- **QuantLab 단계별 도입 권장 로드맵**:
  1. **1단계 — Python 패턴 스캐너 신설 (`quantlab/research/`)**: [PATTERN_CLASSIFIER_STRATEGY.md](PATTERN_CLASSIFIER_STRATEGY.md)의 Phase A/B 절차에 따라 `Kronos-small` Zero-shot 프로브 후 스케일별 임베딩 + FAISS 인덱스 구축(초기 기준 샘플 확보용으로 피벗/DTW 병행). `quantlab/api.py`에 패턴 검색 엔드포인트 추가 및 KLineChart 오버레이 표시.
  2. **2단계 — 누수 차단 성과 검증 파이프라인**: [PATTERN.md](PATTERN.md) 및 [backtest.py](../../quantlab/backtest.py) 기준에 맞춰 **중첩 구간 제거(Purged/Non-overlapping), 신호 확정 다음 봉 시가 체결, 왕복 수수료 반영, 시간순 Walk-forward 분할**로 유사도 구간별 미래 $N$봉 수익률 분포(MAE/MFE) 캘리브레이션.
  3. **3단계 — 외부 전략·Meta-labeling 결합**: 패턴 검출기는 순수 OHLCV 형상 레이더로 유지하고, 필요 시 외부 전략 계층에서 지표·상위봉 추세 또는 **LightGBM/Kronos LoRA Meta-labeling**으로 가짜 돌파 필터링 확장.
