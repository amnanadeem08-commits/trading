"""Durable append-only file validation store for predictions and outcomes."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from prediction_validation.contracts.outcome import ValidationOutcomeRecord
from prediction_validation.contracts.prediction import PredictionRecord
from prediction_validation.engine.store import PredictionValidationStore
from prediction_validation.exceptions import (
    PredictionImmutableError,
    PredictionNotFoundError,
    PredictionValidationStorageLockError,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CorruptedRecordInfo:
    """Diagnostic details of a corrupt or malformed line encountered during file store replay."""

    file_path: Path
    line_number: int
    raw_content: str
    error_message: str


class StorageProcessLock:
    """Safe cross-process file lock compatible with Windows and POSIX environments."""

    def __init__(
        self,
        lock_path: Path,
        *,
        timeout: float = 10.0,
        poll_interval: float = 0.05,
    ) -> None:
        self._lock_path = lock_path
        self._timeout = timeout
        self._poll_interval = poll_interval
        self._file: Any = None

    def acquire(self) -> None:
        start_time = time.monotonic()
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self._lock_path.open("a+b")

        while True:
            try:
                self._lock_file(self._file)
                return
            except (OSError, PermissionError, BlockingIOError) as exc:
                elapsed = time.monotonic() - start_time
                if elapsed >= self._timeout:
                    self._file.close()
                    self._file = None
                    msg = (
                        f"Failed to acquire cross-process store lock on {self._lock_path} "
                        f"after {self._timeout:.1f}s timeout."
                    )
                    raise PredictionValidationStorageLockError(msg) from exc
                time.sleep(self._poll_interval)

    def release(self) -> None:
        if self._file is not None:
            try:
                self._unlock_file(self._file)
            finally:
                self._file.close()
                self._file = None

    def _lock_file(self, file_obj: Any) -> None:
        if sys.platform == "win32":
            import msvcrt

            file_obj.seek(0)
            msvcrt.locking(file_obj.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file_obj.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_file(self, file_obj: Any) -> None:
        if sys.platform == "win32":
            import msvcrt

            file_obj.seek(0)
            msvcrt.locking(file_obj.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)

    def __enter__(self) -> StorageProcessLock:
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()


class FilePredictionValidationStore(PredictionValidationStore):
    """Durable append-only store for predictions and validation outcomes using JSONL files."""

    def __init__(
        self,
        base_dir: Path | str,
        *,
        max_predictions: int = 50_000,
        predictions_filename: str = "predictions.jsonl",
        outcomes_filename: str = "outcomes.jsonl",
        lock_timeout: float = 10.0,
    ) -> None:
        super().__init__(max_predictions=max_predictions)
        self._base_dir = Path(base_dir).resolve()
        self._predictions_path = self._base_dir / predictions_filename
        self._outcomes_path = self._base_dir / outcomes_filename
        self._lock_path = self._base_dir / ".store.lock"
        self._batch_lock_path = self._base_dir / ".batch.lock"
        self._process_lock = StorageProcessLock(self._lock_path, timeout=lock_timeout)
        self._corrupted_records: list[CorruptedRecordInfo] = []

        self._base_dir.mkdir(parents=True, exist_ok=True)
        with self._lock, self._process_lock:
            self._load_from_disk()

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    @property
    def predictions_path(self) -> Path:
        return self._predictions_path

    @property
    def outcomes_path(self) -> Path:
        return self._outcomes_path

    @property
    def corrupted_records(self) -> tuple[CorruptedRecordInfo, ...]:
        return tuple(self._corrupted_records)

    def lock(self, timeout_seconds: float = 10.0) -> StorageProcessLock:
        """Acquire a cross-process file lock context manager for this store."""
        return StorageProcessLock(self._batch_lock_path, timeout=timeout_seconds)

    def _load_from_disk(self) -> None:
        """Replay predictions and terminal outcomes from append-only JSONL files."""
        if self._predictions_path.exists():
            with self._predictions_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        prediction = PredictionRecord.model_validate_json(line)
                    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                        info = CorruptedRecordInfo(
                            file_path=self._predictions_path,
                            line_number=line_no,
                            raw_content=raw_line.rstrip("\r\n"),
                            error_message=str(exc),
                        )
                        self._corrupted_records.append(info)
                        logger.warning(
                            "Corrupted prediction record encountered at %s:%d: %s",
                            self._predictions_path,
                            line_no,
                            exc,
                        )
                        continue

                    existing = self._predictions_by_id.get(prediction.prediction_id)
                    if existing is not None:
                        if existing != prediction:
                            raise PredictionImmutableError(prediction.prediction_id)
                        continue

                    if len(self._predictions) >= self._max_predictions:
                        msg = f"Prediction store capacity exceeded: {self._max_predictions}"
                        raise ValueError(msg)

                    self._predictions.append(prediction)
                    self._predictions_by_id[prediction.prediction_id] = prediction

        if self._outcomes_path.exists():
            with self._outcomes_path.open(encoding="utf-8") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        outcome = ValidationOutcomeRecord.model_validate_json(line)
                    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                        info = CorruptedRecordInfo(
                            file_path=self._outcomes_path,
                            line_number=line_no,
                            raw_content=raw_line.rstrip("\r\n"),
                            error_message=str(exc),
                        )
                        self._corrupted_records.append(info)
                        logger.warning(
                            "Corrupted outcome record encountered at %s:%d: %s",
                            self._outcomes_path,
                            line_no,
                            exc,
                        )
                        continue

                    if outcome.prediction_id not in self._predictions_by_id:
                        raise PredictionNotFoundError(outcome.prediction_id)

                    existing_outcome = self._outcomes_by_prediction_id.get(outcome.prediction_id)
                    if existing_outcome is not None:
                        if existing_outcome != outcome:
                            raise PredictionImmutableError(outcome.prediction_id)
                        continue

                    self._outcomes.append(outcome)
                    self._outcomes_by_prediction_id[outcome.prediction_id] = outcome

    def _append_line_to_file(self, path: Path, line: str) -> None:
        """Append a serialized JSON line durably, ensuring newline separation after partials."""
        prefix = ""
        if path.exists() and path.stat().st_size > 0:
            with path.open("rb") as check_f:
                check_f.seek(-1, os.SEEK_END)
                last_byte = check_f.read(1)
                if last_byte != b"\n":
                    prefix = "\n"

        with path.open("a", encoding="utf-8") as f:
            if prefix:
                f.write(prefix)
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())

    def record_prediction(self, prediction: PredictionRecord) -> PredictionRecord:
        """Append a prediction; return existing record when prediction_id already recorded."""
        with self._lock, self._process_lock:
            existing = self._predictions_by_id.get(prediction.prediction_id)
            if existing is not None:
                if existing != prediction:
                    raise PredictionImmutableError(prediction.prediction_id)
                return existing

            if len(self._predictions) >= self._max_predictions:
                msg = f"Prediction store capacity exceeded: {self._max_predictions}"
                raise ValueError(msg)

            self._append_line_to_file(self._predictions_path, prediction.model_dump_json())
            self._predictions.append(prediction)
            self._predictions_by_id[prediction.prediction_id] = prediction
            return prediction

    def record_outcome(self, outcome: ValidationOutcomeRecord) -> ValidationOutcomeRecord:
        """Append an outcome; return existing outcome when prediction_id already validated."""
        with self._lock, self._process_lock:
            if outcome.prediction_id not in self._predictions_by_id:
                raise PredictionNotFoundError(outcome.prediction_id)

            existing = self._outcomes_by_prediction_id.get(outcome.prediction_id)
            if existing is not None:
                if existing != outcome:
                    raise PredictionImmutableError(outcome.prediction_id)
                return existing

            self._append_line_to_file(self._outcomes_path, outcome.model_dump_json())
            self._outcomes.append(outcome)
            self._outcomes_by_prediction_id[outcome.prediction_id] = outcome
            return outcome
