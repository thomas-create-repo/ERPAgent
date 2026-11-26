"""Durable consolidation worker.

The journal is the queue: rows are written by the agent middleware with
``consolidated=false`` and claimed here with ``FOR UPDATE SKIP LOCKED``. A
crashed worker's claim expires, so nothing is lost. PostgreSQL notifies
``memory_journal`` on insert, but a 5s poll is the reliable fallback.
"""
from __future__ import annotations

import atexit
import logging
import os
import socket
import threading
from datetime import UTC, datetime

from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .consolidation import distill
from .keeper import MemoryKeeper
from .types import utcnow

log = logging.getLogger("erpflow.memory")


def _age_seconds(value) -> float:
    if value is None:
        return float("inf")
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return max(0.0, (utcnow() - value).total_seconds())
    return float("inf")


class MemoryWorker:
    _instance: MemoryWorker | None = None
    _lock = threading.Lock()

    def __init__(self, repo, config: MemoryConfig | None = None) -> None:
        self.repo = repo
        self.config = config or DEFAULT_MEMORY_CONFIG
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ lifecycle

    @classmethod
    def ensure_started(cls, repo, config: MemoryConfig | None = None):
        if not getattr(repo, "supports_journal", False):
            return None
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(repo, config)
                cls._instance.start()
                atexit.register(cls._instance.flush)
            return cls._instance

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run, name="memory-worker", daemon=True
        )
        self._thread.start()
        log.info("Memory worker started: %s", self.worker_id)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.process_once(due_only=True)
            except Exception as exc:  # never kill the worker
                log.warning("Memory worker iteration failed: %s", exc)
            self._stop.wait(self.config.worker_poll_seconds)

    def flush(self) -> None:
        """Process pending rows now (shutdown / tests)."""
        try:
            self.process_once(due_only=False)
        except Exception as exc:
            log.warning("Memory worker flush failed: %s", exc)

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------ processing

    def _is_due(self, user_id: str) -> bool:
        pending = self.repo.pending_count(user_id)
        if pending <= 0:
            return False
        if pending >= self.config.consolidate_every:
            return True
        oldest = self.repo.oldest_pending_at(user_id)
        return _age_seconds(oldest) >= self.config.consolidate_idle_seconds

    def process_once(self, *, due_only: bool = True) -> int:
        processed = 0
        for user_id in self.repo.pending_users(limit=50):
            if due_only and not self._is_due(user_id):
                continue
            processed += self._consolidate_user(user_id)
        try:
            self.repo.cleanup_journal(self.config.journal_ttl_days)
        except Exception:
            pass
        return processed

    def _consolidate_user(self, user_id: str) -> int:
        rows = self.repo.claim_journal(
            user_id, self.worker_id, limit=self.config.consolidate_every
        )
        if not rows:
            return 0

        keeper = MemoryKeeper(self.repo, user_id, self.config)
        try:
            payload = distill(rows, keeper, config=self.config)
            thread_id = str(rows[-1].get("thread_id") or "")
            batch_no = int(rows[-1].get("turn_index") or 0)
            result = keeper.apply_consolidation(
                payload,
                thread_id=thread_id,
                batch_no=batch_no,
                source={
                    "thread_id": thread_id,
                    "journal_ids": [row["id"] for row in rows],
                    "used_llm": payload.get("used_llm", False),
                },
            )
            self.repo.mark_consolidated(user_id, [row["id"] for row in rows])
            self.repo.record_event(
                user_id,
                "consolidation",
                {
                    "result": result,
                    "dropped": payload.get("dropped", {}),
                    "used_llm": payload.get("used_llm", False),
                    "journal_ids": [row["id"] for row in rows],
                },
            )
            log.info(
                "Memory consolidated for %s: %s dropped=%s",
                user_id, result, payload.get("dropped", {}),
            )
            return 1
        except Exception as exc:
            # Leave rows claimed; claimed_at expires after 10 minutes and the
            # next worker retries. This avoids a hot loop against a broken LLM.
            log.warning(
                "Memory consolidation failed for %s (%s); rows stay pending",
                user_id, exc,
            )
            return 0


def reset_worker_for_tests() -> None:
    worker = MemoryWorker._instance
    if worker is not None:
        worker.stop()
    MemoryWorker._instance = None