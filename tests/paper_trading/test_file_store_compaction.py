"""Automated tests for FilePaperTradingStore transaction-log compaction."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from paper_trading.exceptions import PaperStorageError
from paper_trading.storage.file_store import FilePaperTradingStore
from tests.paper_trading.test_file_store_transaction_atomicity import _run_transaction


def _committed_store(tmp_path: Path) -> FilePaperTradingStore:
    store = FilePaperTradingStore(base_dir=tmp_path)
    _run_transaction(store)
    return store


def test_compaction_removes_committed_entries_and_reload_keeps_records(tmp_path: Path) -> None:
    store = _committed_store(tmp_path)

    removed = store.compact_transaction_log()
    assert removed > 0

    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert len(reloaded.list_orders()) == 1
    assert len(reloaded.list_fills()) == 1
    assert len(reloaded.list_positions()) == 1
    assert len(reloaded.list_pnl_entries()) == 1
    assert len(reloaded.list_journal_entries()) == 1
    assert all(t.get("status") != "committed" for t in reloaded._transaction_log)


def test_compaction_is_idempotent(tmp_path: Path) -> None:
    store = _committed_store(tmp_path)
    first = store.compact_transaction_log()
    second = store.compact_transaction_log()
    assert first > 0
    assert second == 0


def test_compaction_preserves_uncommitted_started_entry(tmp_path: Path) -> None:
    store = FilePaperTradingStore(base_dir=tmp_path)
    _run_transaction(store, fail_name="orders.jsonl")

    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert any(t.get("status") == "started" for t in reloaded._transaction_log)

    removed = reloaded.compact_transaction_log()
    assert removed == 0

    reloaded_again = FilePaperTradingStore(base_dir=tmp_path)
    assert any(t.get("status") == "started" for t in reloaded_again._transaction_log)
    assert len(reloaded_again.list_orders()) == 0


def test_compaction_failure_during_temp_write_keeps_original_log(tmp_path: Path) -> None:
    store = _committed_store(tmp_path)

    orig_open = Path.open

    def mock_open(self, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if str(self).endswith(".tmp") and "w" in str(mode):
            raise OSError("simulated temp write failure")
        return orig_open(self, *args, **kwargs)

    with patch.object(Path, "open", mock_open), pytest.raises((OSError, PaperStorageError)):
        store.compact_transaction_log()

    tmp_file = store._transactions_path.with_name(store._transactions_path.name + ".tmp")
    if tmp_file.exists():
        tmp_file.unlink()
    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert len(reloaded._transaction_log) == 2


def test_compaction_failure_during_fsync_keeps_original_log(tmp_path: Path) -> None:
    store = _committed_store(tmp_path)

    with (
        patch("os.fsync", side_effect=OSError("simulated fsync failure")),
        pytest.raises((OSError, PaperStorageError)),
    ):
        store.compact_transaction_log()

    tmp_file = store._transactions_path.with_name(store._transactions_path.name + ".tmp")
    if tmp_file.exists():
        tmp_file.unlink()
    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert len(reloaded._transaction_log) == 2


def test_compaction_failure_during_replace_keeps_original_log(tmp_path: Path) -> None:
    store = _committed_store(tmp_path)

    with (
        patch("os.replace", side_effect=OSError("simulated replace failure")),
        pytest.raises((OSError, PaperStorageError)),
    ):
        store.compact_transaction_log()

    tmp_file = store._transactions_path.with_name(store._transactions_path.name + ".tmp")
    # The temp file may remain when replace fails; remove it for cleanliness.
    if tmp_file.exists():
        tmp_file.unlink()
    reloaded = FilePaperTradingStore(base_dir=tmp_path)
    assert len(reloaded._transaction_log) == 2
