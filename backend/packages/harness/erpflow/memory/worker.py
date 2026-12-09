"""Durable background consolidator.

Turns are written by the journal middleware with ``consolidated=false`` and
claimed here with ``FOR UPDATE SKIP LOCKED``. A crashed worker's claim expires,
so nothing is lost.
"""
from __future__ import annotations

import atexit
import os
import socket
import threading
from datetime import UTC, datetime

from ..log_utils import middleware_logger
from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .consolidation import consolidate_user
from .repository import MemoryRepository


def _age_seconds(value) -> float:
    if value is None:
        return float("inf")
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return max(0.0, (datetime.now(UTC).replace(tzinfo=None) - value).total_seconds())
    return float("inf")


class MemoryWorker:
    _instance: MemoryWorker | None = None
    _lock = threading.Lock()

    def __init__(self, repo: MemoryRepository, config: MemoryConfig | None = None) -> None:
        self.repo = repo
        self.config = config or DEFAULT_MEMORY_CONFIG
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @classmethod
    def ensure_started(cls, repo: MemoryRepository, config: MemoryConfig | None = None):
        cfg = config or DEFAULT_MEMORY_CONFIG
        if repo is None or not cfg.enabled or not cfg.auto_consolidate:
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
        self._thread = threading.Thread(target=self._run, name="memory-worker", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.process_once(due_only=True)
            except Exception as exc:
                middleware_logger.warning(f"Memory worker iteration failed: {exc}")
            self._stop.wait(self.config.worker_poll_seconds)

    def flush(self) -> None:
        try:
            self.process_once(due_only=False)
        except Exception as exc:
            middleware_logger.warning(f"Memory worker flush failed: {exc}")

    def stop(self) -> None:
        self._stop.set()

    def _is_due(self, user_id: str) -> bool:
        pending = self.repo.pending_count(user_id)
        if pending <= 0:
            return False
        if pending >= self.config.consolidate_every:
            return True
        return _age_seconds(self.repo.oldest_pending_at(user_id)) >= self.config.consolidate_idle_seconds

    def process_once(self, *, due_only: bool = True) -> int:
        processed = 0
        for user_id in self.repo.pending_users(limit=50):
            if due_only and not self._is_due(user_id):
                continue
            consolidate_user(self.repo, user_id, self.config, worker_id=self.worker_id)
            processed += 1
        try:
            self.repo.cleanup_turns(self.config.turn_ttl_days)
        except Exception:
            pass
        return processed


def reset_worker_for_tests() -> None:
    worker = MemoryWorker._instance
    if worker is not None:
        worker.stop()
    MemoryWorker._instance = None