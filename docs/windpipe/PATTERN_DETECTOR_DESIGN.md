# QuantLab 패턴 검출기 상세 설계서 (`PATTERN_DETECTOR_DESIGN`)

2026-12-03 KST | 상태: **구현 전 상세 설계 (Draft v1)** | 기준 전략: [PATTERN_CLASSIFIER_STRATEGY.md](PATTERN_CLASSIFIER_STRATEGY.md) (`ADR-017`) | 원 설계: [PATTERN.md](PATTERN.md)

본 문서는 QuantLab의 **CPU 베이스라인 → Kronos + FAISS → Contrastive LoRA** 까지 이어지는 **패턴 검출기(`quantlab/research/`) 및 차트 시각화(`quantlabPattern`)** 의 구현 상세 설계서이다.
구현 브랜치는 `AGENTS.md` 규칙에 따라 `develop`에서 분기한 `feature/pattern-research`를 사용한다.

---

## 1. 시스템 개요 및 아키텍처

패턴 검출기는 **순수 OHLCV(가격·거래량) 시퀀스**를 입력받아 퍼지(Fuzzy) 코사인 유사도로 단기 캔들 패턴·중장기 차트 패턴·임의 유사 구간을 탐지하고, **사후 수익률 분포 통계**와 **차트 드로잉 좌표(`geometry`)** 를 출력하는 독립 연구 엔진이다.

```mermaid
flowchart TB
  subgraph Storage[외부 데이터 루트: QUANTLAB_DATA_ROOT]
    OHLCV[(ohlcv Parquet + DuckDB)]
    IDX[(pattern_research/indices: FAISS + meta)]
    PROTO[(pattern_research/prototypes)]
    MODELS[(pattern_research/models: Kronos + LoRA)]
  end

  subgraph Engine[quantlab/research - Python]
    LOADER[StrictWindowLoader]
    ENC[PatternEncoder 인터페이스]
    BASE[CPU Baseline Encoder]
    KRONOS[KronosPatternEncoder + LoRA]
    FAISS[MultiScaleFaissIndex + NMS]
    STAT[OutcomeAggregator]
    GEO[GeometryExtractor: PIP/ZigZag Snap]
  end

  subgraph Web[API & QuantLab UI]
    API[FastAPI loopback :8765]
    OVL[KLineChart quantlabPattern Overlay]
    PANEL[Pattern Research Panel]
  end

  OHLCV -->|Store.strict| LOADER
  LOADER --> ENC
  ENC -.-> BASE
  ENC -.-> KRONOS
  MODELS --> KRONOS
  ENC --> FAISS
  IDX <--> FAISS
  PROTO --> FAISS
  FAISS --> STAT
  FAISS --> GEO
  STAT --> API
  GEO --> API
  API --> OVL
  API --> PANEL
```

### 핵심 설계 경계
- **지표 미포함(Core)**: 1차 임베딩 입력은 순수 OHLCV만 사용한다. 보조지표 필터·진입·손절·자금관리는 외부 전략 엔진([backtest.py](../../quantlab/backtest.py), [strategyExecution.ts](../../src/script/strategyExecution.ts))에서 조합한다.
- **CPU-First & 플러그인 인코더 (`ADR-009`)**: `PatternEncoder` 인터페이스 뒤에 CPU 경량 베이스라인을 먼저 구현해 전체 파이프라인을 검증한 뒤, `KronosPatternEncoder`를 교체(Swap) 투입한다.
- **데이터 외부 분리**: 모든 FAISS 인덱스, 프로토타입, 모델 가중치, 평가 리포트는 Git 외부 `{QUANTLAB_DATA_ROOT}/pattern_research/`에 저장한다.

---

## 2. 디렉터리 구조 및 의존성 설계

### 2.1 소스 코드 레이아웃
```text
quantlab/
  research/
    __init__.py
    schema.py          # PatternQuery, PatternMatch, Geometry, OutcomeStats 데이터클래스
    windowing.py       # Store.strict 기반 윈도우 슬라이싱, 시간축 리샘플링, 내부 전용 정규화
    encoder.py         # PatternEncoder 프로토콜 + NormalizedOhlcvEncoder (CPU 베이스라인)
    kronos_encoder.py  # KronosPatternEncoder (선택적 의존성 lazy import)
    index.py           # MultiScaleFaissIndex, 메타데이터 관리, Non-Maximum Suppression
    prototypes.py      # 멀티 프로토타입 레지스트리 (등록/조회/클러스터 매칭)
    geometry.py        # PIP / ZigZag 스냅 → box, polyline(landmarks), guides 생성
    outcomes.py        # t+1 시가 진입 기준 미래 N봉 수익률·MFE·MAE 집계기
    service.py         # scan / query / register 통합 오케스트레이션
    train_lora.py      # Phase B: Contrastive LoRA 학습 (DTW/PIP Positive 쌍, Purged split)
    eval.py            # Phase A/B: Precision@K, 베이스라인 대비 벤치마크 리포트
    cli.py             # python -m quantlab.research.cli (index / eval / scan / train-lora)

src/
  chart/
    overlays.ts        # quantlabPattern 커스텀 오버레이 등록 추가
    quantlabPatterns.ts# API geometry JSON → KLineChart overlay 변환기 (quantlabFills.ts 준용)
  ui/
    patternPanel.ts    # 패턴 스캔/프로토타입 선택/유사 사례 점프/수익률 분포 패널
    patternPanel.css

tests_python/
  test_pattern_detector.py  # 누수 차단, PIP 좌표, NMS, FAISS 라운드트립, 결정론 테스트
tests/
  quantlab-patterns.test.ts # geometry → quantlabPattern 변환 및 경계값 테스트
```

### 2.2 외부 저장소 레이아웃 (`{QUANTLAB_DATA_ROOT}/pattern_research/`)
```text
pattern_research/
  indices/
    {series_slug}_{snapshot_rev}_{encoder_id}_w{W}/
      vectors.faiss        # FAISS IndexFlatIP (대규모 시 IVF-PQ)
      meta.parquet         # vector_id, start_time, end_time, bar_index
      manifest.json        # series, revision, encoder_id/version, dim, stride, sha256
  prototypes/
    library.json           # 패턴명, 스케일, 설명, 대표 구간(series, start, end) 목록
    {encoder_id}.npz       # 인코더별 사전 계산된 프로토타입 L2 정규화 벡터
  models/
    kronos-small-lora-{ver}/
      adapter_config.json
      adapter_model.safetensors
      model_manifest.json  # base_model, snapshot_revision, train_range, seed, sha256
  eval_reports/
    phase_a_{timestamp}.json
```

### 2.3 `pyproject.toml` 선택적 의존성 분리
기존 경량 핵심 의존성(`duckdb`, `pyarrow`, `fastapi`, `uvicorn`, `httpx`, `filelock`)은 유지하고 선택적 그룹을 추가한다:
```toml
[project.optional-dependencies]
pattern = ["numpy>=2.0,<3", "faiss-cpu>=1.9,<2"]
kronos = ["torch>=2.4", "transformers>=4.46", "peft>=0.13", "huggingface-hub>=0.26"]
```
- `kronos` 패키지가 설치되지 않은 환경에서도 `pattern`(CPU 베이스라인 + FAISS)과 기존 QuantLab 기능은 정상 동작해야 한다.

---

## 3. 데이터 계약 및 Lookahead 차단 전처리 (`windowing.py`)

### 3.1 엄격 로드 및 윈도우 슬라이싱
- 모든 색인과 평가는 [store.py](../../quantlab/store.py)의 `Store.strict(series, start, end, revision)`로 **누락 0이 검증된 불변 스냅샷**만 입력받는다.
- 시점 $t$에 닫힌 윈도우는 항상 반열린 구간 `[t - (W-1)*step, t + step)`의 연속 $W$개 봉으로 정의한다.
- **스케일 프리셋**:
  - `short`: $W = 16$ (단기 캔들 패턴: 망치형·교수형·장악형 등 + 직전 13~15봉 추세 문맥)
  - `mid`: $W \in \{32, 64\}$ (불/베어 플래그, 쐐기, 단기 박스권)
  - `long`: $W \in \{128, 256\}$ 또는 리샘플된 `1h`/`4h` 스냅샷 (헤드앤숄더, 더블 바텀, 컵앤핸들)

### 3.2 윈도우 내부 전용 정규화 (Lookahead 원천 차단)
- 전체 시리즈의 평균·표준편차·최대/최소값을 절대 사용하지 않는다.
- 모든 정규화는 **단일 윈도우 $X \in \mathbb{R}^{W \times 5}$ 내부 통계만**으로 계산한다:
  - 가격 채널 $(O, H, L, C)$: 윈도우 첫 봉 종가(또는 윈도우 평균 가격) 대비 로그 비율 $\log(P_i / P_0)$ 후 윈도우 내 표준편차(또는 $\text{range} = \max H - \min L$)로 스케일링.
  - 거래량 채널 $V$: $\log(1 + V_i)$ 후 윈도우 내 Z-score (분산 0 방어 $\epsilon = 10^{-8}$).
- **가변 길이 시간축 리샘플링 (옵션)**:
  - 임의 길이 구간 $W_{\text{raw}}$를 고정 길이 $L$($L=32$ 또는 $64$)로 맞출 때, 각 리샘플 버킷에 대해 `O=first`, `H=max`, `L=min`, `C=last`, `V=sum/mean` 규칙(또는 선형 보간)으로 캔들 구조를 보존하며 리샘플링한다.

---

## 4. `PatternEncoder` 인터페이스 및 2종 인코더 설계

### 4.1 공통 인터페이스 (`encoder.py`)
```python
class PatternEncoder(Protocol):
    encoder_id: str        # e.g. "cpu-ohlcv-v1", "kronos-small-v1"
    encoder_version: str   # 가중치/코드 해시 포함
    dim: int               # 출력 임베딩 차원 (예: 256)

    def encode_batch(self, windows: np.ndarray, scale: str) -> np.ndarray:
        """
        windows: float32 array of shape (B, W, 5) [O, H, L, C, V] (raw window)
        returns: float32 array of shape (B, dim), row-wise L2-normalized
        """
```

### 4.2 Encoder 1 — CPU 베이스라인 (`NormalizedOhlcvEncoder`)
- **목적**: GPU/PyTorch 없이 전체 파이프라인을 즉시 검증하고, Kronos 도입 시 성능 비교 기준선(Baseline) 제공.
- **구현**:
  - `short` 스케일:
    1. 직전 13봉 종가 추세 특징(선형회귀 기울기, 누적 수익률, 변동성) +
    2. **마지막 3봉의 명시적 캔들 기하 비율**(실체 비율 `(C-O)/(H-L)`, 윗꼬리 비율, 아래꼬리 비율, 직전 대비 봉 크기 비율, 거래량 비율)을 결합 후 $L_2$ 정규화.
  - `mid` / `long` 스케일:
    - 윈도우를 고정 길이 $L=32$로 리샘플링한 뒤 정규화된 `(O, H, L, C, logV)` 5채널을 평탄화($32 \times 5 = 160$차원, 또는 PCA/고정 투영으로 `dim` 통일)하고 $L_2$ 정규화.

### 4.3 Encoder 2 — Kronos 인코더 (`KronosPatternEncoder`)
- **기반 모델**: `shiyu-coder/Kronos` (`Kronos-small` 24.7M + `Kronos-Tokenizer-base`, 컨텍스트 최대 512).
- **추출 흐름**:
  1. 입력 윈도우 $X \in \mathbb{R}^{W \times 5}$를 **윈도우 내부 통계만**으로 정규화해 `KronosTokenizer`에 통과(Tokenizer 가중치는 Freeze) → 계층 토큰 `s1`(coarse) / `s2`(fine) 획득.
  2. `Kronos` Transformer 백본 통과 → 각 봉별 은닉 상태 $H \in \mathbb{R}^{W \times d_{\text{model}}}$.
  3. **스케일별 풀링 (희석 방지)**:
     - `short` 스케일: **Recency / Last-token Pooling** — 마지막 3봉 은닉 상태 $(h_{W-3}, h_{W-2}, h_{W-1})$에 가중 결합(예: `[0.15, 0.25, 0.60]`) + 직전 구간 `s1` 평균을 결합(또는 마지막 3봉 명시적 캔들 비율 벡터 concatenate).
     - `mid` / `long` 스케일: `s1` 비중이 반영된 상위 2개 레이어 은닉 상태에 **Attention Pooling** (Zero-shot 단계에서는 마지막 구간 가중 평균 + 전체 평균 concat).
  4. **Projection Head**: Linear + LayerNorm + GELU + Linear → `dim=256` → $L_2$ 정규화. (Phase A Zero-shot 단계에서는 Projection Head 없이 정규화된 풀링 벡터 직접 사용).

---

## 5. FAISS 인덱스, 멀티 프로토타입 & 중복 제거 (`index.py`, `prototypes.py`)

### 5.1 인덱스 구축 및 증분 갱신
- 모든 임베딩은 $L_2$ 정규화되므로 **Inner Product(`IndexFlatIP`) = 코사인 유사도**이다.
- **규모별 전략**:
  - `< 500,000` 벡터 (예: BTC 5m 1년치 105,180봉 ≈ 107MB @ 256d `float32`): `IndexFlatIP`로 오차 없는 전수 검색(수 ms).
  - `≥ 500,000` 벡터: `IndexIVFPQ` 또는 `IndexHNSWFlat` + `float16` 옵션 전환.
- **Stride 정책**: `short`는 `stride=1`, `mid`는 `stride=1~2`, `long`은 `stride=2~4`로 색인 비용을 제어한다.

### 5.2 멀티 프로토타입 매칭 (`prototypes.py`)
- 각 패턴 클래스(예: `bullish_flag`, `head_and_shoulders`, `inverse_hns`, `hammer`, `hanging_man`)는 **10~30개의 대표 사례**를 `library.json`에 저장한다.
- 질의 벡터 $q$에 대해 클래스 $c$의 유사도는 상위 $m$개(예: Top-3) 프로토타입과의 평균 코사인 유사도(또는 최대 유사도)로 계산한다:
  $$\text{score}(q, c) = \frac{1}{m} \sum_{p \in \text{Top-}m(c)} \langle q, p \rangle$$
- **신규 패턴 추가 (Zero-retraining)**: 사용자가 차트에서 대표 구간 1~20개를 선택해 등록하면, 현재 활성 `PatternEncoder`로 벡터만 뽑아 `{encoder_id}.npz`에 즉시 추가한다.

### 5.3 Non-Maximum Suppression (중첩 구간 제거)
- 슬라이딩 윈도우 검색 시 같은 패턴 주변 1~5봉이 연속으로 Top-$K$를 독점하는 문제를 막기 위해:
  1. 후보를 `similarity` 내림차순으로 정렬.
  2. 이미 선택된 매치와 **시간 구간 IoU(또는 겹침 비율) ≥ 0.3** 이거나 시작/끝 차이가 `0.5 * W` 미만이면 억제(Skip).
  3. **자기 자신 및 미래 구간 차단**: 백테스트/연구 모드에서는 쿼리 시점 `query_end_time` 이후에 끝나거나 겹치는 과거 후보를 반드시 제외한다.

---

## 6. 사후 통계 집계 및 공통 `geometry` 추출 (`outcomes.py`, `geometry.py`)

### 6.1 사후 수익률 분포 집계 (`OutcomeAggregator`)
- 독립 표본으로 걸러진 Top-$K$ 매치 각각에 대해, 매치 종료 봉 $t$의 **다음 봉($t+1$) 시가**를 진입가 $P_{\text{entry}}$로 고정한다(`backtest.py`와 동일 원칙).
- 각 Horizon $h \in \{12, 24, 48\}$봉에 대해 계산:
  - 단순 수익률: $(C_{t+h} - P_{\text{entry}}) / P_{\text{entry}}$ (왕복 수수료 차감 옵션 포함)
  - `MFE` (Maximum Favorable Excursion): $(\max_{1 \le k \le h} H_{t+k} - P_{\text{entry}}) / P_{\text{entry}}$
  - `MAE` (Maximum Adverse Excursion): $(\min_{1 \le k \le h} L_{t+k} - P_{\text{entry}}) / P_{\text{entry}}$
- 집계 결과: `sample_count`, `win_rate`, `mean_return_pct`, `median_return_pct`, `p25_return_pct`, `p75_return_pct`, `avg_mfe_pct`, `avg_mae_pct`, `warning` (`sample_count < 15` 시 표본 부족 경고).

### 6.2 공통 차트 드로잉 좌표 추출 (`GeometryExtractor`)
- 탐지된 윈도우 `[start_time ~ end_time]` 내부 OHLCV에 대해 패턴 유형별 경량 후처리를 수행해 **공통 `geometry` JSON**을 생성한다:
  - **파동 패턴** (`head_and_shoulders`, `inverse_hns`, `double_bottom`, `double_top`, `cup_and_handle`):
    - **PIP(Perceptually Important Points)** 알고리즘으로 수직 거리(Vertical Distance)가 큰 핵심 변곡점 5~7개 추출 → 첫 변곡점을 `Start`, 마지막 완성/돌파점을 `End`로 스냅(Snap).
    - `polyline`: 추출된 `landmarks` 연결 / `guides`: 넥라인(두 골 또는 두 봉우리 연결선) 1개.
  - **채널·깃발 패턴** (`bullish_flag`, `bearish_flag`, `wedge`, `triangle`):
    - PIP로 깃대 시작·끝점 추출 + 이후 수렴 구간의 고점군·저점군에 선형 회귀(또는 극값 연결)로 상·하단 추세선 2개를 `guides`에 기록.
  - **단기 캔들 패턴** (`hammer`, `hanging_man`, `engulfing`, `morning_star`):
    - 마지막 1~3봉 범위를 `box`로 강조하고, 신호 캔들 위치와 패턴명을 `guides`/`landmarks`에 기록.
  - **임의 유사 구간**:
    - 매칭 구간 `box` + 자동 PIP 5점 `polyline`.

---

## 7. Contrastive LoRA 튜닝 설계 (Phase B — `train_lora.py`)

Phase A Go 기준 충족 시, 원본 Kronos(다음 봉 예측) 은닉 상태를 **형상 유사도 공간**으로 정렬하기 위해 최초 1회 Contrastive LoRA 튜닝을 수행한다.

### 7.1 학습 데이터 분할 및 누수 방지
- 시간순 분할: 예) BTC 5m 1년 데이터 기준 `Train 70% / Val 15% / Test 15%`, 경계마다 **Embargo 구간(`max(W) + max(horizon)` 봉)** 제거.
- **Positive / Negative 쌍 구성 (미래 수익률 사용 금지)**:
  - Positive 쌍:
    1. 동일 프로토타입 군집 내 서로 다른 시점의 패턴 윈도우,
    2. DTW 거리 상위 유사 윈도우 쌍(단, 시간상 겹치지 않는 쌍만 허용),
    3. 경미한 시계열 증강(시간축 ±15% 리샘플링, 미세 가격 지터링) 쌍.
  - Negative 쌍: 다른 패턴 클래스 윈도우 + In-batch 무작위 비상관 구간.

### 7.2 손실 함수 및 LoRA 설정
- **Loss**: Temperature-scaled **InfoNCE / Supervised Contrastive Loss** ($\tau = 0.07$).
- **LoRA 대상**: `Kronos` Transformer의 Attention 프로젝션(`q_proj`, `k_proj`, `v_proj`, `o_proj`), rank $r = 8 \sim 16$, $\alpha = 16 \sim 32$, dropout $0.05$. `KronosTokenizer`는 **Freeze** 유지.
- **선택적 Bidirectional 전환**: 고정 윈도우 판별 전용 인코더로 학습할 때 윈도우 내부에 한해 Causal Mask를 해제하고 Validation Precision@20 개선 여부를 대조 검증한다.
- **재현성 매니페스트**: 학습 완료 시 `model_manifest.json`에 `base_model`, `snapshot_revision`, `train_utc_range`, `seed`, `lora_config`, `val_precision_at_20`, `sha256`을 기록한다.

---

## 8. HTTP API 및 프론트엔드 차트 통합

### 8.1 FastAPI 엔드포인트 (`quantlab/api.py` 확장)
루프백(`127.0.0.1:8765`) 바인딩을 유지하며, `POST` 도입 시 CORS `allow_methods`를 `["GET", "POST"]`로 제한 허용한다.

| Method & Path | 역할 | 주요 파라미터 / 본문 |
|---|---|---|
| `GET /patterns/prototypes` | 등록된 패턴 프로토타입 목록 조회 | `encoder_id?` |
| `GET /patterns/scan` | 특정 종목·기간에서 등록된 패턴 스캔 | `symbol`, `timeframe`, `start`, `end`, `patterns?`, `min_sim=0.80`, `limit=50`, `revision?` |
| `POST /patterns/query` | 차트에서 선택한 임의 구간의 Top-$K$ 유사 패턴 및 사후 통계 질의 | `{symbol, timeframe, start_time, end_time, scale, top_k, horizons, revision?}` |
| `POST /patterns/prototypes` | 사용자가 차트에서 고른 대표 구간을 신규 패턴 프로토타입으로 등록 (재학습 없음) | `{name, scale, category, samples: [{symbol, timeframe, start_time, end_time}]}` |

### 8.2 프론트엔드 단일 렌더러 (`quantlabPattern`)
- [overlays.ts](../../src/chart/overlays.ts)에 `quantlabPattern` 커스텀 오버레이를 1개 등록한다(`quantlabFill` 방식 준용).
- `src/chart/quantlabPatterns.ts`가 API 응답의 `geometry`를 받아 `groupId: 'quantlab-patterns'`, `lock: true` 오버레이 배열로 변환한다:
  - `box` → 반투명 `rect`
  - `polyline` → 꺾은선 `line` + 변곡점 `circle` + `text` 라벨(`LS`, `Head`, `RS` 등)
  - `guides` → 점선 `line`(넥라인/채널)
  - 상단 배지 → `패턴명 · 유사도 % · 승률 %`
- **Replay 격리**: 기존 `quantlabFill` 및 리서치 패널과 동일하게, Replay 실행 중에는 미래 정보가 포함된 패턴 스캔/통계 오버레이를 숨긴다.

---

## 9. 검증·테스트 계획 및 Phase A Go/No-Go 체크리스트

### 9.1 자동화 테스트 (구현 시 필수)
- **`tests_python/test_pattern_detector.py`**:
  1. **Lookahead 차단 테스트**: 윈도우 끝 시점 $t$ 이후의 가격을 극단값(10배)으로 변조해도 시점 $t$의 임베딩 벡터가 비트 단위로 동일한지 검증.
  2. **중첩 억제(NMS) 테스트**: 인접 봉 중복 매치가 제거되고 `query_end_time` 이후 구간이 검색 결과에서 배제되는지 검증.
  3. **Strict 스냅샷 차단 테스트**: 결측이 있는 구간에서 색인/검색이 `QualityError`로 거부되는지 검증.
  4. **PIP `geometry` 테스트**: 합성 W형(역헤드앤숄더) 및 Bullish Flag 데이터에서 `Start`/`Head`/`End` 좌표와 상·하단 가이드가 올바른 시간 순서로 생성되는지 검증.
  5. **FAISS 라운드트립 & 결정론 테스트**: 저장→재로드 후 동일 쿼리 시 동일한 Top-$K$와 유사도 반환 검증.
- **`tests/quantlab-patterns.test.ts`**:
  - `geometry` JSON → `quantlabPattern` 오버레이 변환, 잘못된 타임스탬프/NaN 방어, Replay 중 숨김 동작 검증.

### 9.2 Phase A 벤치마크 및 Go/No-Go 기준
- **테스트셋**: 검증된 BTC 5분봉 연간 스냅샷(105,180봉)에서 선별한 대표 4종(망치형, 교수형, 불 플래그, 헤드앤숄더 각 20~30건).
- **기록 지표**: `Precision@20`, 망치형 vs 교수형 혼동률, 쿼리 응답 시간(ms), 인덱스 RAM 사용량(MB), CPU 베이스라인 vs `Kronos-small` 대조표.
- **Phase B(LoRA) 진입 조건**:
  - `Kronos-small` (또는 튜닝 후보)이 **Precision@20 ≥ 60%** 를 달성하고 **CPU 베이스라인 대비 유의미한 개선**을 보일 것.
  - 미달 시 `short` Recency 풀링 가중치·시간 리샘플링 길이·프로토타입 품질을 먼저 조정한 뒤 LoRA로 진행한다.
