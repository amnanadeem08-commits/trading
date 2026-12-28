"""Multi-factor strategy ranking engine."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

from winning_trader.exceptions import StrategyRankingError
from winning_trader.ranking.ranked_strategy import RankedStrategy


class StrategyRanker:
    """Configurable multi-factor strategy ranking engine."""

    def __init__(
        self,
        *,
        config_path: Path | str | None = None,
        min_score_threshold: float | None = None,
        weights: dict[str, float] | None = None,
    ) -> None:
        self.min_score_threshold = 0.50
        self.weights = {
            "regime_compatibility": 0.30,
            "reward_to_risk": 0.25,
            "signal_confidence": 0.25,
            "risk_assessment": 0.20,
            "ml_confirmation": 0.15,
            "nlp_confirmation": 0.10,
        }

        if config_path is not None:
            self._load_config(Path(config_path))
        else:
            default_cfg = Path("config/winning_trader.yaml")
            if default_cfg.exists():
                self._load_config(default_cfg)

        if min_score_threshold is not None:
            self.min_score_threshold = min_score_threshold
        if weights is not None:
            self.weights = dict(weights)

    def _load_config(self, path: Path) -> None:
        try:
            with path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if isinstance(data, dict) and "ranking" in data:
                cfg = data["ranking"]
                self.min_score_threshold = float(cfg.get("min_score_threshold", self.min_score_threshold))
                if "weights" in cfg and isinstance(cfg["weights"], dict):
                    for k, v in cfg["weights"].items():
                        self.weights[k] = float(v)
        except Exception:
            pass

    def _normalize_weights(self) -> None:
        total = sum(self.weights.values())
        if total <= 0:
            raise StrategyRankingError(f"Sum of ranking weights must be positive, got {total}")
        self.weights = {k: v / total for k, v in self.weights.items()}

    def score_candidate(
        self,
        *,
        regime_compatible: bool,
        reward_to_risk: float,
        signal_confidence: float,
        risk_approved: bool,
        risk_score: float = 1.0,
        strategy_outcome: str | None = None,
        ml_payload: Any | None = None,
        nlp_payload: Any | None = None,
    ) -> tuple[float, dict[str, float], str | None]:
        """Compute composite score and individual components for a candidate."""
        # Hard fail gate if regime is not compatible or risk rejected
        regime_score = 1.0 if regime_compatible else 0.0

        # Normalize reward_to_risk: R:R >= 3.0 gives 1.0, 1.5 gives 0.5, < 1.0 gives 0.0
        rr_score = max(0.0, min(1.0, (reward_to_risk - 1.0) / 2.0)) if reward_to_risk > 1.0 else 0.0

        # Confidence: clamp 0.0 to 1.0
        conf_score = max(0.0, min(1.0, signal_confidence))

        # Risk score: 0 if not approved, else scaled by risk_score
        r_score = max(0.0, min(1.0, risk_score)) if risk_approved else 0.0

        active_components: dict[str, float] = {
            "regime_compatibility": regime_score,
            "reward_to_risk": rr_score,
            "signal_confidence": conf_score,
            "risk_assessment": r_score,
        }

        # Step A: Evaluate ML Confirmation
        ml_score: float | None = None
        if ml_payload is not None:
            ml_status = getattr(ml_payload, "status", None)
            if ml_status == "AVAILABLE":
                ml_dir = str(getattr(ml_payload, "direction", "") or "").upper()
                ml_conf = float(getattr(ml_payload, "confidence", 0.5) or 0.5)
                outcome = str(strategy_outcome or "").upper()

                if outcome in ("BUY", "LONG"):
                    if ml_dir in ("BUY", "LONG"):
                        ml_score = max(0.60, min(1.0, ml_conf))
                    elif ml_dir in ("SELL", "SHORT"):
                        ml_score = 0.0  # Strong contradiction penalty
                    else:
                        ml_score = 0.50
                elif outcome in ("SELL", "SHORT", "EXIT"):
                    if ml_dir in ("SELL", "SHORT"):
                        ml_score = max(0.60, min(1.0, ml_conf))
                    elif ml_dir in ("BUY", "LONG"):
                        ml_score = 0.0  # Strong contradiction penalty
                    else:
                        ml_score = 0.50
                else:
                    ml_score = 0.50

        if ml_score is not None:
            active_components["ml_confirmation"] = ml_score

        # Step B: Evaluate Financial NLP Sentiment Confirmation
        nlp_score: float | None = None
        if nlp_payload is not None:
            nlp_status = getattr(nlp_payload, "status", None)
            if nlp_status == "AVAILABLE":
                s_score = getattr(nlp_payload, "sentiment_score", None)
                outcome = str(strategy_outcome or "").upper()

                if s_score is not None:
                    # s_score is in [-1.0, +1.0]
                    if outcome in ("BUY", "LONG"):
                        nlp_score = max(0.0, min(1.0, (s_score + 1.0) / 2.0))
                    elif outcome in ("SELL", "SHORT", "EXIT"):
                        nlp_score = max(0.0, min(1.0, (1.0 - s_score) / 2.0))
                    else:
                        nlp_score = 0.50

        if nlp_score is not None:
            active_components["nlp_confirmation"] = nlp_score

        # Dynamic Fallback Normalization: renormalize active component weights
        active_weight_sum = sum(self.weights.get(k, 0.0) for k in active_components)
        if active_weight_sum <= 0:
            active_weight_sum = 1.0

        composite = sum(
            active_components[k] * (self.weights.get(k, 0.0) / active_weight_sum)
            for k in active_components
        )
        composite = max(0.0, min(1.0, composite))

        rejection_reason: str | None = None
        if not regime_compatible:
            rejection_reason = "Strategy is incompatible with the detected market regime"
        elif not risk_approved:
            rejection_reason = "Strategy failed risk management assessment"
        elif composite < self.min_score_threshold:
            rejection_reason = (
                f"Composite ranking score {composite:.2f} is below minimum threshold {self.min_score_threshold:.2f}"
            )

        return composite, active_components, rejection_reason

    def rank(
        self,
        candidates: Sequence[dict[str, Any]],
    ) -> tuple[RankedStrategy, ...]:
        """Rank candidates by composite score and assign rank numbers."""
        scored: list[RankedStrategy] = []

        for c in candidates:
            strat_id = str(c.get("strategy_id", "unknown"))
            strat_name = str(c.get("strategy_name", strat_id))
            regime_comp = bool(c.get("regime_compatible", True))
            rr = float(c.get("reward_to_risk", 1.5))
            conf = float(c.get("signal_confidence", 0.5))
            risk_appr = bool(c.get("risk_approved", True))
            risk_sc = float(c.get("risk_score", 1.0))
            meta = dict(c.get("metadata", {}))

            strat_outcome = c.get("strategy_outcome", meta.get("outcome"))
            ml_p = c.get("ml_payload")
            nlp_p = c.get("nlp_payload")

            composite, comp_scores, rej = self.score_candidate(
                regime_compatible=regime_comp,
                reward_to_risk=rr,
                signal_confidence=conf,
                risk_approved=risk_appr,
                risk_score=risk_sc,
                strategy_outcome=strat_outcome,
                ml_payload=ml_p,
                nlp_payload=nlp_p,
            )

            is_appr = rej is None and composite >= self.min_score_threshold

            scored.append(
                RankedStrategy(
                    strategy_id=strat_id,
                    strategy_name=strat_name,
                    composite_score=round(composite, 4),
                    component_scores={k: round(v, 4) for k, v in comp_scores.items()},
                    is_approved=is_appr,
                    rejection_reason=rej,
                    metadata=meta,
                )
            )

        # Sort descending by composite score, then approved first
        scored.sort(key=lambda s: (s.is_approved, s.composite_score), reverse=True)

        # Assign ranks
        ranked = [
            s.model_copy(update={"rank": i + 1})
            for i, s in enumerate(scored)
        ]
        return tuple(ranked)
