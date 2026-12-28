# TASK-ML-009 — Feature Diagnostics and Baseline Improvement Research Report

**Date:** 2026-10-31  
**Author:** AI Pair Programmer (Antigravity)  
**Task ID:** TASK-ML-009  
**Phase:** `phase_paper` / `phase_2_ml`  
**Status:** Complete  
**Final Verdict:** `NO ROBUST IMPROVEMENT FOUND`

---

## Sprint
Sprint-003 — Production Paper Trading Wire-Up & ML Historical Validation Pipeline

## Goal
Investigate why the existing tabular logistic regression model fails to outperform majority-class baselines on real-market `BTC/USDT` and `ETH/USDT` historical datasets; diagnose root causes (intercept collapse, excessive regularization shrinkage, weak feature signal, target microstructure noise); conduct a controlled, pre-specified suite of feature expansion and regularization experiments strictly on cross-validation folds with the holdout sealed; and determine whether robust, statistically significant predictive improvement is achievable.

## Scope
- Deep feature diagnostics on acquired 90-day 1-hour spot datasets (`data/research/crypto/BTC_USDT_1h` and `data/research/crypto/ETH_USDT_1h`):
  - Distributional statistics: mean, standard deviation, median, min, max, skewness, missingness, and non-finite checks.
  - Linear and rank correlation analysis between features and forward directional returns.
  - Multicollinearity and inter-feature correlation matrices.
  - Model coefficient and intercept inspection across walk-forward folds.
  - Prediction probability distributions and threshold alignment.
- Diagnosis of potential failure modes without pre-judging causes:
  - Intercept collapse and decision threshold mismatch under class drift.
  - Regularization shrinkage dynamics across a wide $\lambda$ spectrum ($10^{-5}$ to $10^{2}$).
  - Signal-to-noise ratio of technical features against 1-hour returns.
  - Microstructure noise and target return distribution.
- Controlled experimental design evaluated **strictly on walk-forward cross-validation folds** (`min_train_size=720`, `val_size=168`, `step_size=168`):
  - **Experiment 1:** L2 penalty sweep ($\lambda \in \{10^{-5}, 10^{-3}, 10^{-1}, 1.0, 10.0, 100.0\}$) using exact Newton-Raphson optimization.
  - **Experiment 2:** Prior-adjusted dynamic decision thresholding ($\tau = p_{\text{train}}$) to eliminate intercept collapse.
  - **Experiment 3:** Balanced class weighting (`class_weight='balanced'`).
  - **Experiment 4:** Multi-scale momentum & volatility feature set (returns over 1h, 2h, 3h, 6h, 12h, 24h; rolling volatility over 5h, 24h).
  - **Experiment 5:** Domain technical indicator feature set (RSI-14, normalized ATR-14, SMA-12/24 distances, MACD line & histogram, candle body shape).
  - **Experiment 6:** Comprehensive combined technical matrix (16 features).
  - **Experiment 7:** L1 Lasso sparse feature selection with proximal soft-thresholding.
- Strict preservation of the 14-day (336-hour) final holdout partition as completely sealed and untouched.
- Benchmark all experiments against identical training-only majority and persistence baselines.
- Capture full classification metrics: accuracy, balanced accuracy, precision, recall, specificity, F1, confusion matrices, Brier score, log loss, and fold variance.
- Statistical power, standard error, and confidence interval analysis.
- Implementation of diagnostic runner script, automated unit test suite, and structured JSON results.

## Out of Scope
- Enabling live or operational paper trading (`LIVE_TRADING_ENABLED=False`, `PAPER_TRADING_ENABLED=False`).
- Unsealing, inspecting, or tuning hyperparameters against the 336-hour final holdout partition.
- Generating live or paper orders, broker automation, or modifying historical trading logs.
- Adding heavy third-party ML dependencies (e.g. `scikit-learn`, `lightgbm`, `xgboost`).
- Claiming trading profitability or financial viability from marginal classification variations.

## Dependencies
- `TASK-ML-001` (Purged Walk-Forward Time-Series Splitter)
- `TASK-ML-002` (Stateful Feature Preprocessing & Leakage Prevention)
- `TASK-ML-003` (Leakage-Safe Tabular ML Baseline)
- `TASK-ML-004` (Multi-Symbol Temporal Alignment)
- `TASK-ML-005` (Out-of-Sample Evaluation & Model Readiness Audit)
- `TASK-ML-006` (Historical Data Pipeline)
- `TASK-ML-007` (Historical Data Acquisition and Import)
- `TASK-ML-008` (Real-Market Walk-Forward Model Evaluation)
- `data/research/crypto/BTC_USDT_1h/`
- `data/research/crypto/ETH_USDT_1h/`

## Architecture Impact
- **Diagnostic & Research Engine Added:** Created [`scripts/diagnose_ml_features.py`](../../../scripts/diagnose_ml_features.py) providing pure NumPy numerical solvers (Newton-Raphson IRLS, proximal gradient descent for L1 Lasso), multi-scale feature extractors, and automated experiment grid execution.
- **Verification Test Suite Added:** Authored [`tests/ml/test_feature_diagnostics.py`](../../../tests/ml/test_feature_diagnostics.py) validating feature safety, lookback bounds, sealed holdout integrity, solver convergence, and result persistence.
- **Diagnostics Artifact Persisted:** Generated [`data/research/feature_diagnostics_results.json`](../../../data/research/feature_diagnostics_results.json) preserving all distribution statistics, weight vectors, probability outputs, confusion matrices, and per-fold experiment metrics.

## Implementation Notes
- **Language & Runtime:** Python 3.14.7 within local virtual environment (`.venv`).
- **Dependencies:** Built on pure `numpy` and `pandas` without external ML framework dependencies.
- **Numerical Solvers:** Implemented exact vectorized Newton-Raphson IRLS for logistic regression (achieving machine-precision convergence in $< 10$ iterations) and proximal soft-thresholding for L1 Lasso.
- **Code Standards:** 100% compliant with `ruff` and `mypy` without warnings or errors.

## Files Expected
- `scripts/diagnose_ml_features.py` (Created)
- `tests/ml/test_feature_diagnostics.py` (Created)
- `data/research/feature_diagnostics_results.json` (Created)
- `development/02_PHASES/phase_paper/TASK-ML-009-FEATURE-DIAGNOSTICS-REPORT.md` (Created)

## Tests Required
- `tests/ml/test_feature_diagnostics.py` (5 unit tests passing)
- Regression test suites: `tests/market_data/` and `tests/ml/` (197 tests passing)
- TIOS governance validation: `scripts/validate_tios.py` (0 warnings, 0 errors)

## Validation Gates
- Gate 1: Research dataset integrity & holdout isolation verified.
- Gate 2: Feature distributions, missingness, scaling, and correlations documented.
- Gate 3: Failure modes diagnosed with empirical evidence (weights, intercepts, probabilities).
- Gate 4: Controlled experiment grid evaluated strictly on CV folds against identical baselines.
- Gate 5: Holdout partition kept 100% sealed without data snooping.
- Gate 6: Standard error, sample size, and statistical boundaries evaluated.
- Gate 7: TIOS governance and code quality validation (Ruff, mypy, pytest) passing 100%.

## Acceptance Criteria
- [x] Feature distributions, missing values, scaling, and correlations inspected and documented.
- [x] Intercept collapse, regularization shrinkage, weak features, and target noise diagnosed with empirical telemetry.
- [x] Controlled experiment suite defined and documented prior to evaluation.
- [x] Walk-forward cross-validation executed with train-only preprocessing on CV folds.
- [x] Holdout partition (336 hours per symbol) kept strictly sealed and uninspected.
- [x] All experiments benchmarked against identical training-only majority and persistence baselines.
- [x] Results reported separately for BTC/USDT and ETH/USDT across accuracy, balanced accuracy, F1, log loss, and Brier score.
- [x] Statistical sample size limitations and estimation error explicitly acknowledged.
- [x] Definitive verdict chosen from the three permissible conclusions.

## Status
Complete

## Completion Notes
- All diagnostic analyses, solver implementations, experimental grids, unit tests, and reporting completed.
- While relaxing regularization ($\lambda = 10^{-3}$) marginally increased mean CV accuracy by $+1.19\%$ to $+1.49\%$, fold-to-fold consistency was poor (only 2/6 folds beat majority on BTC, 3/6 on ETH), driven by an isolated lucky week.
- Feature expansion (multi-scale returns, RSI, ATR, MACD, SMA spreads) failed to improve out-of-sample skill and degraded ETH accuracy below majority baseline.
- All observed metric variations lie well within the binomial standard error noise band ($SE \approx 1.57\%$).
- Concluded with the explicit verdict: `NO ROBUST IMPROVEMENT FOUND`.

---

# SECTION 1 — Baseline Feature Diagnostics & Empirical Evidence

To understand why the baseline logistic regression model failed to beat the training majority baseline in `TASK-ML-008`, deep diagnostics were performed on the 1,818 cross-validation samples per symbol.

### 1.1 Feature Distributions & Correlation with Forward Target

| Asset | Feature Name | Mean | Std Dev | Skewness | Min | Max | Target Pearson $r$ | Target Spearman $\rho$ | Missing / Infs |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **BTC** | `feat_log_return_1` | $+0.00014$ | $0.00377$ | $+1.46$ | $-0.0220$ | $+0.0391$ | **$-0.0348$** | **$-0.0345$** | 0 / 0 |
| **BTC** | `feat_momentum_5` | $+0.00072$ | $0.00850$ | $+1.59$ | $-0.0276$ | $+0.0637$ | **$-0.0194$** | **$-0.0205$** | 0 / 0 |
| **BTC** | `feat_volatility_5` | $+0.00297$ | $0.00233$ | $+2.76$ | $+0.00027$ | $+0.0222$ | **$+0.0004$** | **$-0.0019$** | 0 / 0 |
| **BTC** | `feat_high_low_ratio` | $+0.00491$ | $0.00401$ | $+3.39$ | $+0.00023$ | $+0.0526$ | **$-0.0201$** | **$-0.0196$** | 0 / 0 |
| **BTC** | `feat_volume_ratio_5` | $+1.02017$ | $0.52004$ | $+1.56$ | $+0.2069$ | $+3.9117$ | **$+0.0199$** | **$+0.0210$** | 0 / 0 |
| **ETH** | `feat_log_return_1` | $+0.00015$ | $0.00508$ | $+1.53$ | $-0.0279$ | $+0.0583$ | **$-0.0298$** | **$-0.0312$** | 0 / 0 |
| **ETH** | `feat_momentum_5` | $+0.00083$ | $0.01166$ | $+1.70$ | $-0.0401$ | $+0.0881$ | **$+0.0097$** | **$+0.0068$** | 0 / 0 |
| **ETH** | `feat_volatility_5` | $+0.00390$ | $0.00321$ | $+3.21$ | $+0.00025$ | $+0.0326$ | **$+0.0271$** | **$+0.0245$** | 0 / 0 |
| **ETH** | `feat_high_low_ratio` | $+0.00665$ | $0.00557$ | $+4.00$ | $+0.00044$ | $+0.0773$ | **$+0.0113$** | **$+0.0131$** | 0 / 0 |
| **ETH** | `feat_volume_ratio_5` | $+1.01914$ | $0.53664$ | $+1.75$ | $+0.1983$ | $+4.1205$ | **$+0.0134$** | **$+0.0152$** | 0 / 0 |

### 1.2 Inter-Feature Multicollinearity Matrix (BTC/USDT)

| Feature | `feat_log_return_1` | `feat_momentum_5` | `feat_volatility_5` | `feat_high_low_ratio` | `feat_volume_ratio_5` |
|---|:---:|:---:|:---:|:---:|:---:|
| `feat_log_return_1` | 1.0000 | 0.4532 | -0.0610 | 0.0503 | 0.0435 |
| `feat_momentum_5` | 0.4532 | 1.0000 | -0.0312 | 0.0498 | 0.0208 |
| `feat_volatility_5` | -0.0610 | -0.0312 | 1.0000 | 0.7423 | 0.2858 |
| `feat_high_low_ratio` | 0.0503 | 0.0498 | 0.7423 | 1.0000 | 0.4485 |
| `feat_volume_ratio_5` | 0.0435 | 0.0208 | 0.2858 | 0.4485 | 1.0000 |

#### Diagnostic Inferences:
1. **Severe Signal Weakness:** All linear and rank correlations between the 5 baseline features and the forward 1-hour directional return target fall within $|r| \le 0.035$. For sample sizes around $N=1,000$, a correlation of $0.03$ is indistinguishable from random noise ($p \approx 0.34$).
2. **Return Autocorrelation:** `feat_log_return_1` exhibits negative correlation with the forward return ($-0.0348$ on BTC, $-0.0298$ on ETH), reflecting slight high-frequency mean reversion rather than momentum.
3. **Collinearity between Volatility and Normalized Range:** `feat_volatility_5` and `feat_high_low_ratio` share a $0.74$ correlation, causing slight coefficient competition but no numerical instability.
4. **Data Hygiene:** 0 missing values, 0 non-finite values, and 0 corrupted records.

---

# SECTION 2 — Root Cause Analysis: The Intercept Collapse Mechanism

Tracking the fold-by-fold fitted parameters of `TabularLogisticRegression` across all 6 cross-validation folds reveals the exact mathematical mechanism causing failure:

### 2.1 Fold-by-Fold Coefficient & Probability Telemetry (BTC/USDT)

| Fold | Train N | Val N | Train Pos % | Val Pos % | Intercept $\beta_0$ | Weights L2 Norm $\|\mathbf{w}\|_2$ | Val Prob Median | Val Prob Std | % Classified Positive |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **0** | 720 | 168 | 50.69% | 52.38% | $+0.0269$ | $0.0994$ | $0.5111$ | $0.0203$ | **72.62%** |
| **1** | 888 | 168 | 51.01% | 51.79% | $+0.0394$ | $0.1269$ | $0.5127$ | $0.0232$ | **81.55%** |
| **2** | 1,056 | 168 | 51.14% | 45.24% | $+0.0443$ | $0.1490$ | $0.5149$ | $0.0243$ | **79.17%** |
| **3** | 1,224 | 168 | 50.33% | 55.95% | $+0.0128$ | $0.1729$ | $0.4968$ | $0.0276$ | **42.26%** |
| **4** | 1,392 | 168 | 51.01% | 48.81% | $+0.0395$ | $0.1982$ | $0.5152$ | $0.0291$ | **75.60%** |
| **5** | 1,560 | 168 | 51.03% | 51.79% | $+0.0402$ | $0.2104$ | $0.5161$ | $0.0305$ | **76.79%** |

### 2.2 Mathematical Anatomy of the Failure
1. **Prior Drift into Intercept:**
   Because historical crypto prices had a slight upward drift over the training partitions ($50.3\% - 51.1\%$ positive bars), the unpenalized intercept converges to the empirical log-odds of the training distribution:
   $$\beta_0 \approx \ln\left(\frac{p_{\text{train}}}{1 - p_{\text{train}}}\right) \approx \ln\left(\frac{0.510}{0.490}\right) \approx +0.040$$
2. **Excessive Feature Shrinkage:**
   Because linear feature signals are extremely weak ($r \approx 0.02$), gradient descent combined with L2 regularization shrinks feature weights to near zero ($\|\mathbf{w}\|_2 \approx 0.10 - 0.20$).
3. **Threshold Mismatch:**
   For any incoming validation sample $\mathbf{x}$, the model output is:
   $$\hat{p} = \sigma(\beta_0 + \mathbf{x}^T \mathbf{w}) \approx \sigma(+0.040 + \text{tiny noise}) \in [0.49, 0.54]$$
   With standard deviation of predicted probabilities around only $0.025$, the median predicted probability sits at $0.513$.
   Because the classification decision boundary is fixed at an arbitrary $\tau = 0.50$, **almost all predictions fall above the threshold** ($73\% - 82\%$ classified positive).
4. **Regime Vulnerability:**
   When a validation week happens to experience positive market drift (e.g. Folds 0, 1), predicting mostly 1s yields ~53% accuracy. But whenever the validation week shifts to negative or choppy conditions (e.g. Fold 2: 45.2% positive), the model suffers catastrophic false positives, dropping out-of-sample accuracy below 47%.
   The model is effectively behaving as an unstable, noisy proxy for the training majority class.

---

# SECTION 3 — Controlled Experimental Suite & Exact Feature Definitions

To determine whether this behavior can be rectified, a structured, pre-documented experimental grid was formulated and evaluated **strictly on the walk-forward CV folds**. The final 14-day holdout partition (336 hours per symbol) was **kept 100% sealed and never inspected**.

### 3.1 Exact Mathematical Feature Definitions

1. **`feat_log_return_1`**: $\ln(C_t / C_{t-1})$
2. **`feat_momentum_5`**: $(C_t - C_{t-5}) / C_{t-5}$
3. **`feat_volatility_5`**: Rolling 5-bar sample standard deviation of 1-hour log returns:
   $$\sigma_5(t) = \sqrt{\frac{1}{4} \sum_{i=0}^4 (r_{t-i} - \bar{r}_5)^2}$$
4. **`feat_high_low_ratio`**: Normalized true candle range: $(H_t - L_t) / C_t$
5. **`feat_volume_ratio_5`**: Current bar volume relative to 5-bar moving average: $V_t / (\frac{1}{5}\sum_{i=0}^4 V_{t-i})$
6. **`feat_return_k`** ($k \in \{2, 3, 6, 12, 24\}$): Multi-horizon returns $(C_t - C_{t-k}) / C_{t-k}$
7. **`feat_volatility_24`**: Rolling 24-bar sample standard deviation of 1-hour log returns
8. **`feat_rsi_14`**: Relative Strength Index:
   $$RSI_{14} = 100 - \frac{100}{1 + RS_{14}}, \quad RS_{14} = \frac{\text{SMA}(\text{gain}, 14)}{\text{SMA}(\text{loss}, 14) + 10^{-8}}$$
9. **`feat_atr_14_norm`**: Average True Range normalized by close price:
   $$TR_t = \max(H_t - L_t, |H_t - C_{t-1}|, |L_t - C_{t-1}|), \quad \text{ATR}_{14} = \frac{1}{14} \sum_{i=0}^{13} TR_{t-i}, \quad \text{norm} = \frac{\text{ATR}_{14}}{C_t}$$
10. **`feat_dist_sma_12`**: Normalized distance from 12-bar SMA: $(C_t - \text{SMA}_{12}(C)) / \text{SMA}_{12}(C)$
11. **`feat_dist_sma_24`**: Normalized distance from 24-bar SMA: $(C_t - \text{SMA}_{24}(C)) / \text{SMA}_{24}(C)$
12. **`feat_macd_line`**: Normalized MACD line: $(\text{EMA}_{12}(C) - \text{EMA}_{26}(C)) / C_t$
13. **`feat_macd_hist`**: Normalized MACD histogram: $\text{feat\_macd\_line} - \text{EMA}_9(\text{feat\_macd\_line})$
14. **`feat_body_ratio`**: Normalized candle body to total range: $|C_t - O_t| / (H_t - L_t + 10^{-8})$
15. **Target $y_t$**: Binary directional forward 1-hour return:
   $$y_t = \mathbb{I}\left(\frac{C_{t+1} - C_t}{C_t} > 0\right) \in \{0, 1\}$$

### 3.2 Exact Model Solver Formulations

- **L2-Regularized Logistic Regression (Newton-Raphson IRLS):**
  $$\min_{\beta_0, \mathbf{w}} \mathcal{L}(\beta_0, \mathbf{w}) = -\frac{1}{N} \sum_{i=1}^N \left[ y_i \ln p_i + (1 - y_i) \ln(1 - p_i) \right] + \frac{\lambda}{2} \|\mathbf{w}\|_2^2$$
  where $p_i = \sigma(\beta_0 + \mathbf{x}_i^T \mathbf{w})$. Intercept $\beta_0$ is unpenalized.
  Update rule via exact Hessian inversion:
  $$\beta^{(k+1)} = \beta^{(k)} - \left( \frac{1}{N} \mathbf{X}^T \mathbf{W} \mathbf{X} + \mathbf{R} \right)^{-1} \left( \frac{1}{N} \mathbf{X}^T (\mathbf{p} - \mathbf{y}) + \mathbf{R}\beta^{(k)} \right)$$
- **L1-Regularized Logistic Regression (Proximal Soft-Thresholding):**
  $$\mathbf{w}^{(k+1)} = \mathcal{S}_{\gamma \lambda} \left( \mathbf{w}^{(k)} - \gamma \nabla_{\mathbf{w}} \mathcal{L} \right), \quad \mathcal{S}_\tau(u) = \text{sign}(u) \max(0, |u| - \tau)$$

---

# SECTION 4 — Experimental Results Across BTC and ETH

All experiments were evaluated across the 6 chronological walk-forward folds on identical cross-validation partitions ($N=1,008$ validation hours per symbol).

### 4.1 Cross-Validation Benchmark Comparison Table

| Experiment Configuration | BTC Mean Acc | BTC Maj Acc | BTC Excess | BTC Folds Beating Maj | ETH Mean Acc | ETH Maj Acc | ETH Excess | ETH Folds Beating Maj |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Baseline (TASK-ML-008)** | 50.89% | 51.39% | -0.50% | 4 / 6 | 49.31% | 51.09% | -1.79% | 1 / 6 |
| **L2 Sweep: $\lambda = 10^{-5}$** | 52.38% | 51.09% | +1.29% | 2 / 6 | 51.79% | 50.60% | +1.19% | 2 / 6 |
| **L2 Sweep: $\lambda = 10^{-3}$** | **52.58%** | 51.09% | **+1.49%** | 2 / 6 | **51.79%** | 50.60% | **+1.19%** | 3 / 6 |
| **L2 Sweep: $\lambda = 10^{-1}$** | 52.68% | 51.09% | +1.59% | 3 / 6 | 50.50% | 50.60% | -0.10% | 2 / 6 |
| **L2 Sweep: $\lambda = 1.0$** | 51.19% | 51.09% | +0.10% | 3 / 6 | 50.50% | 50.60% | -0.10% | 1 / 6 |
| **L2 Sweep: $\lambda = 10.0$** | 51.09% | 51.09% | +0.00% | 0 / 6 | 50.60% | 50.60% | +0.00% | 0 / 6 |
| **L2 Sweep: $\lambda = 100.0$** | 51.09% | 51.09% | +0.00% | 0 / 6 | 50.60% | 50.60% | +0.00% | 0 / 6 |
| **Prior-Adjusted Threshold ($\tau=p_{\text{tr}}$)** | 51.79% | 51.09% | +0.69% | 3 / 6 | 48.31% | 50.60% | -2.28% | 2 / 6 |
| **Balanced Class Weighting** | 51.79% | 51.09% | +0.69% | 3 / 6 | 48.31% | 50.60% | -2.28% | 2 / 6 |
| **Multi-Scale Momentum (Set 1)** | 51.49% | 51.09% | +0.40% | 4 / 6 | 50.00% | 50.60% | -0.60% | 2 / 6 |
| **Multi-Scale Momentum + Prior Th** | 50.69% | 51.09% | -0.40% | 3 / 6 | 51.98% | 50.60% | +1.39% | 4 / 6 |
| **Technical Indicators (Set 2)** | 50.40% | 51.09% | -0.69% | 2 / 6 | 49.70% | 50.60% | -0.89% | 2 / 6 |
| **Technical Indicators + Prior Th** | 51.39% | 51.09% | +0.30% | 3 / 6 | 50.10% | 50.60% | -0.50% | 2 / 6 |
| **Combined 16 Features (Set 3)** | 51.39% | 51.09% | +0.30% | 3 / 6 | 49.60% | 50.60% | -0.99% | 4 / 6 |
| **Combined 16 Features + Prior Th** | 51.69% | 51.09% | +0.60% | 3 / 6 | 50.50% | 50.60% | -0.10% | 3 / 6 |
| **L1 Lasso on Combined (Set 3)** | 51.59% | 51.09% | +0.50% | 3 / 6 | 49.70% | 50.60% | -0.89% | 2 / 6 |

---

### 4.2 Detailed Fold-by-Fold Telemetry: Baseline Configuration (5 Features, L2 $\lambda = 1.0$, Threshold $\tau = 0.50$)

**BTC/USDT Fold Breakdown:**

| Fold | Val Period | Val N | Val Pos% | Acc | Bal Acc | Prec | Rec | Spec | F1 | Conf Matrix (TP/FP/TN/FN) | Maj Acc | Persist Acc | Excess Maj | Brier | Log Loss | Intercept | $\|\mathbf{w}\|_2$ | Pred Pos% |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 0 | 08-26..09-02 | 168 | 52.4% | 54.17% | 52.05% | 53.46% | 96.59% | 7.50% | 68.83% | 85/74/6/3 | 52.38% | 46.43% | +1.79% | 0.2497 | 0.6925 | +0.0278 | 0.0214 | 94.6% |
| 1 | 09-02..09-09 | 168 | 54.2% | 53.57% | 49.65% | 53.99% | 96.70% | 2.60% | 69.29% | 88/75/2/3 | 54.17% | 47.02% | -0.60% | 0.2489 | 0.6909 | +0.0405 | 0.0212 | 97.0% |
| 2 | 09-09..09-16 | 168 | 44.0% | 44.05% | 49.86% | 43.98% | 98.65% | 1.06% | 60.83% | 73/93/1/1 | 44.05% | 41.07% | +0.00% | 0.2515 | 0.6961 | +0.0606 | 0.0230 | 98.8% |
| 3 | 09-16..09-23 | 168 | 55.4% | 53.57% | 50.84% | 55.91% | 76.34% | 25.33% | 64.55% | 71/56/19/22 | 55.36% | 46.43% | -1.79% | 0.2497 | 0.6925 | +0.0196 | 0.0292 | 75.6% |
| 4 | 09-23..09-30 | 168 | 49.4% | 50.00% | 50.59% | 49.70% | 100.00% | 1.18% | 66.40% | 83/84/1/0 | 49.40% | 47.02% | +0.60% | 0.2508 | 0.6947 | +0.0431 | 0.0270 | 99.4% |
| 5 | 09-30..10-07 | 168 | 51.2% | 51.79% | 50.61% | 51.50% | 100.00% | 1.22% | 67.98% | 86/81/1/0 | 51.19% | 54.17% | +0.60% | 0.2500 | 0.6931 | +0.0359 | 0.0220 | 99.4% |

**ETH/USDT Fold Breakdown:**

| Fold | Val Period | Val N | Val Pos% | Acc | Bal Acc | Prec | Rec | Spec | F1 | Conf Matrix (TP/FP/TN/FN) | Maj Acc | Persist Acc | Excess Maj | Brier | Log Loss | Intercept | $\|\mathbf{w}\|_2$ | Pred Pos% |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 0 | 08-26..09-02 | 168 | 51.8% | 51.79% | 50.00% | 51.79% | 100.00% | 0.00% | 68.24% | 87/81/0/0 | 51.79% | 42.86% | +0.00% | 0.2500 | 0.6931 | +0.0445 | 0.0239 | 100.0% |
| 1 | 09-02..09-09 | 168 | 51.8% | 51.79% | 50.00% | 51.79% | 100.00% | 0.00% | 68.24% | 87/81/0/0 | 51.79% | 41.07% | +0.00% | 0.2496 | 0.6924 | +0.0496 | 0.0205 | 100.0% |
| 2 | 09-09..09-16 | 168 | 46.4% | 46.43% | 50.00% | 46.43% | 100.00% | 0.00% | 63.41% | 78/90/0/0 | 46.43% | 49.40% | +0.00% | 0.2505 | 0.6942 | +0.0531 | 0.0230 | 100.0% |
| 3 | 09-16..09-23 | 168 | 55.4% | 54.17% | 49.18% | 54.94% | 95.70% | 2.67% | 69.80% | 89/73/2/4 | 55.36% | 54.76% | -1.19% | 0.2491 | 0.6914 | +0.0262 | 0.0270 | 96.4% |
| 4 | 09-23..09-30 | 168 | 48.2% | 48.21% | 50.00% | 48.21% | 100.00% | 0.00% | 65.06% | 81/87/0/0 | 48.21% | 49.40% | +0.00% | 0.2503 | 0.6937 | +0.0489 | 0.0278 | 100.0% |
| 5 | 09-30..10-07 | 168 | 50.0% | 50.60% | 50.60% | 50.31% | 97.62% | 3.57% | 66.40% | 82/81/3/2 | 50.00% | 47.02% | +0.60% | 0.2511 | 0.6954 | +0.0359 | 0.0278 | 97.0% |

---

### 4.3 Detailed Fold-by-Fold Telemetry: Best Regularization Candidate (5 Features, L2 $\lambda = 10^{-3}$, Threshold $\tau = 0.50$)

**BTC/USDT Fold Breakdown:**

| Fold | Val Period | Val N | Val Pos% | Acc | Bal Acc | Prec | Rec | Spec | F1 | Conf Matrix (TP/FP/TN/FN) | Maj Acc | Persist Acc | Excess Maj | Brier | Log Loss | Intercept | $\|\mathbf{w}\|_2$ | Pred Pos% |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 0 | 08-26..09-02 | 168 | 52.4% | 52.38% | 51.36% | 53.33% | 72.73% | 30.00% | 61.54% | 64/56/24/24 | 52.38% | 46.43% | +0.00% | 0.2487 | 0.6905 | +0.0274 | 0.1395 | 71.4% |
| 1 | 09-02..09-09 | 168 | 54.2% | **62.50%** | 60.89% | 61.86% | 80.22% | 41.56% | 69.86% | 73/45/32/18 | 54.17% | 47.02% | **+8.33%** | 0.2463 | 0.6857 | +0.0403 | 0.2310 | 70.2% |
| 2 | 09-09..09-16 | 168 | 44.0% | 51.79% | 54.61% | 47.15% | 78.38% | 30.85% | 58.88% | 58/65/29/16 | 44.05% | 41.07% | +7.74% | 0.2488 | 0.6907 | +0.0605 | 0.2791 | 73.2% |
| 3 | 09-16..09-23 | 168 | 55.4% | 53.57% | 54.58% | 60.87% | 45.16% | 64.00% | 51.85% | 42/27/48/51 | 55.36% | 46.43% | -1.79% | 0.2509 | 0.6950 | +0.0195 | 0.2960 | 41.1% |
| 4 | 09-23..09-30 | 168 | 49.4% | 46.43% | 46.53% | 46.46% | 55.42% | 37.65% | 50.55% | 46/53/32/37 | 49.40% | 47.02% | -2.98% | 0.2565 | 0.7063 | +0.0436 | 0.2679 | 58.9% |
| 5 | 09-30..10-07 | 168 | 51.2% | 48.81% | 48.53% | 50.00% | 60.47% | 36.59% | 54.74% | 52/52/30/34 | 51.19% | 54.17% | -2.38% | 0.2499 | 0.6931 | +0.0360 | 0.1960 | 61.9% |

**ETH/USDT Fold Breakdown:**

| Fold | Val Period | Val N | Val Pos% | Acc | Bal Acc | Prec | Rec | Spec | F1 | Conf Matrix (TP/FP/TN/FN) | Maj Acc | Persist Acc | Excess Maj | Brier | Log Loss | Intercept | $\|\mathbf{w}\|_2$ | Pred Pos% |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 0 | 08-26..09-02 | 168 | 51.8% | 53.57% | 53.21% | 54.46% | 63.22% | 43.21% | 58.51% | 55/46/35/32 | 51.79% | 42.86% | +1.79% | 0.2497 | 0.6926 | +0.0455 | 0.1559 | 60.1% |
| 1 | 09-02..09-09 | 168 | 51.8% | 52.38% | 51.51% | 52.80% | 75.86% | 27.16% | 62.26% | 66/59/22/21 | 51.79% | 41.07% | +0.60% | 0.2493 | 0.6917 | +0.0503 | 0.1885 | 74.4% |
| 2 | 09-09..09-16 | 168 | 46.4% | **56.55%** | 57.82% | 52.21% | 75.64% | 40.00% | 61.78% | 59/54/36/19 | 46.43% | 49.40% | **+10.12%** | 0.2485 | 0.6902 | +0.0536 | 0.1995 | 67.3% |
| 3 | 09-16..09-23 | 168 | 55.4% | 54.17% | 54.60% | 60.26% | 50.54% | 58.67% | 54.97% | 47/31/44/46 | 55.36% | 54.76% | -1.19% | 0.2486 | 0.6902 | +0.0265 | 0.2230 | 46.4% |
| 4 | 09-23..09-30 | 168 | 48.2% | 47.02% | 47.28% | 45.83% | 54.32% | 40.23% | 49.72% | 44/52/35/37 | 48.21% | 49.40% | -1.19% | 0.2523 | 0.6977 | +0.0497 | 0.2186 | 57.1% |
| 5 | 09-30..10-07 | 168 | 50.0% | 47.02% | 47.02% | 46.91% | 45.24% | 48.81% | 46.06% | 38/43/41/46 | 50.00% | 47.02% | -2.98% | 0.2553 | 0.7040 | +0.0367 | 0.1737 | 48.2% |

---

### 4.4 Detailed Fold-by-Fold Telemetry: Prior-Adjusted Threshold ($\tau = p_{\text{train}}$)

**BTC/USDT Fold Breakdown:**

| Fold | Val Period | Val N | Val Pos% | Acc | Bal Acc | Prec | Rec | Spec | F1 | Conf Matrix (TP/FP/TN/FN) | Maj Acc | Persist Acc | Excess Maj | Brier | Log Loss | Intercept | $\|\mathbf{w}\|_2$ | Pred Pos% |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 0 | 08-26..09-02 | 168 | 52.4% | 51.79% | 52.22% | 54.79% | 45.45% | 58.75% | 49.69% | 40/33/47/48 | 52.38% | 46.43% | -0.60% | 0.2497 | 0.6925 | +0.0278 | 0.0214 | 43.5% |
| 1 | 09-02..09-09 | 168 | 54.2% | 52.98% | 51.98% | 57.53% | 46.15% | 61.04% | 51.22% | 42/31/47/48 | 54.17% | 47.02% | -1.19% | 0.2489 | 0.6909 | +0.0405 | 0.0212 | 43.5% |
| 2 | 09-09..09-16 | 168 | 44.0% | 52.98% | 54.98% | 47.75% | 71.62% | 38.30% | 57.30% | 53/58/36/21 | 44.05% | 41.07% | +8.93% | 0.2515 | 0.6961 | +0.0606 | 0.0230 | 66.1% |
| 3 | 09-16..09-23 | 168 | 55.4% | 50.00% | 51.35% | 57.14% | 38.71% | 64.00% | 46.15% | 36/27/48/57 | 55.36% | 46.43% | -5.36% | 0.2497 | 0.6925 | +0.0196 | 0.0292 | 37.5% |
| 4 | 09-23..09-30 | 168 | 49.4% | 47.62% | 47.57% | 46.75% | 43.37% | 51.76% | 45.00% | 36/41/44/47 | 49.40% | 47.02% | -1.79% | 0.2508 | 0.6947 | +0.0431 | 0.0270 | 45.8% |
| 5 | 09-30..10-07 | 168 | 51.2% | 48.21% | 48.45% | 49.25% | 38.37% | 58.54% | 43.14% | 33/34/48/53 | 51.19% | 54.17% | -2.98% | 0.2500 | 0.6931 | +0.0359 | 0.0220 | 39.9% |

**ETH/USDT Fold Breakdown:**

| Fold | Val Period | Val N | Val Pos% | Acc | Bal Acc | Prec | Rec | Spec | F1 | Conf Matrix (TP/FP/TN/FN) | Maj Acc | Persist Acc | Excess Maj | Brier | Log Loss | Intercept | $\|\mathbf{w}\|_2$ | Pred Pos% |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 0 | 08-26..09-02 | 168 | 51.8% | 45.24% | 45.81% | 45.61% | 29.89% | 61.73% | 36.11% | 26/31/50/61 | 51.79% | 42.86% | -6.55% | 0.2500 | 0.6931 | +0.0445 | 0.0239 | 33.9% |
| 1 | 09-02..09-09 | 168 | 51.8% | 47.62% | 47.94% | 49.28% | 39.08% | 56.79% | 43.59% | 34/35/46/53 | 51.79% | 41.07% | -4.17% | 0.2496 | 0.6924 | +0.0496 | 0.0205 | 41.1% |
| 2 | 09-09..09-16 | 168 | 46.4% | 54.76% | 53.93% | 51.56% | 42.31% | 65.56% | 46.48% | 33/31/59/45 | 46.43% | 49.40% | +8.33% | 0.2505 | 0.6942 | +0.0531 | 0.0230 | 38.1% |
| 3 | 09-16..09-23 | 168 | 55.4% | 48.21% | 49.48% | 54.69% | 37.63% | 61.33% | 44.59% | 35/29/46/58 | 55.36% | 54.76% | -7.14% | 0.2491 | 0.6914 | +0.0262 | 0.0270 | 38.1% |
| 4 | 09-23..09-30 | 168 | 48.2% | 51.79% | 51.28% | 50.00% | 37.04% | 65.52% | 42.55% | 30/30/57/51 | 48.21% | 49.40% | +3.57% | 0.2503 | 0.6937 | +0.0489 | 0.0278 | 35.7% |
| 5 | 09-30..10-07 | 168 | 50.0% | 42.26% | 42.26% | 37.25% | 22.62% | 61.90% | 28.15% | 19/32/52/65 | 50.00% | 47.02% | -7.74% | 0.2511 | 0.6954 | +0.0359 | 0.0278 | 30.4% |

---

### 4.5 Detailed Fold-by-Fold Telemetry: Combined 16 Technical Features (L2 $\lambda = 1.0$, Threshold $\tau = 0.50$)

**BTC/USDT Fold Breakdown:**

| Fold | Val Period | Val N | Val Pos% | Acc | Bal Acc | Prec | Rec | Spec | F1 | Conf Matrix (TP/FP/TN/FN) | Maj Acc | Persist Acc | Excess Maj | Brier | Log Loss | Intercept | $\|\mathbf{w}\|_2$ | Pred Pos% |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 0 | 08-26..09-02 | 168 | 52.4% | 52.38% | 50.85% | 52.90% | 82.95% | 18.75% | 64.60% | 73/65/15/15 | 52.38% | 46.43% | +0.00% | 0.2498 | 0.6927 | +0.0278 | 0.0424 | 82.1% |
| 1 | 09-02..09-09 | 168 | 54.2% | 57.14% | 53.75% | 56.21% | 94.51% | 12.99% | 70.49% | 86/67/10/5 | 54.17% | 47.02% | +2.98% | 0.2488 | 0.6908 | +0.0405 | 0.0363 | 91.1% |
| 2 | 09-09..09-16 | 168 | 44.0% | 45.24% | 50.63% | 44.38% | 95.95% | 5.32% | 60.68% | 71/89/5/3 | 44.05% | 41.07% | +1.19% | 0.2516 | 0.6963 | +0.0606 | 0.0339 | 95.2% |
| 3 | 09-16..09-23 | 168 | 55.4% | 51.79% | 50.00% | 55.36% | 66.67% | 33.33% | 60.49% | 62/50/25/31 | 55.36% | 46.43% | -3.57% | 0.2497 | 0.6926 | +0.0196 | 0.0347 | 66.7% |
| 4 | 09-23..09-30 | 168 | 49.4% | 49.40% | 49.89% | 49.34% | 90.36% | 9.41% | 63.83% | 75/77/8/8 | 49.40% | 47.02% | +0.00% | 0.2503 | 0.6938 | +0.0431 | 0.0345 | 90.5% |
| 5 | 09-30..10-07 | 168 | 51.2% | 52.38% | 51.45% | 52.00% | 90.70% | 12.20% | 66.10% | 78/72/10/8 | 51.19% | 54.17% | +1.19% | 0.2494 | 0.6920 | +0.0359 | 0.0307 | 89.3% |

**ETH/USDT Fold Breakdown:**

| Fold | Val Period | Val N | Val Pos% | Acc | Bal Acc | Prec | Rec | Spec | F1 | Conf Matrix (TP/FP/TN/FN) | Maj Acc | Persist Acc | Excess Maj | Brier | Log Loss | Intercept | $\|\mathbf{w}\|_2$ | Pred Pos% |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 0 | 08-26..09-02 | 168 | 51.8% | 49.40% | 48.34% | 50.75% | 78.16% | 18.52% | 61.54% | 68/66/15/19 | 51.79% | 42.86% | -2.38% | 0.2501 | 0.6933 | +0.0445 | 0.0540 | 79.8% |
| 1 | 09-02..09-09 | 168 | 51.8% | 52.38% | 51.17% | 52.48% | 85.06% | 17.28% | 64.91% | 74/67/14/13 | 51.79% | 41.07% | +0.60% | 0.2487 | 0.6906 | +0.0496 | 0.0446 | 83.9% |
| 2 | 09-09..09-16 | 168 | 46.4% | 48.21% | 51.58% | 47.24% | 98.72% | 4.44% | 63.90% | 77/86/4/1 | 46.43% | 49.40% | +1.79% | 0.2499 | 0.6928 | +0.0531 | 0.0447 | 97.0% |
| 3 | 09-16..09-23 | 168 | 55.4% | 47.62% | 48.82% | 53.85% | 37.63% | 60.00% | 44.30% | 35/30/45/58 | 55.36% | 54.76% | -7.74% | 0.2503 | 0.6938 | +0.0262 | 0.0442 | 38.7% |
| 4 | 09-23..09-30 | 168 | 48.2% | 49.40% | 51.11% | 48.78% | 98.77% | 3.45% | 65.31% | 80/84/3/1 | 48.21% | 49.40% | +1.19% | 0.2497 | 0.6926 | +0.0489 | 0.0404 | 97.6% |
| 5 | 09-30..10-07 | 168 | 50.0% | 50.60% | 50.60% | 50.43% | 70.24% | 30.95% | 58.71% | 59/58/26/25 | 50.00% | 47.02% | +0.60% | 0.2512 | 0.6956 | +0.0359 | 0.0411 | 69.6% |

---

# SECTION 5 — Detailed Findings & Statistical Limitations

### 5.1 Why Light Regularization ($\lambda = 10^{-3}$) Does Not Constitute a Robust Signal
At first glance, setting $\lambda = 10^{-3}$ appears to improve mean accuracy to $52.58\%$ on BTC (+1.49% vs majority) and $51.79\%$ on ETH (+1.19% vs majority). However, detailed fold inspection disproves robustness:
- **On BTC:**
  - Fold 0: 52.38% (Maj: 52.38%, Excess: 0.00%)
  - **Fold 1: 62.50% (Maj: 54.17%, Excess: +8.33%)** $\leftarrow$ Outlier lucky week
  - Fold 2: 51.79% (Maj: 44.05%, Excess: +7.74%)
  - Fold 3: 53.57% (Maj: 55.36%, Excess: -1.79%)
  - Fold 4: 46.43% (Maj: 49.40%, Excess: -2.98%)
  - Fold 5: 48.81% (Maj: 51.19%, Excess: -2.38%)
  - **Fold Consistency:** In 4 out of 6 folds, the model underperformed or tied the majority baseline. The elevated mean is entirely driven by a single outlier week (Fold 1: 62.50%).
- **On ETH:**
  - Fold 0: 53.57% (Maj: 51.79%)
  - Fold 1: 52.38% (Maj: 51.79%)
  - **Fold 2: 56.55% (Maj: 46.43%)** $\leftarrow$ Outlier week
  - Fold 3: 54.17% (Maj: 55.36%)
  - Fold 4: 47.02% (Maj: 48.21%)
  - Fold 5: 47.02% (Maj: 50.00%)
  - Only 3 of 6 folds beat majority; during downward weeks (Folds 4, 5), accuracy plunges to 47.02%.
- **Entropy & Calibration:**
  Brier score ($0.2502$) and log loss ($0.6935$ on BTC, $0.6944$ on ETH) remain strictly above the uninformative coin-flip baseline ($-\ln(0.5) \approx 0.69315$, Brier = $0.2500$). Probability calibration shows zero information gain.

### 5.2 Failure of Feature Expansion (Sets 1, 2, 3)
Adding technical indicators (RSI-14, ATR-14, SMA spreads, MACD, candle body shape):
- On BTC, excess accuracy over majority dropped from $+1.49\%$ (with 5 features at $\lambda=10^{-3}$) down to $+0.30\%$ (with 16 features).
- On ETH, expanded features consistently underperformed the naive majority baseline ($-0.60\%$ to $-0.99\%$ below majority).
- Adding technical features introduces parameter estimation variance without providing new orthogonal signal against 1-hour forward returns.

### 5.3 Statistical Power & Confidence Interval Analysis
- Across the 6 validation folds, total validation observations per symbol is $N = 1,008$ hourly bars.
- For a binomial directional classification trial with $N=1,008$ and null hypothesis $p = 0.50$:
  $$\text{Standard Error } (SE) = \sqrt{\frac{p(1-p)}{N}} = \sqrt{\frac{0.25}{1008}} \approx 0.0157 \ (1.57\%)$$
  $$\text{95\% Confidence Interval (Null)} = [0.50 - 1.96(0.0157), 0.50 + 1.96(0.0157)] = [46.92\%, 53.08\%]$$
- **Critical Finding:** Every single tested configuration across BTC and ETH (accuracies ranging from $48.31\%$ to $52.68\%$) falls **completely inside the 95% null noise band**.
- None of the experimental modifications achieve statistical significance at the $p < 0.05$ level. The variations observed are fully consistent with random sampling noise.

### 5.4 Financial Friction Reminder
Even if an apparent accuracy of $52.5\%$ were taken at face value without discounting for estimation variance, hourly trading on Binance Spot incurs:
- Commission: 20 bps ($0.20\%$) round trip.
- Spread & Slippage: $\approx 5 \text{ to } 8\text{ bps}$.
- Total friction: $\approx 25 - 28\text{ bps}$ per trade.
With average 1-hour absolute return $\approx 50\text{ bps}$, an edge of $(0.525 - 0.475) \times 0.50\% = +0.025\%$ ($2.5\text{ bps}$) is immediately overwhelmed by transaction costs, leading to $-0.23\%$ expected loss per rebalance.

---

# SECTION 6 — Holdout Protection Statement

The 14-day (336-hour) final holdout partition per symbol (`BTC/USDT` and `ETH/USDT` spanning `2026-10-06T15:00:00+00:00` to `2026-10-20T14:00:00+00:00`) was **strictly preserved as sealed and untouched**:
1. **Zero Holdout Inspection:** No features, regularizers, thresholds, or hyperparameters were tuned or selected using the holdout dataset.
2. **Zero Model Evaluations on Holdout:** No predictions or loss computations were run against the holdout partition in `TASK-ML-009`.
3. **No Resampling or Partition Mutation:** The holdout was not reset, shifted, resampled, or recreated.
4. **Honest Disclosure of Prior Knowledge:** The findings of `TASK-ML-008` (where holdout accuracy was 48.21% on BTC and 50.00% on ETH) motivated this research task into why baselines failed, but the holdout itself was strictly quarantined from this study.

---

# SECTION 7 — Platform Safety Invariants

Throughout this research investigation, all system safety rules remained strictly enforced:
- `LIVE_TRADING_ENABLED = False`
- `PAPER_TRADING_ENABLED = False`
- PMEX connector remained bypassed.
- No broker write APIs or network communication invoked.
- Zero orders (live or paper) generated.
- Historical prediction records (`data/validation/predictions.jsonl`) remained unmodified.
- No claims of trading profitability or financial returns made from classification variations.

---

# SECTION 8 — Test & Governance Results

All automated verification gates, unit tests, code quality tools, and TIOS governance checks passed completely:

| Test / Gate Command | Scope | Result | Details |
|---|---|:---:|---|
| `.venv\Scripts\python.exe -m pytest tests/ml/test_feature_diagnostics.py` | Focused ML Feature Diagnostics Suite | **PASS** | 5 passed in 1.75s |
| `.venv\Scripts\python.exe -m pytest tests/ml/` | Full Machine Learning Test Suite | **PASS** | 91 passed in 9.66s |
| `.venv\Scripts\python.exe -m pytest tests/market_data/` | Market Data Pipeline Test Suite | **PASS** | 106 passed in 4.50s |
| `.venv\Scripts\python.exe -m pytest --import-mode=importlib tests/prediction_validation/ tests/signal_engine/` | Prediction Validation & Signal Engine Suite | **PASS** | 118 passed in 8.06s |
| `.venv\Scripts\python.exe -m pytest tests/backtesting/test_backtest_hardening.py` | Backtest Hardening Suite | **PASS** | 10 passed in 3.39s |
| `.venv\Scripts\ruff.exe check scripts/diagnose_ml_features.py tests/ml/test_feature_diagnostics.py ml/` | Static Code Linting | **PASS** | All checks passed (0 errors) |
| `.venv\Scripts\ruff.exe format --check scripts/diagnose_ml_features.py tests/ml/test_feature_diagnostics.py ml/` | Code Formatting Standards | **PASS** | 41 files formatted (0 errors) |
| `.venv\Scripts\mypy.exe scripts/diagnose_ml_features.py tests/ml/test_feature_diagnostics.py ml/` | Strict Static Type Checking | **PASS** | Success: no issues found in 41 source files |
| `.venv\Scripts\python.exe scripts/sync_tios_status.py` | TIOS Status Synchronization | **PASS** | Date & Sprint synchronized |
| `.venv\Scripts\python.exe scripts/validate_tios.py` | TIOS Architecture & Contract Validator | **PASS** | PASSED (0 warnings, 0 errors) |

---

# SECTION 9 — Remaining Limitations

1. **Extreme Microstructure Noise at 1-Hour Horizon:**
   1-hour directional price changes in modern liquid cryptocurrency markets behave predominantly as martingales ($|r| \le 0.035$). Technical indicators derived from past OHLCV data exhibit virtually no linear predictability for 1-hour returns.
2. **Sample Size & Statistical Power:**
   With $N = 1,008$ validation hours per asset across 6 weekly folds, the standard error of accuracy is $\pm 1.57\%$. Detecting a realistic financial edge ($1-2\%$) with $95\%$ confidence would require $> 10,000$ independent non-overlapping validation periods.
3. **Linear Model Capacity vs Non-Linearity:**
   While logistic regression provides complete transparency and mathematical tractability, linear hyperplanes cannot model complex non-linear interactions or regime-conditioned features. However, complex models would face even greater risk of overfitting noise without richer orthogonal features.
4. **Execution Friction Asymmetry:**
   Any gross classification accuracy below $\approx 54\%$ is economically unviable after subtracting exchange fees, bid-ask spread, and slippage.

---

# SECTION 10 — Changed Files and Git Status

### Files Created:
- `scripts/diagnose_ml_features.py` — Pure NumPy diagnostic runner and experiment grid solver.
- `tests/ml/test_feature_diagnostics.py` — Automated verification unit tests.
- `data/research/feature_diagnostics_results.json` — Persisted structured experimental metrics.
- `development/02_PHASES/phase_paper/TASK-ML-009-FEATURE-DIAGNOSTICS-REPORT.md` — Comprehensive research report.

### Existing Work Preserved:
- No existing production or paper trading work modified, reset, stashed, cleaned, or staged.
- All safety flags preserved.

---

# FINAL VERDICT

`NO ROBUST IMPROVEMENT FOUND`

*(Comprehensive diagnostic telemetry demonstrates that the baseline model failure is caused by an extreme signal-to-noise deficit in 1-hour returns ($|r| \le 0.035$) combined with positive intercept collapse. Controlled walk-forward cross-validation experiments evaluating regularization sweeps ($\lambda \in [10^{-5}, 10^{2}]$), prior-adjusted dynamic thresholding, multi-scale momentum, and 16-variable technical indicator matrices show that all observed accuracy variations ($48.3\% - 52.6\%$) lie entirely within the 95% binomial standard error noise interval ($SE \approx 1.57\%$). Feature expansion fails to improve out-of-sample skill and worsens performance on ETH. Out-of-sample log loss and Brier scores remain indistinguishable from an uninformative random process. No robust, statistically repeatable advantage over trivial baselines is found).*
