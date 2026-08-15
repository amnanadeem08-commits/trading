from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event, Lock, Thread
import time
from typing import Any, Callable


@dataclass(frozen=True)
class SnapshotPolicy:
    ttl_seconds: float
    stale_while_revalidate: bool = True
    refresh_interval_seconds: float | None = None


@dataclass(frozen=True)
class SnapshotMetadata:
    cache_key: str
    cached: bool
    stale: bool
    refresh_in_progress: bool
    generated_at: float | None
    age_seconds: float | None
    ttl_seconds: float
    last_error: str | None = None


@dataclass(frozen=True)
class SnapshotEnvelope:
    payload: Any
    metadata: SnapshotMetadata


@dataclass
class _SnapshotEntry:
    payload: Any
    created_at: float
    ttl_seconds: float
    last_error: str | None = None

    @property
    def expires_at(self) -> float:
        return self.created_at + self.ttl_seconds


@dataclass
class _RefreshJob:
    key: str
    policy: SnapshotPolicy
    compute: Callable[[], Any]
    last_triggered_at: float = 0.0


class SnapshotCache:
    def __init__(
        self,
        *,
        max_workers: int = 4,
        background_enabled: bool = True,
        background_poll_seconds: float = 1.0,
        background_startup_delay_seconds: float = 1.0,
    ) -> None:
        self._entries: dict[str, _SnapshotEntry] = {}
        self._inflight: dict[str, Future[Any]] = {}
        self._jobs: dict[str, _RefreshJob] = {}
        self._lock = Lock()
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="api-snapshot")
        self._background_enabled = background_enabled
        self._background_poll_seconds = max(background_poll_seconds, 0.1)
        self._background_startup_delay_seconds = max(background_startup_delay_seconds, 0.0)
        self._background_stop = Event()
        self._background_thread: Thread | None = None

    def start(self) -> None:
        if not self._background_enabled:
            return
        with self._lock:
            if self._background_thread is not None and self._background_thread.is_alive():
                return
            self._background_stop.clear()
            thread = Thread(target=self._run_background_loop, name="api-snapshot-refresh", daemon=True)
            self._background_thread = thread
            thread.start()

    def shutdown(self) -> None:
        self._background_stop.set()
        thread = self._background_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(self._background_poll_seconds * 2, 1.0))
        self._executor.shutdown(wait=False, cancel_futures=True)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._jobs.clear()

    def get(
        self,
        key: str,
        *,
        policy: SnapshotPolicy,
        compute: Callable[[], Any],
        force_refresh: bool = False,
    ) -> SnapshotEnvelope:
        now = time.monotonic()
        self._register_job(key, policy, compute)
        future: Future[Any] | None = None

        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and not force_refresh and now < entry.expires_at:
                return SnapshotEnvelope(
                    payload=entry.payload,
                    metadata=self._metadata_for_entry(key, entry, cached=True, stale=False),
                )

            if entry is not None and policy.stale_while_revalidate:
                refresh_in_progress = self._ensure_refresh_locked(key, policy, compute)
                return SnapshotEnvelope(
                    payload=entry.payload,
                    metadata=self._metadata_for_entry(
                        key,
                        entry,
                        cached=True,
                        stale=True,
                        refresh_in_progress=refresh_in_progress,
                    ),
                )

            future = self._ensure_future_locked(key, policy, compute)

        try:
            future.result()
        except Exception:
            with self._lock:
                fallback = self._entries.get(key)
                if fallback is not None and policy.stale_while_revalidate:
                    return SnapshotEnvelope(
                        payload=fallback.payload,
                        metadata=self._metadata_for_entry(
                            key,
                            fallback,
                            cached=True,
                            stale=True,
                            refresh_in_progress=False,
                        ),
                    )
            raise

        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                raise RuntimeError(f"Snapshot cache compute completed without storing a value for {key!r}.")
            return SnapshotEnvelope(
                payload=entry.payload,
                metadata=self._metadata_for_entry(key, entry, cached=False, stale=False),
            )

    def status(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            payload: dict[str, dict[str, Any]] = {}
            for key, entry in self._entries.items():
                payload[key] = {
                    "age_seconds": round(max(now - entry.created_at, 0.0), 4),
                    "ttl_seconds": entry.ttl_seconds,
                    "stale": now >= entry.expires_at,
                    "refresh_in_progress": key in self._inflight,
                    "last_error": entry.last_error,
                }
            return payload

    def _register_job(self, key: str, policy: SnapshotPolicy, compute: Callable[[], Any]) -> None:
        if policy.refresh_interval_seconds is None or policy.refresh_interval_seconds <= 0:
            return
        with self._lock:
            self._jobs[key] = _RefreshJob(key=key, policy=policy, compute=compute)

    def _ensure_refresh_locked(self, key: str, policy: SnapshotPolicy, compute: Callable[[], Any]) -> bool:
        if key in self._inflight:
            return True
        self._inflight[key] = self._executor.submit(self._compute_and_store, key, policy, compute)
        return True

    def _ensure_future_locked(self, key: str, policy: SnapshotPolicy, compute: Callable[[], Any]) -> Future[Any]:
        future = self._inflight.get(key)
        if future is not None:
            return future
        future = self._executor.submit(self._compute_and_store, key, policy, compute)
        self._inflight[key] = future
        return future

    def _compute_and_store(self, key: str, policy: SnapshotPolicy, compute: Callable[[], Any]) -> Any:
        try:
            payload = compute()
        except Exception as error:
            with self._lock:
                entry = self._entries.get(key)
                if entry is not None:
                    entry.last_error = str(error)
                self._inflight.pop(key, None)
            raise

        now = time.monotonic()
        with self._lock:
            self._entries[key] = _SnapshotEntry(payload=payload, created_at=now, ttl_seconds=policy.ttl_seconds)
            self._inflight.pop(key, None)
        return payload

    def _metadata_for_entry(
        self,
        key: str,
        entry: _SnapshotEntry,
        *,
        cached: bool,
        stale: bool,
        refresh_in_progress: bool = False,
    ) -> SnapshotMetadata:
        now = time.monotonic()
        age_seconds = max(now - entry.created_at, 0.0)
        return SnapshotMetadata(
            cache_key=key,
            cached=cached,
            stale=stale,
            refresh_in_progress=refresh_in_progress,
            generated_at=entry.created_at,
            age_seconds=age_seconds,
            ttl_seconds=entry.ttl_seconds,
            last_error=entry.last_error,
        )

    def _run_background_loop(self) -> None:
        if self._background_startup_delay_seconds > 0:
            if self._background_stop.wait(self._background_startup_delay_seconds):
                return
        while not self._background_stop.wait(self._background_poll_seconds):
            now = time.monotonic()
            with self._lock:
                jobs = list(self._jobs.values())
            for job in jobs:
                if job.policy.refresh_interval_seconds is None or job.policy.refresh_interval_seconds <= 0:
                    continue
                with self._lock:
                    entry = self._entries.get(job.key)
                    if entry is None:
                        continue
                    if job.key in self._inflight:
                        continue
                    if now - entry.created_at < job.policy.refresh_interval_seconds:
                        continue
                    job.last_triggered_at = now
                    self._inflight[job.key] = self._executor.submit(
                        self._compute_and_store,
                        job.key,
                        job.policy,
                        job.compute,
                    )
