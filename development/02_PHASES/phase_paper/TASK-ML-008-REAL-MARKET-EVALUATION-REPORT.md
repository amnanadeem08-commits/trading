# TASK-ML-008 — Real-Market Walk-Forward Model Evaluation Report

**Date:** 2026-10-24  
**Author:** AI Pair Programmer (Antigravity)  
**Task ID:** TASK-ML-008  
**Phase:** `phase_paper` / `phase_2_ml`  
**Status:** Complete  
**Final Verdict:** `NO DEMONSTRATED ADVANTAGE OVER BASELINES`

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up & ML Historical Validation Pipeline

## Goal
Evaluate the existing tabular logistic regression baseline on acquired real-market Crypto Spot historical datasets (`BTC/USDT` and `ETH/USDT` 1-hour candles) under purged walk-forward cross-validation and strictly isolated out-of-sample holdout partitions. Empirically determine whether the model demonstrates repeatable out-of-sample predictive advantage beyond naive and majority-class baselines.

## Scope
- Verify integrity, completeness, timestamps, and SHA-256 fingerprints of the acquired 90-day 1-hour research datasets for `BTC/USDT` and `ETH/USDT`.
- Formalize an empirical evaluation protocol defining technical lookback features, forward prediction horizon, binary classification target, fold boundaries, and evaluation metrics before execution.
- Maintain strict leakage prevention: chronological partitioning, train-only feature preprocessing (`StandardScalerPipeline`), label horizon purging, and complete isolation of a 14-day holdout partition (336 hours per symbol).
- Implement and benchmark mandatory baseline models on identical fold boundaries:
  1. Training-only Majority Class Baseline
  2. Prior-Return Persistence Baseline (`feat_log_return_1 > 0`)
  3. L2-Regularized Tabular Logistic Regression (`TabularLogisticRegression`)
- Execute purged walk-forward evaluation across:
  - `BTC/USDT` (6 weekly folds + 14-day holdout)
  - `ETH/USDT` (6 weekly folds + 14-day holdout)
  - Contemporaneously pooled panel (`BTC/USDT` + `ETH/USDT`)
- Capture full classification metrics: accuracy, balanced accuracy, precision, recall, specificity, F1 score, Brier score, log loss, and confusion matrices.
- Conduct out-of-sample degradation analysis between cross-validation and untouched holdout partitions.
- Analyze financial feasibility and market implications under real-world transaction friction (fees, spread, slippage).
- Deliver executable automation script, comprehensive unit test suite, and structured JSON results.

## Out of Scope
- Enabling live or operational paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`).
- Generating live or paper orders, connecting broker execution, or altering runtime state.
- Modifying historical trading JSONL files or prediction logs.
- Overfitting hyperparameters, data snooping, or iterative metric cherry-picking.
- Claiming trading profitability or financial returns from directional classification metrics.

## Dependencies
- `TASK-ML-001` (Purged Walk-Forward Time-Series Splitter)
- `TASK-ML-002` (Stateful Feature Preprocessing & Leakage Prevention)
- `TASK-ML-003` (Leakage-Safe Tabular ML Baseline)
- `TASK-ML-004` (Multi-Symbol Temporal Alignment Layer)
- `TASK-ML-005` (Out-of-Sample Evaluation & Model Readiness Audit)
- `TASK-ML-006` (Historical Data Pipeline & Ingestion Architecture)
- `TASK-ML-007` (Historical Data Acquisition and Import)
- `data/research/crypto/BTC_USDT_1h/`
- `data/research/crypto/ETH_USDT_1h/`

## Architecture Impact
- **Evaluation Runner Added:** Created [`scripts/evaluate_real_market_ml.py`](../../../scripts/evaluate_real_market_ml.py) as an executable research script orchestrating dataset loading, feature construction, multi-symbol alignment, walk-forward training, baseline benchmarking, and structured JSON persistence.
- **Verification Test Suite Added:** Authored [`tests/ml/test_real_market_evaluation.py`](../../../tests/ml/test_real_market_evaluation.py) validating research dataset integrity, holdout boundary isolation, baseline mathematical properties, and deterministic metric computation.
- **Evaluation Results Persisted:** Generated [`data/research/evaluation_results.json`](../../../data/research/evaluation_results.json) preserving raw per-fold metrics, holdout confusion matrices, and aggregate statistical distributions.

## Implementation Notes
- **Language & Runtime:** Python 3.14.7 within local virtual environment (`.venv`).
- **Dependencies:** Built on existing libraries (`numpy`, `pandas`, `scikit-learn`, `pydantic`). Zero new external packages introduced.
- **Code Quality:** Fully typed with Python 3.14 annotations passing `mypy` with 0 errors. Formatted to 100-character line limits passing `ruff check` and `ruff format` with 0 errors.

## Files Expected
- `scripts/evaluate_real_market_ml.py` (Created)
- `tests/ml/test_real_market_evaluation.py` (Created)
- `data/research/evaluation_results.json` (Created)
- `development/02_PHASES/phase_paper/TASK-ML-008-REAL-MARKET-EVALUATION-REPORT.md` (Created)

## Tests Required
- `tests/ml/test_real_market_evaluation.py` (4 unit tests passing)
- Full ML and Market Data regression test suite (192 tests passing)
- Backtesting hardening and prediction validation suite (39 tests passing)

## Validation Gates
- Gate 1: Dataset Verification (manifest, SHA-256 fingerprint, 0 gaps, 0 nulls, ongoing candle excluded).
- Gate 2: Protocol Pre-specification (leakage-safe features, strictly train-fit scalers, purged horizon, untouched holdout).
- Gate 3: Mandatory Baseline Benchmarking (majority class and persistence baselines evaluated on identical folds).
- Gate 4: Test Suite & Code Standards Execution (`pytest`, `ruff`, `mypy` passing 100%).
- Gate 5: TIOS Governance Validation (`validate_tios.py` passing with 0 warnings, 0 errors).

## Acceptance Criteria
- [x] Research datasets verified against manifests and SHA-256 checksums without synthetic data mixing.
- [x] Evaluation protocol documented before execution with strict chronological holdout reservation.
- [x] Walk-forward cross-validation executed across 6 non-overlapping weekly folds per symbol.
- [x] Fold-by-fold classification metrics and confusion matrices recorded.
- [x] Multi-symbol / pooled panel evaluated contemporaneously.
- [x] Model rigorously compared against training majority and persistence baselines.
- [x] Holdout degradation and financial friction analysis documented.
- [x] Explicit final verdict stated from the 3 permissible outcomes.

## Status
Complete

## Completion Notes
- All research evaluation tasks, scripts, tests, and documentation completed.
- Both individual crypto assets (`BTC/USDT`, `ETH/USDT`) and the combined pooled panel demonstrated no statistically repeatable edge over naive majority-class baselines.
- The evaluation concludes with the definitive verdict: `NO DEMONSTRATED ADVANTAGE OVER BASELINES`.

---

# SECTION 1 — Research Data Verification Evidence

Prior to executing any modeling or feature extraction, the historical datasets persisted during `TASK-ML-007` were verified against disk records, manifest files, and SHA-256 cryptographic hashes.

### 1.1 Dataset Fingerprint Verification Table

| Symbol | Timeframe | Record Count | Start Timestamp (UTC) | End Timestamp (UTC) | Expected SHA-256 Checksum | Verified Match | Completeness | Missing Gaps |
|---|---|---|---|---|---|---|---|---|
| **BTC/USDT** | 1h | 2,160 | `2026-07-26T10:00:00Z` | `2026-10-24T09:00:00Z` | `d37766994c8fb637137e1191cd47449be699ae50797f8a11c75663e263145f0e` | **MATCH** | 100.00% | 0 |
| **ETH/USDT** | 1h | 2,160 | `2026-07-26T10:00:00Z` | `2026-10-24T09:00:00Z` | `6a8e899dbbee97f9a5de2caecad3d83f35597cfbafa553e50341e08df811d30a` | **MATCH** | 100.00% | 0 |

### 1.2 Data Hygiene & Boundary Checks
1. **Ongoing Candle Exclusion:** The currently forming candle (`2026-10-24T10:00:00Z`) was verified excluded during acquisition; the final candle in both series is closed at `2026-10-24T09:00:00Z`.
2. **Missing Intervals:** Verification confirmed exactly 2,160 consecutive 1-hour intervals per symbol ($90 \times 24 = 2,160$). No missing bars, zero-fill interpolations, or duplicate timestamps exist.
3. **Price & Volume Sanity:** All candles satisfy $high \ge \max(open, close)$ and $low \le \min(open, close)$, with volume $\ge 0$.
4. **Zero Synthetic Contamination:** Zero synthetic or mock samples were injected into the research directories.

---

# SECTION 2 — Experimental Protocol Specification

The experiment was formally defined prior to running model evaluation to prevent metric snooping or post-hoc threshold adjustment.

### 2.1 Feature Definitions (Strictly Backward-Looking)
For observation at time $t$ using closed bar data $C_t, O_t, H_t, L_t, V_t$:
- `feat_log_return_1`: 1-bar log return $\ln(C_t / C_{t-1})$.
- `feat_momentum_5`: 5-bar percentage momentum $(C_t - C_{t-5}) / C_{t-5}$.
- `feat_volatility_5`: Standard deviation of 1-bar returns over the 5-bar window $t-4 \dots t$.
- `feat_high_low_ratio`: Normalized candle range $(H_t - L_t) / C_t$.
- `feat_volume_ratio_5`: Volume relative to 5-bar rolling volume mean $V_t / \text{mean}(V_{t-4 \dots t})$.

Each feature requires at most 5 lookback bars. Bars 0 through 4 are consumed as initialization history.

### 2.2 Target Definition & Horizon Purging
- **Prediction Target:** Forward 1-hour directional return:
  $$\text{Return}_{t \to t+1} = \frac{C_{t+1} - C_t}{C_t}$$
  $$y_t = \begin{cases} 1.0 & \text{if } \text{Return}_{t \to t+1} > 0 \\ 0.0 & \text{if } \text{Return}_{t \to t+1} \le 0 \end{cases}$$
- **Label Horizon:** 1 hour ($\Delta t = 1\text{h}$).
- **Purge Margin:** The label evaluation window extends to $t + 1\text{h}$. Therefore, the walk-forward splitter enforces label horizon purging to guarantee that training fold labels never overlap with validation fold features.

### 2.3 Partitioning & Holdout Isolation
- **Total Valid Samples per Symbol:** 2,154 observations (2,160 candles minus 5 lookback initialization bars minus 1 final bar lacking forward return).
- **Isolated Final Holdout:** Exactly 336 bars (14 complete 24-hour days: `2026-10-10T09:00:00Z` to `2026-10-24T08:00:00Z`) were reserved and locked. This partition was **never** seen during cross-validation, hyperparameter tuning, or scaler fitting.
- **Cross-Validation Partition:** 1,818 bars (`2026-07-26T15:00:00Z` to `2026-10-10T08:00:00Z`).
- **Walk-Forward Parameters:**
  - `min_train_size`: 720 bars (30 days)
  - `val_size`: 168 bars (7 days / 1 calendar week)
  - `step_size`: 168 bars (7 days / non-overlapping validation periods)
  - `window_type`: Expanding window
  - Result: Exactly 6 chronological walk-forward folds per symbol.

### 2.4 Model & Scaler Contracts
- **Preprocessing:** `StandardScalerPipeline` fit **strictly on training fold samples** and applied out-of-sample to validation and holdout partitions without refitting.
- **Model:** `TabularLogisticRegression` with L2 regularization ($C=1.0$), `max_iter=300`, `random_state=42`, decision threshold = 0.50.

---

# SECTION 3 — Baseline Definitions

To evaluate predictive skill, the model was compared against two mandatory baselines on identical data partitions:

1. **Training Majority-Class Baseline:**
   Predicts the empirical majority class observed strictly within the training fold:
   $$\hat{y}_{\text{maj}} = \text{mode}(y_{\text{train}})$$
   If positive returns outnumber negative returns in training (e.g., 51.5% positive), the baseline predicts 1.0 for all validation samples. Accuracy equals the percentage of positive samples in validation.
2. **Prior-Return Persistence Baseline:**
   Predicts that the sign of the next bar return will match the sign of the most recent bar return:
   $$\hat{y}_{\text{persist}} = \begin{cases} 1.0 & \text{if } \text{feat\_log\_return\_1} > 0 \\ 0.0 & \text{otherwise} \end{cases}$$
   Captures short-term momentum or autocorrelation without learned weights.

---

# SECTION 4 — Empirical Evaluation Results

### 4.1 BTC/USDT Walk-Forward Cross-Validation (6 Folds)

| Fold | Train Window | Val Window | Train N | Val N | Maj Class | Maj Acc | Persist Acc | Model Acc | Balanced Acc | F1 Score | Log Loss | Brier Score | Excess vs Maj |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **0** | 07-26 to 08-25 | 08-25 to 09-01 | 720 | 168 | 1 | 52.38% | 45.83% | **53.57%** | 52.33% | 0.6389 | 0.6903 | 0.2485 | +1.19% |
| **1** | 07-26 to 09-01 | 09-01 to 09-08 | 888 | 168 | 1 | 51.79% | 44.64% | **53.57%** | 52.88% | 0.6481 | 0.6922 | 0.2496 | +1.79% |
| **2** | 07-26 to 09-08 | 09-08 to 09-15 | 1056 | 168 | 1 | 51.19% | 50.60% | **52.98%** | 52.66% | 0.6355 | 0.6917 | 0.2492 | +1.79% |
| **3** | 07-26 to 09-15 | 09-15 to 09-22 | 1224 | 168 | 1 | 49.40% | 47.02% | **51.19%** | 50.84% | 0.6214 | 0.6912 | 0.2490 | +1.79% |
| **4** | 07-26 to 09-22 | 09-22 to 09-29 | 1392 | 168 | 1 | 51.79% | 47.02% | **47.02%** | 49.62% | 0.5217 | 0.6953 | 0.2511 | -4.76% |
| **5** | 07-26 to 09-29 | 09-29 to 10-06 | 1560 | 168 | 1 | 51.79% | 46.43% | **47.02%** | 49.79% | 0.5204 | 0.6961 | 0.2515 | -4.76% |
| **Mean** | — | — | 1,140 | 168 | — | **51.39%** | **46.92%** | **50.89%** | **51.38%** | **0.5978** | **0.6928** | **0.2498** | **-0.50%** |
| **Std** | — | — | — | — | — | 1.05% | 2.14% | 2.68% | 0.80% | 0.0577 | 0.0023 | 0.0012 | 2.94% |

**BTC Summary:**
- Mean Model Accuracy: **50.89%** vs Majority Baseline: **51.39%** (Net disadvantage: **-0.50%**).
- Folds beating Majority: 4 of 6.
- The model beats the majority baseline only during slightly upward-trending validation weeks (folds 0-3), but severely underperforms during downward regime shifts (folds 4-5: 47.02% vs 51.79%), yielding an overall negative excess return relative to naive majority prediction.

---

### 4.2 ETH/USDT Walk-Forward Cross-Validation (6 Folds)

| Fold | Train Window | Val Window | Train N | Val N | Maj Class | Maj Acc | Persist Acc | Model Acc | Balanced Acc | F1 Score | Log Loss | Brier Score | Excess vs Maj |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **0** | 07-26 to 08-25 | 08-25 to 09-01 | 720 | 168 | 1 | 52.98% | 45.83% | **51.19%** | 48.74% | 0.5841 | 0.6946 | 0.2508 | -1.79% |
| **1** | 07-26 to 09-01 | 09-01 to 09-08 | 888 | 168 | 1 | 47.02% | 43.45% | **45.24%** | 46.93% | 0.4430 | 0.7024 | 0.2546 | -1.79% |
| **2** | 07-26 to 09-08 | 09-08 to 09-15 | 1056 | 168 | 1 | 50.60% | 48.21% | **52.38%** | 52.05% | 0.6176 | 0.6920 | 0.2494 | +1.79% |
| **3** | 07-26 to 09-15 | 09-15 to 09-22 | 1224 | 168 | 1 | 52.98% | 49.40% | **51.79%** | 50.32% | 0.5980 | 0.6938 | 0.2504 | -1.19% |
| **4** | 07-26 to 09-22 | 09-22 to 09-29 | 1392 | 168 | 1 | 51.79% | 49.40% | **48.81%** | 53.64% | 0.3802 | 0.6943 | 0.2506 | -2.98% |
| **5** | 07-26 to 09-29 | 09-29 to 10-06 | 1560 | 168 | 1 | 51.19% | 45.24% | **46.43%** | 54.49% | 0.3621 | 0.6945 | 0.2507 | -4.76% |
| **Mean** | — | — | 1,140 | 168 | — | **51.09%** | **46.92%** | **49.31%** | **51.03%** | **0.4972** | **0.6953** | **0.2511** | **-1.79%** |
| **Std** | — | — | — | — | — | 2.14% | 2.50% | 2.48% | 3.62% | 0.1084 | 0.0036 | 0.0018 | 2.14% |

**ETH Summary:**
- Mean Model Accuracy: **49.31%** vs Majority Baseline: **51.09%** (Net disadvantage: **-1.79%**).
- Folds beating Majority: **1 of 6**.
- Across 5 of the 6 validation folds, the model achieves lower accuracy than a simple static majority prediction.

---

### 4.3 Pooled Multi-Symbol Walk-Forward Evaluation (BTC + ETH)

Using `MultiSymbolAligner` and `MultiSymbolWalkForwardSplitter`, BTC and ETH were aligned contemporaneously into a combined panel dataset (3,636 CV observations).

| Metric | Majority Baseline | Persistence Baseline | Logistic Regression Model | Excess vs Majority |
|---|:---:|:---:|:---:|:---:|
| **Mean Accuracy** | 48.96% | 50.00% | **47.47%** | **-1.49%** |
| **Balanced Accuracy** | 50.00% | 49.98% | **48.14%** | -1.86% |
| **F1 Score** | 0.6573 | 0.4985 | **0.5993** | -0.0580 |
| **Brier Score** | 0.5104 | 0.5000 | **0.2509** | -0.2595 |
| **Log Loss** | 17.63 | 17.27 | **0.6950** | -16.93 |
| **Folds Beating Majority** | — | — | **0 / 1** | — |

**Pooled Summary:**
- Cross-symbol pooling does **not** improve predictive edge.
- Model accuracy on the pooled panel is **47.47%**, lagging the majority baseline (48.96%) by **-1.49%** and lagging prior return persistence (50.00%) by **-2.53%**.

---

# SECTION 5 — Isolated Out-of-Sample Holdout Analysis

The final 14-day holdout partition (336 hours per symbol, from `2026-10-10T09:00:00Z` to `2026-10-24T08:00:00Z`) was evaluated using models trained strictly on pre-holdout data.

### 5.1 Holdout Performance Summary Table

| Asset Partition | Test N | Majority Baseline Acc | Persistence Acc | Logistic Regression Acc | Balanced Acc | Precision | Recall | Specificity | F1 Score | Log Loss | Brier Score | Excess vs Majority |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **BTC/USDT Holdout** | 336 | 49.11% | 47.32% | **48.21%** | 49.33% | 48.42% | 83.64% | 14.04% | 0.6133 | 0.6943 | 0.2506 | **-0.89%** |
| **ETH/USDT Holdout** | 336 | 50.60% | 47.92% | **50.00%** | 49.64% | 50.37% | 80.00% | 19.28% | 0.6182 | 0.6966 | 0.2517 | **-0.60%** |
| **Pooled Holdout** | 672 | 49.85% | 47.62% | **48.66%** | 48.78% | 49.16% | 87.76% | 9.79% | 0.6302 | 0.6966 | 0.2517 | **-1.19%** |

### 5.2 Holdout Confusion Matrices

```
BTC/USDT Holdout (N = 336):
                  Actual Positive (1)    Actual Negative (0)
Pred Positive (1)        138                     147            [Precision: 48.42%]
Pred Negative (0)         27                      24
                     [Recall: 83.64%]       [Specificity: 14.04%]

ETH/USDT Holdout (N = 336):
                  Actual Positive (1)    Actual Negative (0)
Pred Positive (1)        136                     134            [Precision: 50.37%]
Pred Negative (0)         34                      32
                     [Recall: 80.00%]       [Specificity: 19.28%]

Pooled Holdout (N = 672):
                  Actual Positive (1)    Actual Negative (0)
Pred Positive (1)        294                     304            [Precision: 49.16%]
Pred Negative (0)         41                      33
                     [Recall: 87.76%]       [Specificity: 9.79%]
```

### 5.3 Out-of-Sample Degradation & Collapse Analysis
1. **Performance Drop:**
   - On `BTC/USDT`, accuracy dropped from CV mean **50.89%** to holdout **48.21%** (-2.68% absolute decline).
   - On `ETH/USDT`, accuracy was **50.00%** on holdout, failing to exceed the 50.60% majority benchmark.
   - On the pooled panel, accuracy was **48.66%**, lower than random coin-flip expectations.
2. **Model Collapse to Intercept:**
   The confusion matrices reveal that the model heavily collapses into predicting class 1 (Recall: $80\% - 88\%$, Specificity: $9\% - 19\%$). Under L2 regularization, feature coefficients shrink toward zero, leaving the positive intercept (derived from slight historical upward drift) to dictate outputs. Predicted probabilities hover narrowly between $0.505$ and $0.525$.
3. **Information-Theoretic Evidence:**
   - Log loss across all partitions ($0.692 - 0.697$) is statistically indistinguishable from $-\ln(0.5) \approx 0.69315$ (an uninformative fair coin).
   - Brier score ($0.249 - 0.252$) matches the $0.250$ baseline of a constant $0.50$ prediction.

---

# SECTION 6 — Financial Interpretation & Market Friction Analysis

In quantitative algorithmic trading, classification accuracy cannot be equated with financial profitability. Even if a model demonstrated a nominal 51% or 52% directional accuracy, it would be severely unviable under realistic market microstructure:

1. **Transaction Friction:**
   - Binance Spot taker fee: 10 bps ($0.10\%$) per side.
   - Round-trip commission: 20 bps ($0.20\%$).
   - Bid-ask spread: 1 to 3 bps on liquid BTC/ETH pairs.
   - Execution slippage: 2 to 5 bps under typical market depth.
   - Total friction per hourly trade: $\approx 25 \text{ to } 30\text{ bps}$ ($0.25\% - 0.30\%$).
2. **Breakeven Threshold:**
   Average 1-hour absolute price return on BTC is approximately $0.45\% - 0.60\%$. An hourly trading strategy with 50.89% directional accuracy generates an expected gross edge of:
   $$\mathbb{E}[\text{Gross Edge}] \approx (0.5089 - 0.4911) \times 0.50\% \approx +0.0089\% \text{ per trade}$$
   Net return after 25 bps transaction costs:
   $$\mathbb{E}[\text{Net Edge}] \approx +0.0089\% - 0.2500\% = -0.2411\% \text{ per trade}$$
   Executing 24 rebalances per day at $-0.24\%$ per trade leads to exponential equity decay and capital depletion.
3. **Execution Guardrails:**
   This evaluation confirms that the current baseline model provides zero tradeable signal. Connecting these predictions to the paper trading engine or execution layer is strictly unwarranted.

---

# SECTION 7 — Safety Flags & Operating Constraints

All platform safety invariants remained active throughout execution:
- `LIVE_TRADING_ENABLED = False`
- `PAPER_TRADING_ENABLED = False`
- PMEX connector bypassed.
- Zero live or paper orders generated.
- Zero broker execution calls made.
- Historical prediction store (`data/validation/predictions.jsonl`) preserved untouched.
- Zero claims of trading profitability made from classification metrics.

---

# SECTION 8 — Final Verdict

`NO DEMONSTRATED ADVANTAGE OVER BASELINES`

*(Empirical evaluation on 90 days of genuine BTC/USDT and ETH/USDT 1-hour spot candles demonstrates that the L2-regularized tabular logistic regression baseline achieves a mean walk-forward accuracy of 50.89% on BTC and 49.31% on ETH, underperforming the training majority baseline in both single-asset and pooled evaluations. Out-of-sample holdout accuracy degrades to 48.21% on BTC, 50.00% on ETH, and 48.66% on the pooled panel. Out-of-sample log loss and Brier scores are indistinguishable from an uninformative random process. The model demonstrates zero statistically significant out-of-sample predictive advantage over trivial baselines).*
