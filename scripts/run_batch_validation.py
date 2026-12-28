"""Headless batch validation runner script and CLI entrypoint (TASK-VALIDATION-005).

Scans durable prediction store for due predictions across markets, evaluates them against
realized candle data, records immutable outcomes, and outputs multi-horizon calibration scorecards.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import logging
from pathlib import Path
import sys
from typing import Any

# Ensure repository root is in sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from market_data.adapters.connector_candle_adapter import (  # noqa: E402
    ConnectorCandleAdapter,
    normalize_timestamp_to_utc,
)
from prediction_validation import (  # noqa: E402
    BatchValidationOrchestrator,
    BatchValidationRunResult,
    FilePredictionValidationStore,
    PredictionValidationConfig,
    ValidationScorecardGenerator,
)
from scripts.evaluate_predictions import (  # noqa: E402
    _make_crypto_fetcher,
    _make_pmex_fetcher,
    _make_psx_fetcher,
    build_offline_candle_adapter,
)

logger = logging.getLogger("run_batch_validation")


def build_batch_candle_adapter(*, offline: bool = False) -> ConnectorCandleAdapter:
    """Build a ConnectorCandleAdapter wired for batch validation across all supported markets."""
    if offline:
        return build_offline_candle_adapter()

    adapter = ConnectorCandleAdapter()
    crypto_fetcher = _make_crypto_fetcher()
    psx_fetcher = _make_psx_fetcher()
    pmex_fetcher = _make_pmex_fetcher()

    for market_key in ("crypto", "crypto:binance", "binance", "binance_spot"):
        adapter.register_fetcher(market_key, crypto_fetcher)
    for market_key in ("psx", "psx:stocks"):
        adapter.register_fetcher(market_key, psx_fetcher)
    for market_key in ("pmex", "pmex:commodities"):
        adapter.register_fetcher(market_key, pmex_fetcher)

    return adapter


def run_batch_validation(
    *,
    storage_dir: Path | str = "data/validation",
    as_of: datetime | None = None,
    pending_only: bool = True,
    market_filter: str | None = None,
    dry_run: bool = False,
    offline: bool = False,
    max_evaluations: int | None = None,
    lock_timeout_seconds: float = 10.0,
    output_scorecard: Path | str | None = None,
    output_markdown: Path | str | None = None,
) -> BatchValidationRunResult:
    """Execute batch validation run programmatically."""
    store_path = Path(storage_dir).resolve()
    eval_as_of = normalize_timestamp_to_utc(as_of) if as_of is not None else datetime.now(UTC)

    store = FilePredictionValidationStore(base_dir=store_path)
    candle_adapter = build_batch_candle_adapter(offline=offline)

    orchestrator = BatchValidationOrchestrator(
        store=store,
        candle_provider=candle_adapter,
        config=PredictionValidationConfig(),
    )

    result = orchestrator.run_batch(
        as_of=eval_as_of,
        pending_only=pending_only,
        market_filter=market_filter,
        dry_run=dry_run,
        max_evaluations=max_evaluations,
        lock_timeout_seconds=lock_timeout_seconds,
    )

    # If scorecard output requested, generate and save scorecard
    if output_scorecard or output_markdown:
        predictions = store.list_predictions()
        outcomes = store.list_outcomes()
        scorecard = ValidationScorecardGenerator.generate(
            predictions,
            outcomes,
            as_of=eval_as_of,
        )
        scorecard.save(
            json_path=output_scorecard or (store_path / "scorecard_latest.json"),
            markdown_path=output_markdown,
        )

    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Automated batch validation orchestrator for durable predictions."
    )
    parser.add_argument(
        "--storage-dir",
        type=str,
        default="data/validation",
        help="Path to prediction validation directory containing predictions.jsonl.",
    )
    parser.add_argument(
        "--as-of",
        type=str,
        default=None,
        help="Evaluation timestamp in ISO 8601 format (default: current UTC time).",
    )
    parser.add_argument(
        "--market-filter",
        type=str,
        default=None,
        help="Optional filter by market ID substring (e.g. 'binance', 'psx', 'pmex').",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Evaluate all due predictions including those with pending outcomes.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate outcome evaluations in memory without writing outcomes to disk.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run without hitting remote network connectors (uses empty mock candles).",
    )
    parser.add_argument(
        "--max-evals",
        type=int,
        default=None,
        help="Maximum number of due predictions to evaluate in this batch run.",
    )
    parser.add_argument(
        "--lock-timeout",
        type=float,
        default=10.0,
        help="Timeout in seconds for acquiring the store process lock.",
    )
    parser.add_argument(
        "--output-scorecard",
        type=str,
        default=None,
        help="Optional destination path for generated scorecard JSON file.",
    )
    parser.add_argument(
        "--output-markdown",
        type=str,
        default=None,
        help="Optional destination path for generated scorecard Markdown report.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose DEBUG logging.",
    )

    args = parser.parse_args()

    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=log_level, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    as_of_dt: datetime | None = None
    if args.as_of:
        try:
            as_of_dt = datetime.fromisoformat(args.as_of)
        except ValueError:
            logger.error("Invalid ISO 8601 timestamp for --as-of: %s", args.as_of)
            return 1

    try:
        result = run_batch_validation(
            storage_dir=args.storage_dir,
            as_of=as_of_dt,
            pending_only=not args.all,
            market_filter=args.market_filter,
            dry_run=args.dry_run,
            offline=args.offline,
            max_evaluations=args.max_evals,
            lock_timeout_seconds=args.lock_timeout,
            output_scorecard=args.output_scorecard,
            output_markdown=args.output_markdown,
        )

        print("\n" + "=" * 60)
        print("Batch validation completed successfully.")
        print(f"As of:                 {result.as_of.isoformat()}")
        print(f"Total predictions:     {result.total_predictions}")
        print(f"Due predictions:       {result.due_predictions}")
        print(f"Evaluated count:       {result.evaluated_count}")
        print(f"Newly evaluated:       {result.newly_evaluated_count}")
        print(f"Skipped count:         {result.skipped_count}")
        print(f"Dry run:               {result.dry_run}")
        print(f"Duration:              {result.duration_seconds:.4f}s")
        if result.errors:
            print(f"Errors encountered:    {len(result.errors)}")
            for err in result.errors:
                print(f"  - {err}")
        print("=" * 60 + "\n")
        return 0
    except Exception as exc:
        logger.exception("Batch validation execution failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
