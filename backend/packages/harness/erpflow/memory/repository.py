"""PostgreSQL repository for the minimal memory (facts + episodes + turns).

Schema is created lazily on first use. The connection pool is process-wide and
thread-safe; every method fails closed (returns empty / None) so memory can
never break a conversation.
"""
from __future__ import annotations

import atexit
import threading
from datetime import date
from typing import Any

from ..config import AGENT_DB_CONNECT_TIMEOUT_SECONDS, AGENT_DB_URL
from ..log_utils import web_logger
from ..state_db import to_libpq_conninfo, validate_schema
from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .tokenize import search_terms

_FACT = "facts"
_EPISODE = "episodes"
_TURN = "turns"


def _ddl(schema: str) -> list[str]:
    return [
        f"CREATE SCHEMA IF NOT EXISTS {schema}",
        f"""
        CREATE TABLE IF NOT EXISTS {schema}.{_FACT} (
            id          BIGSERIAL PRIMARY KEY,
            user_id     TEXT NOT NULL,
            subject     TEXT NOT NULL DEFAULT '',
            content     TEXT NOT NULL,
            source      TEXT NOT NULL DEFAULT 'consolidation',
            search_terms TEXT NOT NULL DEFAULT '',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        f"CREATE INDEX IF NOT EXISTS idx_mem_facts_user ON {schema}.{_FACT} (user_id, id DESC)",
        f"""
        CREATE INDEX IF NOT EXISTS idx_mem_facts_fts
        ON {schema}.{_FACT} USING GIN (to_tsvector('simple'::regconfig, search_terms))
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {schema}.{_EPISODE} (
            id          BIGSERIAL PRIMARY KEY,
            user_id     TEXT NOT NULL,
            happened_at DATE NOT NULL,
            summary     TEXT NOT NULL,
            search_terms TEXT NOT NULL DEFAULT '',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        f"CREATE INDEX IF NOT EXISTS idx_mem_episodes_user ON {schema}.{_EPISODE} (user_id, happened_at DESC, id DESC)",
        f"""
        CREATE INDEX IF NOT EXISTS idx_mem_episodes_fts
        ON {schema}.{_EPISODE} USING GIN (to_tsvector('simple'::regconfig, search_terms))
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {schema}.{_TURN} (
            id             BIGSERIAL PRIMARY KEY,
            user_id        TEXT NOT NULL,
            thread_id      TEXT NOT NULL,
            turn_index     INTEGER NOT NULL,
            user_text      TEXT NOT NULL DEFAULT '',
            assistant_text TEXT NOT NULL DEFAULT '',
            tool_notes     TEXT NOT NULL DEFAULT '',
            consolidated   BOOLEAN NOT NULL DEFAULT FALSE,
            claimed_at     TIMESTAMPTZ,
            claimed_by     TEXT,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (user_id, thread_id, turn_index)
        )
        """,
        f"""
        CREATE INDEX IF NOT EXISTS idx_mem_turns_pending
        ON {schema}.{_TURN} (user_id, consolidated, id)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {schema}.preferences (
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
        f"CREATE INDEX IF NOT EXISTS idx_mem_prefs_user ON {schema}.preferences (user_id, scope)",
    ]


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
                name="erp-agent-memory",
            )
            try:
                with pool.connection() as conn:
                    with conn.cursor() as cur:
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

    # ------------------------------------------------------------ facts

    def add_fact(
        self,
        user_id: str,
        subject: str,
        content: str,
        *,
        source: str = "consolidation",
    ) -> int | None:
        subject = " ".join((subject or "").split())
        content = " ".join((content or "").split())
        if not content:
            return None
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT id FROM {self._schema}.{_FACT} "
                    "WHERE user_id = %s AND lower(subject) = lower(%s) "
                    "AND lower(content) = lower(%s) LIMIT 1",
                    (user_id, subject, content),
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        f"UPDATE {self._schema}.{_FACT} SET updated_at = now() WHERE id = %s",
                        (row["id"],),
                    )
                    return int(row["id"])
                cur.execute(
                    f"INSERT INTO {self._schema}.{_FACT} "
                    "(user_id, subject, content, source, search_terms) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    (user_id, subject, content, source, search_terms(f"{subject} {content}")),
                )
                fact_id = int(cur.fetchone()["id"])
                cur.execute(
                    f"DELETE FROM {self._schema}.{_FACT} WHERE id IN ("
                    f"SELECT id FROM {self._schema}.{_FACT} WHERE user_id = %s "
                    "ORDER BY id DESC OFFSET %s)",
                    (user_id, self.config.max_facts),
                )
                return fact_id
        except Exception as exc:
            web_logger.warning(f"Memory add_fact failed: {exc}")
            return None

    def search_facts(self, user_id: str, query: str, limit: int = 5) -> list[dict]:
        from .tokenize import tsquery

        expression = tsquery(query)
        if not expression:
            return []
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT id, subject, content, created_at
                    FROM {self._schema}.{_FACT}
                    WHERE user_id = %s
                      AND to_tsvector('simple'::regconfig, search_terms)
                          @@ to_tsquery('simple'::regconfig, %s)
                    ORDER BY ts_rank(
                        to_tsvector('simple'::regconfig, search_terms),
                        to_tsquery('simple'::regconfig, %s)
                    ) DESC, id DESC
                    LIMIT %s
                    """,
                    (user_id, expression, expression, max(1, int(limit))),
                )
                return [dict(row) for row in cur.fetchall()]
        except Exception as exc:
            web_logger.warning(f"Memory search_facts failed: {exc}")
            return []

    def list_facts(self, user_id: str, limit: int = 100) -> list[dict]:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT id, subject, content, source, created_at, updated_at "
                    f"FROM {self._schema}.{_FACT} WHERE user_id = %s "
                    "ORDER BY id DESC LIMIT %s",
                    (user_id, max(1, int(limit))),
                )
                return [dict(row) for row in cur.fetchall()]
        except Exception as exc:
            web_logger.warning(f"Memory list_facts failed: {exc}")
            return []

    def update_fact(
        self, user_id: str, fact_id: int, *, content: str | None = None, subject: str | None = None
    ) -> bool:
        fields: list[str] = []
        values: list[Any] = []
        if content is not None:
            fields.append("content = %s")
            values.append(" ".join(content.split()))
        if subject is not None:
            fields.append("subject = %s")
            values.append(" ".join(subject.split()))
        if not fields:
            return False
        fields.append("updated_at = now()")
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT subject, content FROM {self._schema}.{_FACT} "
                    "WHERE user_id = %s AND id = %s",
                    (user_id, fact_id),
                )
                current = cur.fetchone()
                if not current:
                    return False
                final_subject = subject if subject is not None else current["subject"]
                final_content = content if content is not None else current["content"]
                values.append(search_terms(f"{final_subject} {final_content}"))
                fields.append("search_terms = %s")
                cur.execute(
                    f"UPDATE {self._schema}.{_FACT} SET {', '.join(fields)} "
                    "WHERE user_id = %s AND id = %s",
                    (*values, user_id, fact_id),
                )
                return cur.rowcount > 0
        except Exception as exc:
            web_logger.warning(f"Memory update_fact failed: {exc}")
            return False

    def delete_fact(self, user_id: str, fact_id: int) -> bool:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {self._schema}.{_FACT} WHERE user_id = %s AND id = %s",
                    (user_id, fact_id),
                )
                return cur.rowcount > 0
        except Exception as exc:
            web_logger.warning(f"Memory delete_fact failed: {exc}")
            return False

    # ------------------------------------------------------------ episodes

    def add_episode(
        self, user_id: str, summary: str, *, happened_at: date | None = None
    ) -> int | None:
        summary = " ".join((summary or "").split())
        if not summary:
            return None
        day = happened_at or date.today()
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT id FROM {self._schema}.{_EPISODE} "
                    "WHERE user_id = %s AND happened_at = %s AND lower(summary) = lower(%s) LIMIT 1",
                    (user_id, day, summary),
                )
                row = cur.fetchone()
                if row:
                    return int(row["id"])
                cur.execute(
                    f"INSERT INTO {self._schema}.{_EPISODE} "
                    "(user_id, happened_at, summary, search_terms) VALUES (%s, %s, %s, %s) "
                    "RETURNING id",
                    (user_id, day, summary, search_terms(summary)),
                )
                episode_id = int(cur.fetchone()["id"])
                cur.execute(
                    f"DELETE FROM {self._schema}.{_EPISODE} WHERE id IN ("
                    f"SELECT id FROM {self._schema}.{_EPISODE} WHERE user_id = %s "
                    "ORDER BY happened_at DESC, id DESC OFFSET %s)",
                    (user_id, self.config.max_episodes),
                )
                return episode_id
        except Exception as exc:
            web_logger.warning(f"Memory add_episode failed: {exc}")
            return None

    def search_episodes(self, user_id: str, query: str, limit: int = 2) -> list[dict]:
        from .tokenize import tsquery

        expression = tsquery(query)
        if not expression:
            return []
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT id, happened_at, summary
                    FROM {self._schema}.{_EPISODE}
                    WHERE user_id = %s
                      AND to_tsvector('simple'::regconfig, search_terms)
                          @@ to_tsquery('simple'::regconfig, %s)
                    ORDER BY ts_rank(
                        to_tsvector('simple'::regconfig, search_terms),
                        to_tsquery('simple'::regconfig, %s)
                    ) DESC, happened_at DESC, id DESC
                    LIMIT %s
                    """,
                    (user_id, expression, expression, max(1, int(limit))),
                )
                return [dict(row) for row in cur.fetchall()]
        except Exception as exc:
            web_logger.warning(f"Memory search_episodes failed: {exc}")
            return []

    def list_episodes(self, user_id: str, limit: int = 100) -> list[dict]:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT id, happened_at, summary, created_at "
                    f"FROM {self._schema}.{_EPISODE} WHERE user_id = %s "
                    "ORDER BY happened_at DESC, id DESC LIMIT %s",
                    (user_id, max(1, int(limit))),
                )
                return [dict(row) for row in cur.fetchall()]
        except Exception as exc:
            web_logger.warning(f"Memory list_episodes failed: {exc}")
            return []

    def delete_episode(self, user_id: str, episode_id: int) -> bool:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {self._schema}.{_EPISODE} WHERE user_id = %s AND id = %s",
                    (user_id, episode_id),
                )
                return cur.rowcount > 0
        except Exception as exc:
            web_logger.warning(f"Memory delete_episode failed: {exc}")
            return False

    # ------------------------------------------------------------ turns

    def append_turn(
        self,
        user_id: str,
        thread_id: str,
        turn_index: int,
        user_text: str,
        assistant_text: str,
        tool_notes: str,
    ) -> int | None:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"INSERT INTO {self._schema}.{_TURN} "
                    "(user_id, thread_id, turn_index, user_text, assistant_text, tool_notes) "
                    "VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (user_id, thread_id, turn_index) DO NOTHING RETURNING id",
                    (user_id, thread_id, turn_index, user_text, assistant_text, tool_notes),
                )
                row = cur.fetchone()
                return int(row["id"]) if row else None
        except Exception as exc:
            web_logger.warning(f"Memory append_turn failed: {exc}")
            return None

    def pending_count(self, user_id: str) -> int:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT count(*) AS n FROM {self._schema}.{_TURN} "
                    "WHERE user_id = %s AND consolidated = FALSE",
                    (user_id,),
                )
                return int(cur.fetchone()["n"])
        except Exception:
            return 0

    def pending_users(self, limit: int = 50) -> list[str]:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT user_id FROM {self._schema}.{_TURN} "
                    "WHERE consolidated = FALSE GROUP BY user_id LIMIT %s",
                    (max(1, int(limit)),),
                )
                return [str(row["user_id"]) for row in cur.fetchall()]
        except Exception:
            return []

    def oldest_pending_at(self, user_id: str):
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"SELECT min(created_at) AS created_at FROM {self._schema}.{_TURN} "
                    "WHERE user_id = %s AND consolidated = FALSE",
                    (user_id,),
                )
                row = cur.fetchone()
                return row["created_at"] if row else None
        except Exception:
            return None

    def claim_turns(self, user_id: str, worker_id: str, limit: int) -> list[dict]:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"""
                    UPDATE {self._schema}.{_TURN}
                    SET claimed_at = now(), claimed_by = %s
                    WHERE id IN (
                        SELECT id FROM {self._schema}.{_TURN}
                        WHERE user_id = %s AND consolidated = FALSE
                          AND (claimed_at IS NULL
                               OR claimed_at < now() - interval '10 minutes')
                        ORDER BY id
                        LIMIT %s
                        FOR UPDATE SKIP LOCKED
                    )
                    RETURNING id, thread_id, turn_index, user_text, assistant_text, tool_notes
                    """,
                    (worker_id, user_id, max(1, int(limit))),
                )
                return [dict(row) for row in cur.fetchall()]
        except Exception as exc:
            web_logger.warning(f"Memory claim_turns failed: {exc}")
            return []

    def mark_consolidated(self, ids: list[int]) -> None:
        if not ids:
            return
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"UPDATE {self._schema}.{_TURN} SET consolidated = TRUE "
                    f"WHERE id = ANY(%s)",
                    (ids,),
                )
        except Exception as exc:
            web_logger.warning(f"Memory mark_consolidated failed: {exc}")

    def cleanup_turns(self, ttl_days: int) -> None:
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {self._schema}.{_TURN} "
                    "WHERE consolidated = TRUE AND created_at < now() - make_interval(days => %s)",
                    (max(1, int(ttl_days)),),
                )
        except Exception:
            pass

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
        scope = (scope or "general").strip().lower() or "general"
        key = (key or "").strip().lower()
        value = " ".join((value or "").split())
        if not key or not value:
            return None
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO {self._schema}.preferences (user_id, scope, key, value, source)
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
                        f"FROM {self._schema}.preferences WHERE user_id = %s AND scope = %s "
                        "ORDER BY scope, key LIMIT %s",
                        (user_id, scope.strip().lower(), max(1, int(limit))),
                    )
                else:
                    cur.execute(
                        f"SELECT id, user_id, scope, key, value, source, created_at, updated_at "
                        f"FROM {self._schema}.preferences WHERE user_id = %s "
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
                    f"SELECT value FROM {self._schema}.preferences "
                    "WHERE user_id = %s AND scope = %s AND key = %s",
                    (user_id, (scope or "general").strip().lower(), (key or "").strip().lower()),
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
            values.append(" ".join(value.split()))
        if scope is not None:
            fields.append("scope = %s")
            values.append(scope.strip().lower() or "general")
        if key is not None:
            fields.append("key = %s")
            values.append(key.strip().lower())
        if not fields:
            return False
        fields.append("updated_at = now()")
        try:
            with self._conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"UPDATE {self._schema}.preferences SET {', '.join(fields)} "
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
                    f"DELETE FROM {self._schema}.preferences WHERE user_id = %s AND id = %s",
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
                    f"SELECT count(*) AS n FROM {self._schema}.{_FACT} WHERE user_id = %s",
                    (user_id,),
                )
                facts = int(cur.fetchone()["n"])
                cur.execute(
                    f"SELECT count(*) AS n FROM {self._schema}.{_EPISODE} WHERE user_id = %s",
                    (user_id,),
                )
                episodes = int(cur.fetchone()["n"])
                cur.execute(
                    f"SELECT count(*) AS n FROM {self._schema}.{_TURN} "
                    "WHERE user_id = %s AND consolidated = FALSE",
                    (user_id,),
                )
                pending = int(cur.fetchone()["n"])
                cur.execute(
                    f"SELECT count(*) AS n FROM {self._schema}.preferences WHERE user_id = %s",
                    (user_id,),
                )
                preferences = int(cur.fetchone()["n"])
            return {
                "facts": facts,
                "episodes": episodes,
                "preferences": preferences,
                "pending": pending,
            }
        except Exception:
            return {"facts": 0, "episodes": 0, "preferences": 0, "pending": 0}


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