"""On-demand callable evaluation runner and CLI entry point for prediction validation."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
import sys
import time
from typing import Any

# Ensure repository root is in sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # type: ignore[import-untyped]  # noqa: E402

from market_data.adapters.connector_candle_adapter import (  # noqa: E402
    ConnectorCandleAdapter,
    normalize_timestamp_to_utc,
)
from market_data.exceptions import (  # noqa: E402
    CandleAdapterError,
    MarketNormalizationError,
)
from prediction_validation import (  # noqa: E402
    FilePredictionValidationStore,
    PredictionValidationConfig,
    PredictionValidationService,
    PredictionValidationSummary,
    ValidationOutcomeRecord,
    ValidationStatus,
    compute_prediction_validation_summary,
)
from signal_engine.validation.evaluation_runner import (  # noqa: E402
    CandleProvider,
    PredictionEvaluationRunner,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EvaluationRunResult:
    """Structured report returned by evaluate_stored_predictions."""

    as_of: datetime
    storage_dir: Path
    total_predictions: int
    due_predictions: int
    evaluated_count: int
    newly_evaluated_count: int
    skipped_count: int
    dry_run: bool
    outcomes: tuple[ValidationOutcomeRecord, ...]
    duration_seconds: float
    summary: PredictionValidationSummary | None = None
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Convert result into a JSON-serializable dictionary."""
        summary_dict = self.summary.model_dump() if self.summary is not None else None

        return {
            "as_of": self.as_of.isoformat(),
            "storage_dir": str(self.storage_dir),
            "total_predictions": self.total_predictions,
            "due_predictions": self.due_predictions,
            "evaluated_count": self.evaluated_count,
            "newly_evaluated_count": self.newly_evaluated_count,
            "skipped_count": self.skipped_count,
            "dry_run": self.dry_run,
            "duration_seconds": round(self.duration_seconds, 4),
            "summary": summary_dict,
            "outcomes": [
                {
                    "validation_id": o.validation_id,
                    "prediction_id": o.prediction_id,
                    "status": o.status.value,
                    "is_directionally_correct": o.is_directionally_correct,
                    "actual_price": o.actual_price,
                    "actual_move_pct": o.actual_move_pct,
                    "prediction_error_pct": o.prediction_error_pct,
                    "validated_at": o.validated_at.isoformat() if o.validated_at else None,
                }
                for o in self.outcomes
            ],
            "errors": list(self.errors),
        }


def _make_crypto_fetcher() -> Callable[..., pd.DataFrame]:
    """Create a safe Binance crypto DataFrame fetcher returning empty DataFrame on failure."""

    def _fetch(symbol: str, **kwargs: Any) -> pd.DataFrame:
        try:
            from connectors.binance_connector import fetch_ohlcv_df, get_exchange

            exchange = kwargs.get("exchange")
            if exchange is None:
                exchange = get_exchange()  # type: ignore[no-untyped-call]
            timeframe = kwargs.get("timeframe", "1h")
            limit = kwargs.get("limit", 100)
            return fetch_ohlcv_df(exchange, symbol, timeframe=timeframe, limit=limit)
        except Exception as exc:
            logger.warning("Failed to fetch crypto candles for '%s': %s", symbol, exc)
            return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

    return _fetch


def _make_psx_fetcher() -> Callable[..., pd.DataFrame]:
    """Create a safe PSX stock DataFrame fetcher returning empty DataFrame on failure."""

    def _fetch(symbol: str, **kwargs: Any) -> pd.DataFrame:
        try:
            from connectors.psx_connector import fetch_psx_ohlcv_df

            period = kwargs.get("period", "5d")
            interval = kwargs.get("interval", "1h")
            return fetch_psx_ohlcv_df(symbol, period=period, interval=interval)
        except Exception as exc:
            logger.warning("Failed to fetch PSX candles for '%s': %s", symbol, exc)
            return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

    return _fetch


def _make_pmex_fetcher() -> Callable[..., pd.DataFrame]:
    """Create a safe PMEX commodity DataFrame fetcher returning empty DataFrame on failure."""

    def _fetch(instrument: str, **kwargs: Any) -> pd.DataFrame:
        try:
            from connectors.pmex_connector import fetch_pmex_ohlcv_df

            period = kwargs.get("period", "5d")
            interval = kwargs.get("interval", "1h")
            return fetch_pmex_ohlcv_df(instrument, period=period, interval=interval)
        except Exception as exc:
            logger.warning("Failed to fetch PMEX candles for '%s': %s", instrument, exc)
            return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

    return _fetch


def build_offline_candle_adapter() -> ConnectorCandleAdapter:
    """Build an offline ConnectorCandleAdapter returning empty DataFrames for supported markets."""
    adapter = ConnectorCandleAdapter()

    def _empty(symbol: str, **kwargs: Any) -> pd.DataFrame:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

    for market_key in (
        "crypto",
        "crypto:binance",
        "binance",
        "psx",
        "psx:stocks",
        "pmex",
        "pmex:commodities",
    ):
        adapter.register_fetcher(market_key, _empty)
    return adapter


def build_default_candle_adapter() -> ConnectorCandleAdapter:
    """Build a ConnectorCandleAdapter wired to read-only connector fetchers.

    Registers fetchers for:
    - Crypto: 'crypto', 'crypto:binance', 'binance'
    - PSX: 'psx', 'psx:stocks'
    - PMEX: 'pmex', 'pmex:commodities'
    """
    adapter = ConnectorCandleAdapter()
    crypto_fetcher = _make_crypto_fetcher()
    psx_fetcher = _make_psx_fetcher()
    pmex_fetcher = _make_pmex_fetcher()

    for market_key in ("crypto", "crypto:binance", "binance"):
        adapter.register_fetcher(market_key, crypto_fetcher)
    for market_key in ("psx", "psx:stocks"):
        adapter.register_fetcher(market_key, psx_fetcher)
    for market_key in ("pmex", "pmex:commodities"):
        adapter.register_fetcher(market_key, pmex_fetcher)

    return adapter


def evaluate_stored_predictions(
    *,
    storage_dir: Path | str = "data/validation",
    as_of: datetime | None = None,
    pending_only: bool = True,
    market_filter: str | None = None,
    candle_provider: CandleProvider | None = None,
    dry_run: bool = False,
    config: PredictionValidationConfig | None = None,
    offline: bool = False,
) -> EvaluationRunResult:
    """Evaluate due predictions stored on disk against realized market data on-demand.

    Args:
        storage_dir: Path to directory containing predictions.jsonl and outcomes.jsonl.
        as_of: Evaluation cutoff timestamp. Defaults to current UTC time.
        pending_only: If True, only evaluates predictions that do not have terminal outcomes.
        market_filter: Optional substring or full market_id filter (e.g. 'crypto', 'psx').
        candle_provider: Optional custom candle provider callable. If None, builds default
                         ConnectorCandleAdapter (or offline adapter if offline is True).
        dry_run: If True, calculates due predictions without writing terminal outcomes to disk.
        config: Optional custom validation configuration.
        offline: If True and candle_provider is None, does not wire network connectors.

    Returns:
        EvaluationRunResult containing counts, outcomes, duration, and full validation summary.
    """
    start_time = time.monotonic()
    storage_path = Path(storage_dir).resolve()
    eval_as_of = normalize_timestamp_to_utc(as_of) if as_of is not None else datetime.now(UTC)

    store = FilePredictionValidationStore(base_dir=storage_path)
    service = PredictionValidationService(store=store, config=config)

    resolved_candle_provider = candle_provider
    if resolved_candle_provider is None:
        if offline:
            resolved_candle_provider = build_offline_candle_adapter()
        else:
            resolved_candle_provider = build_default_candle_adapter()

    runner = PredictionEvaluationRunner(
        validation_service=service,
        candle_provider=resolved_candle_provider,
    )

    all_preds = store.list_predictions()
    total_predictions = len(all_preds)

    # Determine due predictions
    due_predictions = runner.get_due_predictions(as_of=eval_as_of, pending_only=pending_only)
    if market_filter:
        norm_filter = market_filter.strip().lower()
        due_predictions = tuple(
            p
            for p in due_predictions
            if p.market_id.strip().lower() == norm_filter
            or p.market_id.strip().lower().startswith(norm_filter)
        )

    due_count = len(due_predictions)

    if dry_run:
        elapsed = time.monotonic() - start_time
        summary = compute_prediction_validation_summary(
            store.list_predictions(),
            store.list_outcomes(),
            config=config,
        )
        return EvaluationRunResult(
            as_of=eval_as_of,
            storage_dir=storage_path,
            total_predictions=total_predictions,
            due_predictions=due_count,
            evaluated_count=0,
            newly_evaluated_count=0,
            skipped_count=0,
            dry_run=True,
            outcomes=(),
            duration_seconds=elapsed,
            summary=summary,
        )

    # Evaluate due predictions with terminal immutability
    existing_terminal_ids = {
        o.prediction_id for o in store.list_outcomes() if o.status != ValidationStatus.PENDING
    }

    outcomes: list[ValidationOutcomeRecord] = []
    for pred in due_predictions:
        # Check existing terminal outcome for immutability
        existing = store.get_outcome(pred.prediction_id)
        if existing is not None and existing.status != ValidationStatus.PENDING:
            outcomes.append(existing)
            continue

        try:
            raw_candles = resolved_candle_provider(
                pred.symbol_id,
                pred.market_id,
                pred.predicted_at,
                eval_as_of,
            )
        except CandleAdapterError as exc:
            logger.warning(
                "Candle provider error for %s in %s: %s", pred.symbol_id, pred.market_id, exc
            )
            raw_candles = ()

        # Filter for look-ahead safety: only candles at or before as_of
        safe_candles = [c for c in raw_candles if c.timestamp <= eval_as_of]

        outcome = service.evaluate_prediction(
            pred.prediction_id,
            safe_candles,
            as_of=eval_as_of,
        )
        outcomes.append(outcome)

    newly_evaluated = [
        o
        for o in outcomes
        if o.prediction_id not in existing_terminal_ids and o.status != ValidationStatus.PENDING
    ]
    newly_evaluated_count = len(newly_evaluated)
    skipped_count = len(outcomes) - newly_evaluated_count

    elapsed = time.monotonic() - start_time
    summary = compute_prediction_validation_summary(
        store.list_predictions(),
        store.list_outcomes(),
        config=config,
    )

    return EvaluationRunResult(
        as_of=eval_as_of,
        storage_dir=storage_path,
        total_predictions=total_predictions,
        due_predictions=due_count,
        evaluated_count=len(outcomes),
        newly_evaluated_count=newly_evaluated_count,
        skipped_count=skipped_count,
        dry_run=False,
        outcomes=tuple(outcomes),
        duration_seconds=elapsed,
        summary=summary,
    )


def build_parser() -> argparse.ArgumentParser:
    """Construct CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="On-demand callable evaluation runner for stored predictions against realized market data.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--storage-dir",
        type=str,
        default=os.getenv("PREDICTION_VALIDATION_STORAGE_DIR", "data/validation"),
        help="Path to directory containing predictions.jsonl and outcomes.jsonl",
    )
    parser.add_argument(
        "--as-of",
        type=str,
        default=None,
        help="Evaluation cutoff timestamp (ISO 8601, e.g. '2026-10-24T00:00:00Z'). Defaults to UTC now.",
    )
    parser.add_argument(
        "--pending-only",
        action="store_true",
        default=True,
        help="Only evaluate predictions with PENDING outcome status (default: True).",
    )
    parser.add_argument(
        "--all",
        action="store_false",
        dest="pending_only",
        help="Include all due predictions (skips already terminal outcomes without re-evaluating).",
    )
    parser.add_argument(
        "--market",
        type=str,
        default=None,
        help="Filter predictions by market identifier (e.g. 'crypto', 'psx', 'pmex').",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Inspect and report due predictions without writing terminal outcomes to disk.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        default=False,
        help="Run in offline mode without attempting live connector network calls.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured JSON to stdout instead of formatted text.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=False,
        help="Display verbose line-by-line outcome logs.",
    )
    return parser


def format_report_text(result: EvaluationRunResult, *, verbose: bool = False) -> str:
    """Format an EvaluationRunResult into human-readable text."""
    lines: list[str] = [
        "=" * 60,
        "PREDICTION EVALUATION REPORT",
        "=" * 60,
        f"Storage directory:   {result.storage_dir}",
        f"As-of cutoff:        {result.as_of.isoformat()}",
        f"Dry run:             {result.dry_run}",
        f"Total in store:      {result.total_predictions}",
        f"Due predictions:     {result.due_predictions}",
        f"Evaluated:           {result.evaluated_count}",
        f"  - Newly evaluated: {result.newly_evaluated_count}",
        f"  - Terminal/Skipped:{result.skipped_count}",
        f"Duration:            {result.duration_seconds:.3f}s",
        "-" * 60,
    ]

    if result.summary is not None:
        acc_str = (
            f"{result.summary.directional_accuracy * 100:.1f}%"
            if result.summary.directional_accuracy is not None
            else "N/A"
        )
        lines.extend([
            "Outcome Summary:",
            f"  - Validated:             {result.summary.validated}",
            f"  - Directionally correct: {result.summary.correct}",
            f"  - Directional accuracy:  {acc_str}",
            f"  - Expired:               {result.summary.expired}",
            f"  - Insufficient data:     {result.summary.insufficient_data}",
            f"  - Invalid:               {result.summary.invalid}",
        ])

    if verbose and result.outcomes:
        lines.extend(["-" * 60, "Outcomes Detail:"])
        for o in result.outcomes:
            correct_str = (
                "CORRECT"
                if o.is_directionally_correct is True
                else ("INCORRECT" if o.is_directionally_correct is False else "N/A")
            )
            price_str = f"actual_price={o.actual_price:.4f}" if o.actual_price is not None else "no_price"
            lines.append(
                f"  [{o.status.value}] id={o.prediction_id} {correct_str} {price_str}"
            )

    lines.append("=" * 60)
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for evaluation runner.

    Returns:
        0 on success, non-zero on failure.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    parsed_as_of: datetime | None = None
    if args.as_of:
        try:
            parsed_as_of = normalize_timestamp_to_utc(args.as_of)
        except (MarketNormalizationError, ValueError) as exc:
            print(f"Error: Invalid --as-of timestamp '{args.as_of}': {exc}", file=sys.stderr)
            return 1

    try:
        result = evaluate_stored_predictions(
            storage_dir=args.storage_dir,
            as_of=parsed_as_of,
            pending_only=args.pending_only,
            market_filter=args.market,
            dry_run=args.dry_run,
            offline=args.offline,
        )
    except Exception as exc:
        print(f"Error during prediction evaluation: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(format_report_text(result, verbose=args.verbose))

    return 0


if __name__ == "__main__":
    sys.exit(main())
