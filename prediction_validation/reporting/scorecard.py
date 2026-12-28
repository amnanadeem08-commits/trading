"""Deterministic multi-horizon performance and calibration scorecard generator (TASK-VALIDATION-005)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any

from models.common import PlatformModel, UTCDateTime, utc_now
from prediction_validation.contracts.outcome import ValidationOutcomeRecord, ValidationStatus
from prediction_validation.contracts.prediction import PredictionRecord


def _safe_div(num: float, den: float) -> float | None:
    if den == 0.0:
        return None
    return num / den


def _safe_mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


class MarketScorecard(PlatformModel):
    """Segmented validation performance scorecard for a specific market."""

    market_id: str
    total_predictions: int = 0
    validated_count: int = 0
    correct_count: int = 0
    incorrect_count: int = 0
    expired_count: int = 0
    insufficient_data_count: int = 0
    accuracy: float | None = None
    win_rate_pct: float | None = None
    brier_score: float | None = None
    mape: float | None = None
    average_confidence: float | None = None


class HorizonScorecard(PlatformModel):
    """Segmented validation performance scorecard for a specific prediction horizon."""

    horizon: str
    total_predictions: int = 0
    validated_count: int = 0
    correct_count: int = 0
    incorrect_count: int = 0
    accuracy: float | None = None
    win_rate_pct: float | None = None
    brier_score: float | None = None
    mape: float | None = None


class SourceScorecard(PlatformModel):
    """Segmented validation performance scorecard for a specific signal or model source."""

    source: str
    total_predictions: int = 0
    validated_count: int = 0
    correct_count: int = 0
    incorrect_count: int = 0
    accuracy: float | None = None
    win_rate_pct: float | None = None
    brier_score: float | None = None
    mape: float | None = None


class ValidationScorecard(PlatformModel):
    """Multi-horizon performance and calibration scorecard."""

    generated_at: UTCDateTime
    as_of: UTCDateTime
    total_predictions: int = 0
    pending_count: int = 0
    validated_count: int = 0
    expired_count: int = 0
    insufficient_data_count: int = 0
    invalid_count: int = 0
    correct_count: int = 0
    incorrect_count: int = 0
    overall_accuracy: float | None = None
    overall_win_rate_pct: float | None = None
    overall_brier_score: float | None = None
    overall_mape: float | None = None
    win_loss_ratio: float | None = None
    by_market: dict[str, MarketScorecard] = {}
    by_horizon: dict[str, HorizonScorecard] = {}
    by_source: dict[str, SourceScorecard] = {}

    def to_dict(self) -> dict[str, Any]:
        """Convert scorecard into a JSON-serializable dictionary."""
        return self.model_dump()

    def to_json(self, indent: int = 2) -> str:
        """Serialize scorecard to JSON string."""
        return json.dumps(self.to_dict(), default=str, indent=indent)

    def to_markdown(self) -> str:
        """Render a readable GitHub-flavored Markdown performance report."""
        lines: list[str] = [
            "# Validation Performance & Calibration Scorecard",
            "",
            f"- **Generated At:** `{self.generated_at.isoformat()}`",
            f"- **As Of:** `{self.as_of.isoformat()}`",
            f"- **Total Tracked Predictions:** {self.total_predictions}",
            "",
            "## Overall Performance",
            "",
            "| Metric | Value |",
            "|---|---|",
            f"| Total Validated | {self.validated_count} |",
            f"| Directionally Correct | {self.correct_count} |",
            f"| Directionally Incorrect | {self.incorrect_count} |",
            f"| Expired / Timed Out | {self.expired_count} |",
            f"| Insufficient Market Data | {self.insufficient_data_count} |",
            f"| Directional Accuracy | {f'{self.overall_accuracy * 100:.2f}%' if self.overall_accuracy is not None else 'N/A'} |",
            f"| Win Rate | {f'{self.overall_win_rate_pct:.2f}%' if self.overall_win_rate_pct is not None else 'N/A'} |",
            f"| Win/Loss Ratio | {f'{self.win_loss_ratio:.2f}' if self.win_loss_ratio is not None else 'N/A'} |",
            f"| Brier Calibration Score | {f'{self.overall_brier_score:.4f}' if self.overall_brier_score is not None else 'N/A'} |",
            f"| Mean Absolute Pct Error (MAPE) | {f'{self.overall_mape:.2f}%' if self.overall_mape is not None else 'N/A'} |",
            "",
            "## Performance by Market",
            "",
            "| Market | Total | Validated | Correct | Accuracy | Win Rate | Brier | MAPE |",
            "|---|---|---|---|---|---|---|---|",
        ]

        for m_id, m in sorted(self.by_market.items()):
            acc = f"{m.accuracy * 100:.1f}%" if m.accuracy is not None else "N/A"
            wr = f"{m.win_rate_pct:.1f}%" if m.win_rate_pct is not None else "N/A"
            br = f"{m.brier_score:.4f}" if m.brier_score is not None else "N/A"
            ma = f"{m.mape:.2f}%" if m.mape is not None else "N/A"
            lines.append(
                f"| `{m_id}` | {m.total_predictions} | {m.validated_count} | {m.correct_count} | {acc} | {wr} | {br} | {ma} |"
            )

        lines.extend([
            "",
            "## Performance by Horizon",
            "",
            "| Horizon | Total | Validated | Correct | Accuracy | Win Rate | Brier | MAPE |",
            "|---|---|---|---|---|---|---|---|",
        ])

        for h_id, h in sorted(self.by_horizon.items()):
            acc = f"{h.accuracy * 100:.1f}%" if h.accuracy is not None else "N/A"
            wr = f"{h.win_rate_pct:.1f}%" if h.win_rate_pct is not None else "N/A"
            br = f"{h.brier_score:.4f}" if h.brier_score is not None else "N/A"
            ma = f"{h.mape:.2f}%" if h.mape is not None else "N/A"
            lines.append(
                f"| `{h_id}` | {h.total_predictions} | {h.validated_count} | {h.correct_count} | {acc} | {wr} | {br} | {ma} |"
            )

        lines.extend([
            "",
            "## Performance by Signal Source",
            "",
            "| Model / Strategy Source | Total | Validated | Correct | Accuracy | Win Rate | Brier | MAPE |",
            "|---|---|---|---|---|---|---|---|",
        ])

        for s_id, s in sorted(self.by_source.items()):
            acc = f"{s.accuracy * 100:.1f}%" if s.accuracy is not None else "N/A"
            wr = f"{s.win_rate_pct:.1f}%" if s.win_rate_pct is not None else "N/A"
            br = f"{s.brier_score:.4f}" if s.brier_score is not None else "N/A"
            ma = f"{s.mape:.2f}%" if s.mape is not None else "N/A"
            lines.append(
                f"| `{s_id}` | {s.total_predictions} | {s.validated_count} | {s.correct_count} | {acc} | {wr} | {br} | {ma} |"
            )

        lines.append("")
        return "\n".join(lines)

    def save(self, json_path: Path | str, markdown_path: Path | str | None = None) -> None:
        """Save scorecard to JSON and optional Markdown files."""
        j_path = Path(json_path)
        j_path.parent.mkdir(parents=True, exist_ok=True)
        j_path.write_text(self.to_json(), encoding="utf-8")

        if markdown_path is not None:
            m_path = Path(markdown_path)
            m_path.parent.mkdir(parents=True, exist_ok=True)
            m_path.write_text(self.to_markdown(), encoding="utf-8")


class ValidationScorecardGenerator:
    """Computes aggregated and segmented calibration metrics from predictions and outcomes."""

    @classmethod
    def generate(
        cls,
        predictions: Sequence[PredictionRecord],
        outcomes: Sequence[ValidationOutcomeRecord],
        *,
        as_of: datetime | None = None,
    ) -> ValidationScorecard:
        """Compute scorecard across predictions and their outcomes."""
        eval_as_of = as_of if as_of is not None else utc_now()
        if eval_as_of.tzinfo is None:
            eval_as_of = eval_as_of.replace(tzinfo=UTC)

        outcome_by_id = {o.prediction_id: o for o in outcomes}

        # Overall counters
        pending_count = 0
        validated_count = 0
        expired_count = 0
        insufficient_data_count = 0
        invalid_count = 0
        correct_count = 0
        incorrect_count = 0

        overall_brier_terms: list[float] = []
        overall_mapes: list[float] = []

        # Segmentation collectors
        market_stats: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "total": 0,
                "validated": 0,
                "correct": 0,
                "incorrect": 0,
                "expired": 0,
                "insufficient": 0,
                "brier_terms": [],
                "mapes": [],
                "confidences": [],
            }
        )

        horizon_stats: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "total": 0,
                "validated": 0,
                "correct": 0,
                "incorrect": 0,
                "brier_terms": [],
                "mapes": [],
            }
        )

        source_stats: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "total": 0,
                "validated": 0,
                "correct": 0,
                "incorrect": 0,
                "brier_terms": [],
                "mapes": [],
            }
        )

        for pred in predictions:
            m_stat = market_stats[pred.market_id]
            h_stat = horizon_stats[pred.timeframe]
            s_stat = source_stats[pred.model_reference]

            m_stat["total"] += 1
            h_stat["total"] += 1
            s_stat["total"] += 1
            m_stat["confidences"].append(pred.confidence)

            outcome = outcome_by_id.get(pred.prediction_id)
            if outcome is None or outcome.status == ValidationStatus.PENDING:
                pending_count += 1
                continue

            if outcome.status == ValidationStatus.VALIDATED:
                validated_count += 1
                m_stat["validated"] += 1
                h_stat["validated"] += 1
                s_stat["validated"] += 1

                if outcome.is_directionally_correct is not None:
                    y = 1.0 if outcome.is_directionally_correct else 0.0
                    brier_term = (pred.confidence - y) ** 2
                    overall_brier_terms.append(brier_term)
                    m_stat["brier_terms"].append(brier_term)
                    h_stat["brier_terms"].append(brier_term)
                    s_stat["brier_terms"].append(brier_term)

                    if outcome.is_directionally_correct:
                        correct_count += 1
                        m_stat["correct"] += 1
                        h_stat["correct"] += 1
                        s_stat["correct"] += 1
                    else:
                        incorrect_count += 1
                        m_stat["incorrect"] += 1
                        h_stat["incorrect"] += 1
                        s_stat["incorrect"] += 1

                if outcome.prediction_error_pct is not None:
                    overall_mapes.append(outcome.prediction_error_pct)
                    m_stat["mapes"].append(outcome.prediction_error_pct)
                    h_stat["mapes"].append(outcome.prediction_error_pct)
                    s_stat["mapes"].append(outcome.prediction_error_pct)

            elif outcome.status == ValidationStatus.EXPIRED:
                expired_count += 1
                m_stat["expired"] += 1
            elif outcome.status == ValidationStatus.INSUFFICIENT_DATA:
                insufficient_data_count += 1
                m_stat["insufficient"] += 1
            elif outcome.status == ValidationStatus.INVALID:
                invalid_count += 1

        # Calculate overall metrics
        decided = correct_count + incorrect_count
        overall_accuracy = _safe_div(float(correct_count), float(decided))
        overall_win_rate_pct = overall_accuracy * 100.0 if overall_accuracy is not None else None
        overall_brier = _safe_mean(overall_brier_terms)
        overall_mape = _safe_mean(overall_mapes)

        win_loss_ratio: float | None = None
        if incorrect_count > 0:
            win_loss_ratio = correct_count / incorrect_count
        elif correct_count > 0:
            win_loss_ratio = float(correct_count)

        # Build by_market
        by_market: dict[str, MarketScorecard] = {}
        for m_id, m in market_stats.items():
            m_decided = m["correct"] + m["incorrect"]
            m_acc = _safe_div(float(m["correct"]), float(m_decided))
            by_market[m_id] = MarketScorecard(
                market_id=m_id,
                total_predictions=m["total"],
                validated_count=m["validated"],
                correct_count=m["correct"],
                incorrect_count=m["incorrect"],
                expired_count=m["expired"],
                insufficient_data_count=m["insufficient"],
                accuracy=m_acc,
                win_rate_pct=m_acc * 100.0 if m_acc is not None else None,
                brier_score=_safe_mean(m["brier_terms"]),
                mape=_safe_mean(m["mapes"]),
                average_confidence=_safe_mean(m["confidences"]),
            )

        # Build by_horizon
        by_horizon: dict[str, HorizonScorecard] = {}
        for h_id, h in horizon_stats.items():
            h_decided = h["correct"] + h["incorrect"]
            h_acc = _safe_div(float(h["correct"]), float(h_decided))
            by_horizon[h_id] = HorizonScorecard(
                horizon=h_id,
                total_predictions=h["total"],
                validated_count=h["validated"],
                correct_count=h["correct"],
                incorrect_count=h["incorrect"],
                accuracy=h_acc,
                win_rate_pct=h_acc * 100.0 if h_acc is not None else None,
                brier_score=_safe_mean(h["brier_terms"]),
                mape=_safe_mean(h["mapes"]),
            )

        # Build by_source
        by_source: dict[str, SourceScorecard] = {}
        for s_id, s in source_stats.items():
            s_decided = s["correct"] + s["incorrect"]
            s_acc = _safe_div(float(s["correct"]), float(s_decided))
            by_source[s_id] = SourceScorecard(
                source=s_id,
                total_predictions=s["total"],
                validated_count=s["validated"],
                correct_count=s["correct"],
                incorrect_count=s["incorrect"],
                accuracy=s_acc,
                win_rate_pct=s_acc * 100.0 if s_acc is not None else None,
                brier_score=_safe_mean(s["brier_terms"]),
                mape=_safe_mean(s["mapes"]),
            )

        return ValidationScorecard(
            generated_at=utc_now(),
            as_of=eval_as_of,
            total_predictions=len(predictions),
            pending_count=pending_count,
            validated_count=validated_count,
            expired_count=expired_count,
            insufficient_data_count=insufficient_data_count,
            invalid_count=invalid_count,
            correct_count=correct_count,
            incorrect_count=incorrect_count,
            overall_accuracy=overall_accuracy,
            overall_win_rate_pct=overall_win_rate_pct,
            overall_brier_score=overall_brier,
            overall_mape=overall_mape,
            win_loss_ratio=win_loss_ratio,
            by_market=by_market,
            by_horizon=by_horizon,
            by_source=by_source,
        )
