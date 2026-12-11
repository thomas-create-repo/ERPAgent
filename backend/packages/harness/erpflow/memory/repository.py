"""用户偏好的 PostgreSQL 仓储。

只存一张 ``preferences`` 表（user_id + scope + key 唯一）。表在首次使用时
惰性创建；所有方法失败即降级（返回空 / False），不会阻断对话。
"""
from __future__ import annotations

import atexit
import threading
from typing import Any

from ..config import AGENT_DB_CONNECT_TIMEOUT_SECONDS, AGENT_DB_URL
from ..log_utils import web_logger
from ..state_db import to_libpq_conninfo, validate_schema
from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig

_PREFERENCES = "preferences"


def _ddl(schema: str) -> list[str]:
    return [
        f"CREATE SCHEMA IF NOT EXISTS {schema}",
        f"""
        CREATE TABLE IF NOT EXISTS {schema}.{_PREFERENCES} (
            id          BIGSERIAL PRIMARY KEY,
            user_id     TEXT NOT NULL,
            scope       TEXT NOT NULL DEFAULT 'general',
            key         TEXT NOT NULL,
            value       TEXT NOT NULL,
            source      TEXT NOT NULL DEFAULT 'user',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (user_id, scope, key)
        )
        """,
        f"CREATE INDEX IF NOT EXISTS idx_prefs_user ON {schema}.{_PREFERENCES} (user_id, scope)",
    ]


def normalize_scope(scope: str | None) -> str:
    return (scope or "general").strip().lower() or "general"


def normalize_key(key: str | None) -> str:
    return (key or "").strip().lower()


def normalize_value(value: str | None) -> str:
    return " ".join((value or "").split())


class MemoryRepository:
    def __init__(self, config: MemoryConfig | None = None, url: str | None = None) -> None:
        self.config = config or DEFAULT_MEMORY_CONFIG
        self._conninfo = to_libpq_conninfo(url or AGENT_DB_URL)
        self._schema = validate_schema(self.config.db_schema)
        self._pool: Any = None
        self._ready = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------ lifecycle

    def _ensure_ready(self) -> None:
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool

            pool = ConnectionPool(
                conninfo=self._conninfo,
                kwargs={
                    "autocommit": True,
                    "row_factory": dict_row,
                    "connect_timeout": AGENT_DB_CONNECT_TIMEOUT_SECONDS,
                },
                min_size=1,
                max_size=4,
                open=True,
                name="erp-agent-preferences",
            )
            try:
                with pool.connection() as conn, conn.cursor() as cur:
                    for statement in _ddl(self._schema):
                        cur.execute(statement)
            except Exception:
                pool.close()
                raise
            self._pool = pool
            self._ready = True

    def close(self) -> None:
        pool, self._pool = self._pool, None
        self._ready = False
        if pool is not None:
            try:
                pool.close()
            except Exception:
                pass

    def _conn(self):
        self._ensure_ready()
        return self._pool.connection()

    # ------------------------------------------------------------ preferences

    def set_preference(
        self,
        user_id: str,
        scope: str,
        key: str,
        value: str,
        *,
        source: str = "user",
    ) -> int | None:
        scope = normalize_scope(scope)
        key = normalize_key(key)
        value = normalize_value(value)
        if not key or not value:
            return None
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO {self._schema}.{_PREFERENCES} (user_id, scope, key, value, source)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (user_id, scope, key) DO UPDATE
                    SET value = EXCLUDED.value,
                        source = EXCLUDED.source,
                        updated_at = now()
                    RETURNING id
                    """,
                    (user_id, scope, key, value, source),
                )
                row = cur.fetchone()
                return int(row["id"]) if row else None
        except Exception as exc:
            web_logger.warning(f"Memory set_preference failed: {exc}")
            return None

    def list_preferences(
        self, user_id: str, scope: str | None = None, limit: int = 50
    ) -> list[dict]:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                if scope:
                    cur.execute(
                        f"SELECT id, user_id, scope, key, value, source, created_at, updated_at "
                        f"FROM {self._schema}.{_PREFERENCES} WHERE user_id = %s AND scope = %s "
                        "ORDER BY scope, key LIMIT %s",
                        (user_id, normalize_scope(scope), max(1, int(limit))),
                    )
                else:
                    cur.execute(
                        f"SELECT id, user_id, scope, key, value, source, created_at, updated_at "
                        f"FROM {self._schema}.{_PREFERENCES} WHERE user_id = %s "
                        "ORDER BY scope, key LIMIT %s",
                        (user_id, max(1, int(limit))),
                    )
                return [dict(row) for row in cur.fetchall()]
        except Exception as exc:
            web_logger.warning(f"Memory list_preferences failed: {exc}")
            return []

    def get_preference(self, user_id: str, scope: str, key: str) -> str | None:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT value FROM {self._schema}.{_PREFERENCES} "
                    "WHERE user_id = %s AND scope = %s AND key = %s",
                    (user_id, normalize_scope(scope), normalize_key(key)),
                )
                row = cur.fetchone()
                return str(row["value"]) if row else None
        except Exception:
            return None

    def update_preference(
        self,
        user_id: str,
        preference_id: int,
        *,
        value: str | None = None,
        scope: str | None = None,
        key: str | None = None,
    ) -> bool:
        fields: list[str] = []
        values: list[Any] = []
        if value is not None:
            fields.append("value = %s")
            values.append(normalize_value(value))
        if scope is not None:
            fields.append("scope = %s")
            values.append(normalize_scope(scope))
        if key is not None:
            fields.append("key = %s")
            values.append(normalize_key(key))
        if not fields:
            return False
        fields.append("updated_at = now()")
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"UPDATE {self._schema}.{_PREFERENCES} SET {', '.join(fields)} "
                    "WHERE user_id = %s AND id = %s",
                    (*values, user_id, preference_id),
                )
                return cur.rowcount > 0
        except Exception as exc:
            web_logger.warning(f"Memory update_preference failed: {exc}")
            return False

    def delete_preference(self, user_id: str, preference_id: int) -> bool:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {self._schema}.{_PREFERENCES} WHERE user_id = %s AND id = %s",
                    (user_id, preference_id),
                )
                return cur.rowcount > 0
        except Exception as exc:
            web_logger.warning(f"Memory delete_preference failed: {exc}")
            return False

    # ------------------------------------------------------------ stats

    def stats(self, user_id: str) -> dict:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT count(*) AS n FROM {self._schema}.{_PREFERENCES} WHERE user_id = %s",
                    (user_id,),
                )
                return {"preferences": int(cur.fetchone()["n"])}
        except Exception:
            return {"preferences": 0}


_repository: MemoryRepository | None = None
_repository_lock = threading.Lock()


def get_memory_repository(config: MemoryConfig | None = None) -> MemoryRepository | None:
    global _repository
    cfg = config or DEFAULT_MEMORY_CONFIG
    if not cfg.enabled:
        return None
    if _repository is not None:
        return _repository
    with _repository_lock:
        if _repository is None:
            try:
                _repository = MemoryRepository(cfg)
                atexit.register(_repository.close)
            except Exception as exc:
                web_logger.warning(f"Memory repository unavailable: {exc}")
                return None
    return _repository


def reset_memory_repository() -> None:
    """Test helper: close and forget the process-wide repository."""
    global _repository
    repo, _repository = _repository, None
    if repo is not None:
        repo.close()