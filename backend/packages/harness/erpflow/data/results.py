"""Per-thread storage for read-only query results.

The data agent writes each executed query here and returns a small
``result_id`` to the caller.  Report agents read the full result through
``get_query_result`` instead of receiving a copy-pasted table in the task
description.  This keeps one query snapshot and avoids token bloat.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from ..log_utils import web_logger
from ..run_config import current_thread_id
from ..runtime_context import get_current_store, get_current_user_id
from .types import QueryResult

MAX_RESULTS = 50
# LangGraph Store 的 ttl 单位是分钟。
TTL_MINUTES = 24 * 60
TTL_SECONDS = TTL_MINUTES * 60
MAX_STORED_ROWS = 500
MAX_STORED_BYTES = 200_000

_FALLBACK: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
_FALLBACK_LOCK = threading.Lock()
_warned_no_store = False


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _namespace(user_id: str, thread_id: str) -> tuple[str, str, str]:
    return ("query_results", user_id, thread_id or "default")


def _value_of(item: Any) -> dict[str, Any] | None:
    value = getattr(item, "value", None)
    return value if isinstance(value, dict) else None


class QueryResultStore:
    """Store query results by ``(user_id, thread_id, result_id)``."""

    def __init__(
        self,
        store: Any = None,
        user_id: str | None = None,
        thread_id: str | None = None,
    ) -> None:
        self._store = store if store is not None else get_current_store()
        self.user_id = user_id or get_current_user_id() or "default_user"
        self.thread_id = thread_id or current_thread_id() or "default"
        self.namespace = _namespace(self.user_id, self.thread_id)
        self._fallback_key = (self.user_id, self.thread_id)

    # ------------------------------------------------------------------
    # write
    # ------------------------------------------------------------------
    def put(self, result: QueryResult, *, question: str = "") -> str:
        result_id = f"qr_{uuid.uuid4().hex[:16]}"
        # Store backends serialize values as JSON; normalize Decimal/date/etc.
        rows = json.loads(
            json.dumps(
                list(result.rows[:MAX_STORED_ROWS]),
                ensure_ascii=False,
                default=str,
            )
        )
        truncated = bool(result.truncated or len(result.rows) > MAX_STORED_ROWS)
        record: dict[str, Any] = {
            "result_id": result_id,
            "question": question,
            "sql": result.sql,
            "columns": list(result.columns),
            "rows": rows,
            "row_count": result.row_count,
            "truncated": truncated,
            "elapsed_ms": result.elapsed_ms,
            "created_at": _iso(_now()),
        }

        # Keep the stored payload bounded even when a source returns wide rows.
        while len(json.dumps(record, ensure_ascii=False, default=str)) > MAX_STORED_BYTES and record["rows"]:
            record["rows"] = record["rows"][: max(1, len(record["rows"]) // 2)]
            record["truncated"] = True

        if self._store is not None:
            try:
                if getattr(self._store, "supports_ttl", False):
                    self._store.put(
                        self.namespace, result_id, record, ttl=TTL_MINUTES
                    )
                else:
                    self._store.put(self.namespace, result_id, record)
                self._prune_store()
                return result_id
            except Exception as exc:
                # 写 Store 失败不能拖垮 SQL；但必须留下日志，否则“结果没存下来”是隐形的。
                web_logger.warning(
                    f"Query result store write failed ({exc}); keeping {result_id} in process memory only"
                )
        else:
            global _warned_no_store
            if not _warned_no_store:
                _warned_no_store = True
                web_logger.warning(
                    "Query result store: no BaseStore bound; results live in process memory only"
                )

        with _FALLBACK_LOCK:
            bucket = _FALLBACK.setdefault(self._fallback_key, {})
            bucket[result_id] = record
            self._prune_fallback(bucket)
        return result_id

    # ------------------------------------------------------------------
    # read
    # ------------------------------------------------------------------
    def get(
        self, result_id: str, *, offset: int = 0, limit: int = 50
    ) -> dict[str, Any] | None:
        record: dict[str, Any] | None = None
        if self._store is not None:
            try:
                record = _value_of(self._store.get(self.namespace, result_id))
            except Exception:
                record = None
        if record is None:
            with _FALLBACK_LOCK:
                record = _FALLBACK.get(self._fallback_key, {}).get(result_id)
        if record is None:
            return None

        offset = max(0, int(offset))
        limit = max(1, min(int(limit), 100))
        rows = list(record.get("rows") or [])
        page = rows[offset : offset + limit]
        end = offset + len(page)
        return {
            "result_id": record.get("result_id", result_id),
            "question": record.get("question", ""),
            "sql": record.get("sql", ""),
            "columns": list(record.get("columns") or []),
            "rows": page,
            "row_count": int(record.get("row_count") or len(rows)),
            "truncated": bool(record.get("truncated")),
            "created_at": record.get("created_at", ""),
            "offset": offset,
            "next_offset": end if end < len(rows) else None,
        }

    def list_recent(self, *, limit: int = 5) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 20))
        items: list[dict[str, Any]] = []
        if self._store is not None:
            try:
                for item in self._store.search(self.namespace, limit=100):
                    value = _value_of(item)
                    if value:
                        items.append(value)
            except Exception:
                items = []
        if not items:
            with _FALLBACK_LOCK:
                items = list(_FALLBACK.get(self._fallback_key, {}).values())

        cutoff = _now() - timedelta(seconds=TTL_SECONDS)
        recent: list[dict[str, Any]] = []
        for value in items:
            created = str(value.get("created_at") or "")
            try:
                created_at = datetime.fromisoformat(created)
            except ValueError:
                created_at = _now()
            if created_at >= cutoff:
                recent.append(value)
        recent.sort(key=lambda value: str(value.get("created_at") or ""), reverse=True)
        return [
            {
                "result_id": value.get("result_id", ""),
                "question": value.get("question", ""),
                "sql": value.get("sql", ""),
                "row_count": int(value.get("row_count") or 0),
                "truncated": bool(value.get("truncated")),
                "created_at": value.get("created_at", ""),
            }
            for value in recent[:limit]
        ]

    # ------------------------------------------------------------------
    # pruning
    # ------------------------------------------------------------------
    def _prune_store(self) -> None:
        if self._store is None:
            return
        try:
            items = list(self._store.search(self.namespace, limit=100))
        except Exception:
            return
        if len(items) <= MAX_RESULTS:
            return
        items.sort(key=lambda item: str((_value_of(item) or {}).get("created_at") or ""))
        for item in items[: max(0, len(items) - MAX_RESULTS)]:
            try:
                self._store.delete(self.namespace, item.key)
            except Exception:
                continue

    def _prune_fallback(self, bucket: dict[str, dict[str, Any]]) -> None:
        if len(bucket) <= MAX_RESULTS:
            return
        ordered = sorted(
            bucket.items(), key=lambda pair: str(pair[1].get("created_at") or "")
        )
        for key, _ in ordered[: max(0, len(ordered) - MAX_RESULTS)]:
            bucket.pop(key, None)


__all__ = ["MAX_RESULTS", "TTL_MINUTES", "TTL_SECONDS", "QueryResultStore"]
