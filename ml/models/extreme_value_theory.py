"""TASK-ML-014: Extreme Value Theory (EVT) Peaks Over Threshold (POT) Modeling.

Implements:
1. Peaks Over Threshold (POT) with Generalized Pareto Distribution (GPD).
2. Pure NumPy Probability Weighted Moments (PWM), Method of Moments (MOM),
   and Profile Likelihood parameter estimation.
3. Diagnostic stability checks and effective degrees of freedom sample size adequacy analysis.
4. Out-of-sample tail Value-at-Risk (VaR_alpha) and extreme event coverage evaluation.

Strictly research-only; zero trading execution or live broker integration.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ml.exceptions import (
    InsufficientSamplesError,
    ModelNotFittedError,
)


@dataclass(frozen=True)
class GPDParameters:
    """Fitted Generalized Pareto Distribution parameter estimates and diagnostics."""

    xi: float  # Shape parameter (xi > 0: heavy-tailed Fréchet; xi = 0: Gumbel; xi < 0: Weibull)
    sigma: float  # Scale parameter (sigma > 0)
    threshold: float  # Exceedance threshold u
    n_exceedances: int  # Raw count of exceedances in training set
    effective_n_exceedances: float  # N_u / H accounting for multi-step target overlap
    adequate_sample: bool  # True if effective_n_exceedances >= 20, False otherwise
    converged: bool  # True if estimation converged to regular parameter domain


@dataclass(frozen=True)
class EVTTailResult:
    """Out-of-sample evaluation of EVT tail risk forecasts."""

    alpha: float
    var_threshold: float
    exceedance_rate_oos: float
    extreme_event_coverage: float
    conformal_band_width: float
    evt_band_width: float


class PeaksOverThresholdEVT:
    """Peaks Over Threshold (POT) Generalized Pareto Distribution model."""

    def __init__(
        self,
        threshold_quantile: float = 0.90,
        min_effective_samples: float = 15.0,
    ) -> None:
        if not (0.50 < threshold_quantile < 1.0):
            raise ValueError(f"Threshold quantile must be in (0.5, 1.0), got {threshold_quantile}")
        self.threshold_quantile = threshold_quantile
        self.min_effective_samples = min_effective_samples

        self.params_: GPDParameters | None = None
        self.is_fitted_: bool = False
        self.n_train_: int = 0

    def fit(
        self,
        y_train: np.ndarray,
        horizon: int = 4,
    ) -> PeaksOverThresholdEVT:
        """Fit GPD parameters strictly on training observations."""
        self.n_train_ = len(y_train)
        if self.n_train_ < 50:
            raise InsufficientSamplesError(
                f"Need at least 50 training observations for EVT, got {self.n_train_}"
            )

        u = float(np.percentile(y_train, self.threshold_quantile * 100.0))
        exceedances = y_train[y_train > u] - u
        n_u = len(exceedances)

        if n_u < 5:
            raise InsufficientSamplesError(
                f"Too few exceedances ({n_u}) above threshold {u:.6f} to fit GPD."
            )

        eff_n_u = float(n_u) / float(max(1, horizon))
        adequate = eff_n_u >= self.min_effective_samples

        # 1. Method of Moments (MOM) Initial Estimate
        y_bar = float(np.mean(exceedances))
        s2 = float(np.var(exceedances, ddof=1))
        if s2 > 0.0:
            xi_mom = 0.5 * (1.0 - (y_bar**2 / s2))
            sigma_mom = 0.5 * y_bar * (1.0 + (y_bar**2 / s2))
        else:
            xi_mom = 0.0
            sigma_mom = max(1e-6, y_bar)

        # 2. Probability Weighted Moments (PWM)
        y_sorted = np.sort(exceedances)
        ranks = np.arange(1, n_u + 1)
        weights = 1.0 - (ranks - 0.35) / float(n_u)
        t_pwm = float(np.mean(weights * y_sorted))
        denom = y_bar - 2.0 * t_pwm

        xi_pwm = 1.0 - (y_bar / denom) if denom > 0.0 else xi_mom

        # 3. Profile Likelihood Refinement over admissible region
        best_ll = -float("inf")
        best_xi = xi_pwm if -0.4 <= xi_pwm <= 0.6 else xi_mom
        best_sig = sigma_mom
        converged = False

        # Grid search over shape xi in [-0.4, 0.6] and scale multiplier in [0.6, 1.8]
        for candidate_xi in np.linspace(-0.4, 0.6, 21):
            for sig_mult in np.linspace(0.6, 1.8, 25):
                candidate_sig = sig_mult * y_bar
                if candidate_sig <= 0.0:
                    continue
                terms = 1.0 + candidate_xi * exceedances / candidate_sig
                if np.all(terms > 0.0):
                    if abs(candidate_xi) < 1e-4:
                        ll = (
                            -float(n_u) * math.log(candidate_sig)
                            - float(np.sum(exceedances)) / candidate_sig
                        )
                    else:
                        ll = -float(n_u) * math.log(candidate_sig) - (
                            1.0 + 1.0 / candidate_xi
                        ) * float(np.sum(np.log(terms)))

                    if ll > best_ll:
                        best_ll = ll
                        best_xi = float(candidate_xi)
                        best_sig = float(candidate_sig)
                        converged = True

        # Clamp shape to regular domain to prevent boundary breakdown
        final_xi = float(np.clip(best_xi, -0.49, 0.80))
        final_sig = max(1e-6, float(best_sig))

        self.params_ = GPDParameters(
            xi=final_xi,
            sigma=final_sig,
            threshold=u,
            n_exceedances=n_u,
            effective_n_exceedances=eff_n_u,
            adequate_sample=adequate,
            converged=converged,
        )
        self.is_fitted_ = True
        return self

    def predict_var(self, alpha: float = 0.95) -> float:
        """Compute the extreme tail quantile (Value-at-Risk) at confidence level alpha."""
        if not self.is_fitted_ or self.params_ is None:
            raise ModelNotFittedError("PeaksOverThresholdEVT is not fitted.")

        if not (self.threshold_quantile <= alpha < 1.0):
            raise ValueError(
                f"Alpha must be between threshold_quantile {self.threshold_quantile} "
                f"and 1.0, got {alpha}"
            )

        u = self.params_.threshold
        xi = self.params_.xi
        sig = self.params_.sigma
        n = float(self.n_train_)
        n_u = float(self.params_.n_exceedances)

        # Scale factor for tail exceedance probability
        tail_prob_ratio = (n / n_u) * (1.0 - alpha)

        if abs(xi) < 1e-5:
            # Exponential tail limit (xi -> 0)
            excess = -sig * math.log(tail_prob_ratio)
        else:
            excess = (sig / xi) * ((tail_prob_ratio ** (-xi)) - 1.0)

        return float(u + excess)

    def evaluate_out_of_sample(
        self,
        y_val: np.ndarray,
        conformal_upper_band: np.ndarray,
        alpha: float = 0.95,
        extreme_quantile: float = 90.0,
    ) -> EVTTailResult:
        """Evaluate out-of-sample tail coverage and compare with conformal prediction bands."""
        var_q = self.predict_var(alpha=alpha)

        # Fraction of validation samples exceeding EVT threshold
        exceedances = y_val > var_q
        exceedance_rate = float(np.mean(exceedances))

        # Extreme event coverage: fraction of top 10% volatility bounded by EVT VaR
        extreme_thresh = float(np.percentile(y_val, extreme_quantile))
        extreme_mask = y_val >= extreme_thresh
        extreme_cov = float(np.mean(y_val[extreme_mask] <= var_q)) if np.any(extreme_mask) else 1.0

        conformal_mean_width = float(np.mean(conformal_upper_band))
        evt_width = var_q

        return EVTTailResult(
            alpha=alpha,
            var_threshold=var_q,
            exceedance_rate_oos=exceedance_rate,
            extreme_event_coverage=extreme_cov,
            conformal_band_width=conformal_mean_width,
            evt_band_width=evt_width,
        )
