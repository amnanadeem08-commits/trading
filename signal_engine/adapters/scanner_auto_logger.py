"""Production auto-logger wiring scanner results to durable prediction validation store."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.file_store import FilePredictionValidationStore
from prediction_validation.engine.store import PredictionValidationStore
from signal_engine.adapters.scanner_signal_mapper import map_scanner_dict
from signal_engine.exceptions import ScannerMappingError
from signal_engine.validation.prediction_bridge import (
    DEFAULT_VALIDATION_HORIZONS,
    HorizonConfig,
    bridge_signal_to_predictions,
)

logger = logging.getLogger(__name__)


def auto_log_scanner_results(
    records: Sequence[Mapping[str, Any]] | Any,
    *,
    storage_dir: Path | str | None = None,
    store: PredictionValidationStore | None = None,
    default_timeframe: str = "1h",
    default_market_id: str | None = None,
    horizons: Sequence[HorizonConfig] = DEFAULT_VALIDATION_HORIZONS,
) -> tuple[PredictionRecord, ...]:
    """Deterministically map and persist eligible scanner results into durable validation store.

    Guarantees:
    - Never mutates input records or DataFrames.
    - Idempotent: repeated scans of the same underlying signal do not create duplicate
      entries in durable predictions.jsonl.
    - Fail-safe but observable: mapping or disk persistence errors log structured warnings/errors
      with symbol and market context and never crash or raise exceptions to the scanner.
    - Never reports a prediction as persisted if store write failed.
    - Non-directional HOLD or status rows are safely bypassed without error.
    - Uses PREDICTION_VALIDATION_STORAGE_DIR (default: data/validation).

    Args:
        records: Scanner output rows as DataFrame, list of dicts, or sequence of mappings.
        storage_dir: Optional override path for storage directory.
        store: Optional pre-configured PredictionValidationStore instance.
        default_timeframe: Standard timeframe interval for predictions (default '1h').
        default_market_id: Fallback market identifier if not present (e.g. 'crypto', 'psx', 'pmex').
        horizons: Evaluation horizon configs. Defaults to 1h, 4h, 24h.

    Returns:
        Tuple of PredictionRecord instances that were successfully persisted or confirmed in store.
    """
    if records is None:
        return ()

    # Convert DataFrame without mutating original
    if hasattr(records, "to_dict"):
        if hasattr(records, "empty") and records.empty:
            return ()
        try:
            row_items: Sequence[Any] = records.to_dict(orient="records")
        except Exception as exc:
            logger.warning("Scanner auto-logging failed to convert DataFrame to records: %s", exc)
            return ()
    elif isinstance(records, Sequence):
        if not records:
            return ()
        row_items = records
    else:
        logger.warning(
            "Scanner auto-logging received unsupported records container type: %s",
            type(records).__name__,
        )
        return ()

    # Resolve store
    resolved_store: PredictionValidationStore
    if store is not None:
        resolved_store = store
    else:
        target_dir = Path(
            storage_dir or os.getenv("PREDICTION_VALIDATION_STORAGE_DIR", "data/validation")
        ).resolve()
        try:
            resolved_store = FilePredictionValidationStore(base_dir=target_dir)
        except Exception as exc:
            logger.error(
                "Scanner auto-logging failed to initialize FilePredictionValidationStore at %s: %s",
                target_dir,
                exc,
            )
            return ()

    persisted: list[PredictionRecord] = []

    for row in row_items:
        if not isinstance(row, Mapping):
            logger.warning(
                "Scanner auto-logging skipped non-mapping row of type %s",
                type(row).__name__,
            )
            continue

        sym = str(
            row.get("symbol")
            or row.get("symbol_id")
            or row.get("ticker")
            or row.get("instrument")
            or "UNKNOWN"
        ).strip()
        mkt = str(
            row.get("market_id")
            or row.get("market")
            or row.get("exchange")
            or default_market_id
            or "UNKNOWN"
        ).strip()

        # 1. Map row to ExplainableSignal
        try:
            signal = map_scanner_dict(row, default_market_id=default_market_id)
        except ScannerMappingError as exc:
            logger.warning(
                "Scanner auto-logging skipped unmappable row (symbol=%s, market=%s): %s",
                sym,
                mkt,
                exc,
            )
            continue
        except Exception as exc:
            logger.warning(
                "Scanner auto-logging error mapping row (symbol=%s, market=%s): %s",
                sym,
                mkt,
                exc,
            )
            continue

        # 2. Bridge signal to PredictionRecord instances
        try:
            preds = bridge_signal_to_predictions(
                signal,
                timeframe=default_timeframe,
                horizons=horizons,
            )
        except Exception as exc:
            logger.warning(
                "Scanner auto-logging failed bridging to predictions (sym=%s, mkt=%s, id=%s): %s",
                signal.symbol_id,
                signal.market_id,
                signal.signal_id,
                exc,
            )
            continue

        if not preds:
            # Normal for non-directional signals (HOLD)
            continue

        # 3. Persist predictions into store
        for pred in preds:
            try:
                recorded = resolved_store.record_prediction(pred)
                persisted.append(recorded)
            except Exception as exc:
                logger.error(
                    "Scanner auto-logging failed to record pred %s (sym=%s, mkt=%s): %s",
                    pred.prediction_id,
                    pred.symbol_id,
                    pred.market_id,
                    exc,
                )
                # Fail-safe: do not include failed write in persisted list

    return tuple(persisted)
