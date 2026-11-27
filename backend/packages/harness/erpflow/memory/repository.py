"""PostgreSQL-backed memory repository (V2).

Why not a LangGraph Store plugin? Memory needs things BaseStore does not
offer: FTS prefiltering, a durable journal with ``FOR UPDATE SKIP LOCKED``,
per-user advisory locks, and a revision counter for prompt caching. This class
still implements the BaseStore subset used by :class:`MemoryKeeper`, so the
keeper's bi-temporal logic works unchanged.

Chinese full-text search:
    Python jieba -> memory_items.search_terms
    PostgreSQL generated column -> search_vector
    GIN index -> @@ to_tsquery('simple', ...)
    ts_rank_cd prefilter -> Python BM25 rerank
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langgraph.store.base import BaseStore, Item, Op, Result
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from . import namespaces as ns
from .tokenize import add_entity, index_terms, to_tsquery
from .types import MemoryItem, now_iso

log = logging.getLogger("erpflow.memory")

DEFAULT_DB_URL = (
    "postgresql+psycopg2://postgres:postgres123@127.0.0.1:5432/erp_agent"
)
_SQL_FILE = Path(__file__).with_name("sql") / "001_init.sql"
_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat(timespec="microseconds")
    return str(value or "")


def _dt_or_none(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _dt_or_now(value: Any) -> datetime:
    parsed = _dt_or_none(value)
    if parsed is None:
        return datetime.now(UTC)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _make_item(
    namespace: Sequence[str],
    key: str,
    value: Any,
    created_at: Any = None,
    updated_at: Any = None,
) -> Item:
    kwargs = {
        "namespace": tuple(namespace),
        "key": key,
        "value": value,
    }
    try:
        return Item(
            created_at=_dt_or_now(created_at),
            updated_at=_dt_or_now(updated_at),
            **kwargs,
        )
    except TypeError:
        return Item(**kwargs)


def _memory_namespace(namespace: Sequence[str]) -> tuple[str | None, str | None]:
    parts = tuple(namespace or ())
    if len(parts) >= 3 and parts[0] == ns.ROOT:
        return parts[1], parts[2]
    return None, None


def _search_text_for(value: dict[str, Any]) -> str:
    tags = value.get("tags") or []
    if not isinstance(tags, (list, tuple)):
        tags = [tags]
    parts = [
        str(value.get("subject") or ""),
        str(value.get("summary") or ""),
        str(value.get("content") or ""),
        " ".join(str(t) for t in tags),
    ]
    return " ".join(p for p in parts if p)


class PostgresMemoryRepository(BaseStore):
    """Memory repository + durable journal, backed by PostgreSQL 15+."""

    supports_fts = True
    supports_journal = True

    def __init__(
        self,
        url: str | None = None,
        schema: str = "agent_memory",
        *,
        engine: Engine | None = None,
        ensure_schema: bool = True,
    ) -> None:
        super().__init__()
        if not _SCHEMA_RE.match(schema or ""):
            raise ValueError(f"invalid memory schema: {schema!r}")
        self._schema = schema
        self._engine = engine or create_engine(
            url or DEFAULT_DB_URL,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            future=True,
        )
        if ensure_schema:
            self.ensure_schema()

    @classmethod
    def from_env(cls) -> PostgresMemoryRepository:
        url = (
            os.getenv("MEMORY_DB_URL")
            or os.getenv("ERP_DB_URL")
            or DEFAULT_DB_URL
        )
        schema = os.getenv("MEMORY_DB_SCHEMA", "agent_memory")
        return cls(url=url, schema=schema)

    # ============================================================
    # Schema
    # ============================================================

    def ensure_schema(self) -> None:
        sql = _SQL_FILE.read_text(encoding="utf-8").replace(
            "{{schema}}", self._schema
        )
        # psycopg2's multi-statement execute cannot carry SQLAlchemy's empty
        # parameter mapping, so use the raw DBAPI cursor here.
        raw = self._engine.raw_connection()
        try:
            cur = raw.cursor()
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtext('erp_memory_schema'))"
            )
            cur.execute(sql)
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            raw.close()

    def close(self) -> None:
        self._engine.dispose()

    # ============================================================
    # BaseStore: get / put / delete / search
    # ============================================================

    def get(self, namespace: Sequence[str], key: str) -> Item | None:
        user_id, memory_type = _memory_namespace(namespace)
        with self._engine.connect() as conn:
            if user_id is not None and memory_type is not None:
                row = conn.execute(
                    text(
                        f"SELECT * FROM {self._schema}.memory_items "
                        "WHERE id = :id AND user_id = :uid AND type = :type"
                    ),
                    {"id": key, "uid": user_id, "type": memory_type},
                ).mappings().first()
                if row is None:
                    return None
                return _make_item(
                    namespace, key, self._row_value(row),
                    row["created_at"], row["updated_at"],
                )

            row = conn.execute(
                text(
                    f"SELECT * FROM {self._schema}.memory_kv "
                    "WHERE namespace = CAST(:ns AS text[]) AND key = :key"
                ),
                {"ns": list(namespace), "key": key},
            ).mappings().first()
            if row is None:
                return None
            return _make_item(
                namespace, key, row["value"],
                row["created_at"], row["updated_at"],
            )

    def put(self, namespace: Sequence[str], key: str, value: Any) -> Item:
        user_id, memory_type = _memory_namespace(namespace)
        if user_id is not None and memory_type is not None:
            self._put_memory(user_id, memory_type, key, value)
            return _make_item(namespace, key, value, now_iso(), now_iso())

        payload = json.dumps(value, ensure_ascii=False)
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    f"INSERT INTO {self._schema}.memory_kv "
                    "(namespace, key, value) "
                    "VALUES (CAST(:ns AS text[]), :key, CAST(:value AS jsonb)) "
                    "ON CONFLICT (namespace, key) DO UPDATE "
                    "SET value = EXCLUDED.value, updated_at = now()"
                ),
                {"ns": list(namespace), "key": key, "value": payload},
            )
        return _make_item(namespace, key, value, now_iso(), now_iso())

    def _put_memory(
        self,
        user_id: str,
        memory_type: str,
        key: str,
        value: Any,
        *,
        conn=None,
    ) -> None:
        if not isinstance(value, dict):
            raise ValueError("memory value must be a dict")
        item = MemoryItem.from_dict({**value, "id": key, "type": memory_type})
        if item is None:
            raise ValueError("memory item has no content")

        terms = index_terms(_search_text_for(value))
        if item.subject:
            add_entity(item.subject)
            terms = index_terms(_search_text_for(value))

        params = {
            "id": item.id,
            "uid": user_id,
            "type": memory_type,
            "key": item.key,
            "subject": item.subject,
            "category": item.category,
            "content": item.content,
            "summary": item.summary,
            "tags": list(item.tags),
            "source": json.dumps(item.source, ensure_ascii=False),
            "confidence": float(item.confidence),
            "pinned": bool(item.pinned),
            "evidence": item.evidence,
            "valid_from": _dt_or_now(item.valid_from),
            "invalidated_at": _dt_or_none(item.invalidated_at),
            "supersedes": item.supersedes,
            "ttl_days": item.ttl_days,
            "access_count": int(item.access_count),
            "last_accessed_at": _dt_or_none(item.last_accessed_at),
            "created_at": _dt_or_now(item.created_at),
            "updated_at": _dt_or_now(item.updated_at),
            "search_terms": terms,
        }
        sql = f"""
        INSERT INTO {self._schema}.memory_items (
            id, user_id, type, key, subject, category, content, summary,
            tags, source, confidence, pinned, evidence, valid_from,
            invalidated_at, supersedes, ttl_days, access_count,
            last_accessed_at, created_at, updated_at, search_terms
        ) VALUES (
            :id, :uid, :type, :key, :subject, :category, :content, :summary,
            CAST(:tags AS text[]), CAST(:source AS jsonb), :confidence,
            :pinned, :evidence, CAST(:valid_from AS timestamptz),
            CAST(:invalidated_at AS timestamptz), :supersedes, :ttl_days,
            :access_count, CAST(:last_accessed_at AS timestamptz),
            CAST(:created_at AS timestamptz),
            CAST(:updated_at AS timestamptz), :search_terms
        )
        ON CONFLICT (id) DO UPDATE SET
            user_id = EXCLUDED.user_id,
            type = EXCLUDED.type,
            key = EXCLUDED.key,
            subject = EXCLUDED.subject,
            category = EXCLUDED.category,
            content = EXCLUDED.content,
            summary = EXCLUDED.summary,
            tags = EXCLUDED.tags,
            source = EXCLUDED.source,
            confidence = EXCLUDED.confidence,
            pinned = EXCLUDED.pinned,
            evidence = EXCLUDED.evidence,
            valid_from = EXCLUDED.valid_from,
            invalidated_at = EXCLUDED.invalidated_at,
            supersedes = EXCLUDED.supersedes,
            ttl_days = EXCLUDED.ttl_days,
            access_count = EXCLUDED.access_count,
            last_accessed_at = EXCLUDED.last_accessed_at,
            updated_at = EXCLUDED.updated_at,
            search_terms = EXCLUDED.search_terms
        """
        if conn is not None:
            conn.execute(text(sql), params)
        else:
            with self._engine.begin() as own:
                own.execute(text(sql), params)

    def upsert_semantic_atomic(
        self,
        user_id: str,
        key: str,
        content: str,
        *,
        new_id: str,
        summary: str = "",
        confidence: float = 0.7,
        evidence: str = "",
        source: dict | None = None,
        subject: str = "",
        category: str = "preference",
        pinned: bool = False,
        ttl_days: int | None = None,
    ) -> str | None:
        """Atomic invalidate-old + insert-new, serialized per user.

        The Python RLock is process-local; this is what protects multiple
        LangGraph Server workers from creating two active versions of a key.
        """

        stamp = now_iso()
        value = {
            "id": new_id,
            "type": "semantic",
            "content": content,
            "summary": summary or f"{key}：{content}",
            "key": key,
            "subject": subject,
            "category": category or "preference",
            "tags": [category or "preference", key],
            "source": source or {},
            "confidence": confidence,
            "evidence": evidence,
            "pinned": pinned,
            "ttl_days": ttl_days,
            "valid_from": stamp,
            "created_at": stamp,
            "updated_at": stamp,
        }
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "SELECT pg_advisory_xact_lock("
                    "hashtextextended(:uid, 0))"
                ),
                {"uid": user_id},
            )
            active = conn.execute(
                text(
                    f"SELECT id, content FROM {self._schema}.memory_items "
                    "WHERE user_id = :uid AND type = 'semantic' "
                    "  AND key = :key AND invalidated_at IS NULL "
                    "FOR UPDATE"
                ),
                {"uid": user_id, "key": key},
            ).mappings().first()
            if active is not None and active["content"] == content:
                conn.execute(
                    text(
                        f"UPDATE {self._schema}.memory_items SET "
                        "access_count = access_count + 1, "
                        "last_accessed_at = now(), updated_at = now() "
                        "WHERE id = :id"
                    ),
                    {"id": active["id"]},
                )
                return active["id"]
            if active is not None:
                conn.execute(
                    text(
                        f"UPDATE {self._schema}.memory_items SET "
                        "invalidated_at = now(), supersedes = :new_id, "
                        "updated_at = now() WHERE id = :id"
                    ),
                    {"id": active["id"], "new_id": new_id},
                )
            self._put_memory(
                user_id, "semantic", new_id, value, conn=conn
            )
        return new_id

    def delete(self, namespace: Sequence[str], key: str) -> None:
        user_id, memory_type = _memory_namespace(namespace)
        with self._engine.begin() as conn:
            if user_id is not None and memory_type is not None:
                conn.execute(
                    text(
                        f"DELETE FROM {self._schema}.memory_items "
                        "WHERE id = :id AND user_id = :uid AND type = :type"
                    ),
                    {"id": key, "uid": user_id, "type": memory_type},
                )
            else:
                conn.execute(
                    text(
                        f"DELETE FROM {self._schema}.memory_kv "
                        "WHERE namespace = CAST(:ns AS text[]) AND key = :key"
                    ),
                    {"ns": list(namespace), "key": key},
                )

    def search(
        self,
        namespace_prefix: Sequence[str],
        *,
        query: str | None = None,
        filter: dict | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Item]:
        parts = tuple(namespace_prefix or ())
        if parts and parts[0] != ns.ROOT:
            return self._search_kv(parts, query, filter, limit, offset)

        user_id = parts[1] if len(parts) >= 2 else None
        memory_type = parts[2] if len(parts) >= 3 else None
        limit = max(1, min(int(limit or 100), 5000))
        offset = max(0, int(offset or 0))

        where: list[str] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if user_id:
            where.append("m.user_id = :uid")
            params["uid"] = user_id
        if memory_type:
            where.append("m.type = :mtype")
            params["mtype"] = memory_type

        allowed = {
            "key": "key", "subject": "subject", "category": "category",
            "pinned": "pinned", "type": "type", "id": "id",
        }
        for field, value in (filter or {}).items():
            column = allowed.get(field)
            if column is None:
                continue
            where.append(f"m.{column} = :f_{field}")
            params[f"f_{field}"] = value

        order = "m.updated_at DESC"
        tsq = to_tsquery(query) if query else None
        if query and tsq:
            where.append(
                "m.search_vector @@ to_tsquery('simple', :tsq)"
            )
            params["tsq"] = tsq
            order = (
                "ts_rank_cd(m.search_vector, to_tsquery('simple', :tsq)) DESC, "
                "m.updated_at DESC"
            )
        elif query:
            # Empty/unsearchable query must mean "no match", never "recent".
            return []

        sql = (
            f"SELECT m.* FROM {self._schema}.memory_items m"
            + (" WHERE " + " AND ".join(where) if where else "")
            + f" ORDER BY {order} LIMIT :limit OFFSET :offset"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [
            _make_item(
                (ns.ROOT, row["user_id"], row["type"]),
                row["id"],
                self._row_value(row),
                row["created_at"],
                row["updated_at"],
            )
            for row in rows
        ]

    def _search_kv(
        self,
        prefix: tuple[str, ...],
        query: str | None,
        filter: dict | None,
        limit: int,
        offset: int,
    ) -> list[Item]:
        limit = max(1, min(int(limit or 100), 5000))
        offset = max(0, int(offset or 0))
        params: dict[str, Any] = {
            "prefix": list(prefix),
            "plen": len(prefix),
            "limit": limit,
            "offset": offset,
        }
        sql = (
            f"SELECT * FROM {self._schema}.memory_kv "
            f"WHERE namespace[1:{len(prefix)}] = CAST(:prefix AS text[]) "
            "ORDER BY updated_at DESC LIMIT :limit OFFSET :offset"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        items: list[Item] = []
        for row in rows:
            value = row["value"]
            if filter and isinstance(value, dict):
                if any(value.get(k) != v for k, v in filter.items()):
                    continue
            items.append(
                _make_item(
                    row["namespace"], row["key"], value,
                    row["created_at"], row["updated_at"],
                )
            )
        return items

    def list_namespaces(
        self,
        *,
        prefix: tuple[str, ...] | None = None,
        max_depth: int | None = None,
    ) -> list[tuple[str, ...]]:
        namespaces: set[tuple[str, ...]] = set()
        with self._engine.connect() as conn:
            for row in conn.execute(
                text(
                    f"SELECT DISTINCT user_id, type FROM {self._schema}.memory_items"
                )
            ):
                namespaces.add((ns.ROOT, row[0], row[1]))
            for row in conn.execute(
                text(f"SELECT DISTINCT namespace FROM {self._schema}.memory_kv")
            ):
                namespaces.add(tuple(row[0]))

        result = sorted(namespaces)
        if prefix:
            result = [n for n in result if n[: len(prefix)] == tuple(prefix)]
        if max_depth:
            result = sorted({n[:max_depth] for n in result})
        return result

    # ============================================================
    # Management / UI
    # ============================================================

    def list_items(
        self,
        user_id: str,
        *,
        memory_type: str | None = None,
        category: str | None = None,
        include_invalid: bool = False,
        include_expired: bool = False,
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict]:
        where = ["user_id = :uid"]
        params: dict[str, Any] = {
            "uid": user_id,
            "limit": max(1, min(int(limit), 1000)),
            "offset": max(0, int(offset)),
        }
        if memory_type:
            where.append("type = :mtype")
            params["mtype"] = memory_type
        if category:
            where.append("category = :category")
            params["category"] = category
        if not include_invalid:
            where.append("invalidated_at IS NULL")
        if not include_expired:
            where.append(
                "(ttl_days IS NULL OR created_at + "
                "make_interval(days => ttl_days) > now())"
            )
        sql = (
            f"SELECT * FROM {self._schema}.memory_items "
            "WHERE " + " AND ".join(where) +
            " ORDER BY updated_at DESC LIMIT :limit OFFSET :offset"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [self._row_value(row) for row in rows]

    def get_item(self, user_id: str, item_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    f"SELECT * FROM {self._schema}.memory_items "
                    "WHERE user_id = :uid AND id = :id"
                ),
                {"uid": user_id, "id": item_id},
            ).mappings().first()
        return self._row_value(row) if row else None

    def update_item(
        self, user_id: str, item_id: str, fields: dict[str, Any]
    ) -> dict | None:
        current = self.get_item(user_id, item_id)
        if current is None:
            return None
        for key in ("content", "summary", "subject", "category"):
            if fields.get(key) is not None:
                current[key] = str(fields[key])
        for key in ("confidence", "pinned", "ttl_days"):
            if fields.get(key) is not None:
                current[key] = fields[key]
        memory_type = str(current.get("type") or "semantic")
        self._put_memory(user_id, memory_type, item_id, current)
        return self.get_item(user_id, item_id)

    def delete_item(self, user_id: str, item_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                text(
                    f"DELETE FROM {self._schema}.memory_items "
                    "WHERE user_id = :uid AND id = :id"
                ),
                {"uid": user_id, "id": item_id},
            )
        return bool(result.rowcount)

    def list_reviews(
        self, user_id: str, status: str = "pending", limit: int = 100
    ) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT * FROM {self._schema}.memory_review "
                    "WHERE user_id = :uid AND status = :status "
                    "ORDER BY created_at DESC LIMIT :limit"
                ),
                {"uid": user_id, "status": status, "limit": limit},
            ).mappings().all()
        out = []
        for row in rows:
            value = dict(row)
            value["created_at"] = _iso(value.get("created_at"))
            value["reviewed_at"] = (
                _iso(value.get("reviewed_at")) if value.get("reviewed_at") else None
            )
            out.append(value)
        return out

    def mark_review(
        self,
        user_id: str,
        review_id: int,
        status: str,
        reviewer: str = "user",
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                text(
                    f"UPDATE {self._schema}.memory_review "
                    "SET status = :status, reviewed_at = now(), "
                    "    reviewer = :reviewer "
                    "WHERE id = :id AND user_id = :uid AND status = 'pending'"
                ),
                {
                    "id": review_id, "uid": user_id,
                    "status": status, "reviewer": reviewer,
                },
            )
        return bool(result.rowcount)

    def stats(self, user_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            by_type = {
                row[0]: row[1]
                for row in conn.execute(
                    text(
                        f"SELECT type, count(*) FROM {self._schema}.memory_items "
                        "WHERE user_id = :uid AND invalidated_at IS NULL "
                        "GROUP BY type"
                    ),
                    {"uid": user_id},
                )
            }
            pending_reviews = conn.execute(
                text(
                    f"SELECT count(*) FROM {self._schema}.memory_review "
                    "WHERE user_id = :uid AND status = 'pending'"
                ),
                {"uid": user_id},
            ).scalar()
            journal_pending = conn.execute(
                text(
                    f"SELECT count(*) FROM {self._schema}.memory_journal "
                    "WHERE user_id = :uid AND consolidated = FALSE"
                ),
                {"uid": user_id},
            ).scalar()
            revision = conn.execute(
                text(
                    f"SELECT revision FROM {self._schema}.memory_meta "
                    "WHERE user_id = :uid"
                ),
                {"uid": user_id},
            ).scalar()
        return {
            "by_type": by_type,
            "total": sum(by_type.values()),
            "pending_reviews": int(pending_reviews or 0),
            "journal_pending": int(journal_pending or 0),
            "revision": int(revision or 0),
        }

    def clear_user(self, user_id: str, scope: str = "all") -> dict[str, int]:
        scope = (scope or "all").lower()
        deleted: dict[str, int] = {}
        with self._engine.begin() as conn:
            if scope in ("all", "journal"):
                deleted["journal"] = conn.execute(
                    text(
                        f"DELETE FROM {self._schema}.memory_journal "
                        "WHERE user_id = :uid"
                    ),
                    {"uid": user_id},
                ).rowcount or 0
            if scope == "all":
                for table in (
                    "memory_items", "memory_review", "memory_events",
                    "memory_item_history", "memory_meta",
                ):
                    deleted[table] = conn.execute(
                        text(
                            f"DELETE FROM {self._schema}.{table} "
                            "WHERE user_id = :uid"
                        ),
                        {"uid": user_id},
                    ).rowcount or 0
            elif scope == "episodic":
                deleted["episodic"] = conn.execute(
                    text(
                        f"DELETE FROM {self._schema}.memory_items "
                        "WHERE user_id = :uid AND type = 'episodic'"
                    ),
                    {"uid": user_id},
                ).rowcount or 0
            elif scope == "semantic":
                deleted["semantic"] = conn.execute(
                    text(
                        f"DELETE FROM {self._schema}.memory_items "
                        "WHERE user_id = :uid AND type = 'semantic'"
                    ),
                    {"uid": user_id},
                ).rowcount or 0
            elif scope == "review":
                deleted["review"] = conn.execute(
                    text(
                        f"DELETE FROM {self._schema}.memory_review "
                        "WHERE user_id = :uid"
                    ),
                    {"uid": user_id},
                ).rowcount or 0
        return deleted

    # ============================================================
    # Journal / worker
    # ============================================================

    def append_journal(
        self,
        *,
        user_id: str,
        thread_id: str,
        turn_index: int,
        user_text: str,
        assistant_text: str,
        tool_notes: str = "",
        used_ids: Sequence[str] | None = None,
        recalled_text: str = "",
        consolidated: bool = False,
    ) -> str:
        row_id = f"turn_{thread_id}_{turn_index}"
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    f"INSERT INTO {self._schema}.memory_journal "
                    "(id, user_id, thread_id, turn_index, user_text, "
                    " assistant_text, tool_notes, used_ids, recalled_text, "
                    " consolidated) "
                    "VALUES (:id, :uid, :tid, :idx, :user_text, :assistant, "
                    " :tool_notes, CAST(:used AS text[]), :recalled, :consolidated) "
                    "ON CONFLICT (id) DO NOTHING"
                ),
                {
                    "id": row_id,
                    "uid": user_id,
                    "tid": thread_id,
                    "idx": turn_index,
                    "user_text": user_text,
                    "assistant": assistant_text,
                    "tool_notes": tool_notes,
                    "used": list(used_ids or []),
                    "recalled": recalled_text[:6000],
                    "consolidated": consolidated,
                },
            )
        return row_id

    def claim_journal(
        self, user_id: str, worker_id: str, limit: int = 20
    ) -> list[dict]:
        sql = f"""
        WITH claimed AS (
            SELECT id FROM {self._schema}.memory_journal
            WHERE user_id = :uid
              AND consolidated = FALSE
              AND (claimed_at IS NULL
                   OR claimed_at < now() - interval '10 minutes')
            ORDER BY created_at
            FOR UPDATE SKIP LOCKED
            LIMIT :limit
        )
        UPDATE {self._schema}.memory_journal j
        SET claimed_by = :worker, claimed_at = now()
        FROM claimed
        WHERE j.id = claimed.id
        RETURNING j.*
        """
        with self._engine.begin() as conn:
            rows = conn.execute(
                text(sql),
                {"uid": user_id, "worker": worker_id, "limit": limit},
            ).mappings().all()
        return [dict(row) for row in rows]

    def mark_consolidated(self, user_id: str, ids: Sequence[str]) -> None:
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    f"UPDATE {self._schema}.memory_journal "
                    "SET consolidated = TRUE, consolidated_at = now(), "
                    "    claimed_by = NULL, claimed_at = NULL "
                    "WHERE user_id = :uid AND id = ANY(:ids)"
                ),
                {"uid": user_id, "ids": list(ids)},
            )

    def pending_users(self, limit: int = 50) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT user_id FROM {self._schema}.memory_journal "
                    "WHERE consolidated = FALSE "
                    "GROUP BY user_id ORDER BY min(created_at) LIMIT :limit"
                ),
                {"limit": limit},
            ).all()
        return [row[0] for row in rows]

    def pending_count(self, user_id: str) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(
                text(
                    f"SELECT pending_count FROM {self._schema}.memory_meta "
                    "WHERE user_id = :uid"
                ),
                {"uid": user_id},
            ).scalar()
        return int(value or 0)

    def revision(self, user_id: str) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(
                text(
                    f"SELECT revision FROM {self._schema}.memory_meta "
                    "WHERE user_id = :uid"
                ),
                {"uid": user_id},
            ).scalar()
        return int(value or 0)

    def last_consolidated_at(self, user_id: str):
        with self._engine.connect() as conn:
            return conn.execute(
                text(
                    f"SELECT last_consolidated_at FROM {self._schema}.memory_meta "
                    "WHERE user_id = :uid"
                ),
                {"uid": user_id},
            ).scalar()

    def oldest_pending_at(self, user_id: str):
        with self._engine.connect() as conn:
            return conn.execute(
                text(
                    f"SELECT min(created_at) FROM {self._schema}.memory_journal "
                    "WHERE user_id = :uid AND consolidated = FALSE"
                ),
                {"uid": user_id},
            ).scalar()

    def invalidate_by_id(
        self, user_id: str, item_id: str, by: str | None = None
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                text(
                    f"UPDATE {self._schema}.memory_items "
                    "SET invalidated_at = now(), supersedes = :by "
                    "WHERE user_id = :uid AND id = :id "
                    "  AND invalidated_at IS NULL"
                ),
                {"uid": user_id, "id": item_id, "by": by},
            )
        return bool(result.rowcount)

    def touch(self, user_id: str, ids: Sequence[str]) -> None:
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    f"UPDATE {self._schema}.memory_items "
                    "SET access_count = access_count + 1, "
                    "    last_accessed_at = now() "
                    "WHERE user_id = :uid AND id = ANY(:ids)"
                ),
                {"uid": user_id, "ids": list(ids)},
            )

    def add_review(
        self, user_id: str, item_id: str, kind: str, payload: dict
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    f"INSERT INTO {self._schema}.memory_review "
                    "(user_id, item_id, kind, payload) "
                    "VALUES (:uid, :item, :kind, CAST(:payload AS jsonb))"
                ),
                {
                    "uid": user_id,
                    "item": item_id,
                    "kind": kind,
                    "payload": json.dumps(payload, ensure_ascii=False),
                },
            )

    def record_event(
        self, user_id: str, kind: str, payload: dict | None = None
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    f"INSERT INTO {self._schema}.memory_events "
                    "(user_id, kind, payload) "
                    "VALUES (:uid, :kind, CAST(:payload AS jsonb))"
                ),
                {
                    "uid": user_id,
                    "kind": kind,
                    "payload": json.dumps(payload or {}, ensure_ascii=False),
                },
            )

    def list_events(
        self, user_id: str, limit: int = 50
    ) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT id, kind, payload, created_at "
                    f"FROM {self._schema}.memory_events "
                    "WHERE user_id = :uid "
                    "ORDER BY created_at DESC LIMIT :limit"
                ),
                {"uid": user_id, "limit": max(1, min(limit, 200))},
            ).mappings().all()
        out = []
        for row in rows:
            value = dict(row)
            value["created_at"] = _iso(value.get("created_at"))
            out.append(value)
        return out

    def cleanup_journal(self, ttl_days: int = 14) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                text(
                    f"DELETE FROM {self._schema}.memory_journal "
                    "WHERE consolidated = TRUE AND consolidated_at < "
                    "      now() - make_interval(days => :ttl)"
                ),
                {"ttl": ttl_days},
            )
        return int(result.rowcount or 0)

    @contextmanager
    def transaction(self, user_id: str):
        """Per-user write transaction, serialized across processes."""
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "SELECT pg_advisory_xact_lock("
                    "hashtextextended(:uid, 0))"
                ),
                {"uid": user_id},
            )
            yield conn

    # ============================================================
    # Helpers
    # ============================================================

    @staticmethod
    def _row_value(row) -> dict[str, Any]:
        value = dict(row)
        value.pop("search_vector", None)
        for field in (
            "created_at", "updated_at", "valid_from",
            "invalidated_at", "last_accessed_at",
        ):
            if value.get(field) is not None:
                value[field] = _iso(value[field])
        value["source"] = value.get("source") or {}
        value["tags"] = list(value.get("tags") or [])
        value["search_terms"] = str(value.get("search_terms") or "")
        return value

    # ============================================================
    # Async wrappers
    # ============================================================

    async def aget(self, namespace, key):
        return self.get(namespace, key)

    async def aput(self, namespace, key, value):
        return self.put(namespace, key, value)

    async def adelete(self, namespace, key):
        return self.delete(namespace, key)

    async def asearch(
        self, namespace_prefix, *, query=None, filter=None,
        limit=100, offset=0,
    ):
        return self.search(
            namespace_prefix, query=query, filter=filter,
            limit=limit, offset=offset,
        )

    async def alist_namespaces(self, *, prefix=None, max_depth=None):
        return self.list_namespaces(prefix=prefix, max_depth=max_depth)

    def batch(self, ops: Sequence[Op]) -> list[Result]:
        results: list[Result] = []
        for op in ops:
            kind = op[0]
            if kind == "get":
                results.append(self.get(op[1], op[2]))
            elif kind == "put":
                results.append(self.put(op[1], op[2], op[3]))
            elif kind == "search":
                results.append(self.search(op[1], **(op[2] if len(op) > 2 else {})))
            elif kind == "delete":
                self.delete(op[1], op[2])
                results.append(None)
            else:
                results.append(None)
        return results

    async def abatch(self, ops: Sequence[Op]) -> list[Result]:
        return self.batch(ops)


# ============================================================
# Process singleton
# ============================================================

_memory_store: Any = None
_memory_store_lock = threading.Lock()


def get_memory_store():
    """Return the process-wide memory store.

    ``MEMORY_BACKEND=mongo`` keeps the legacy behaviour (useful for rollback).
    If PostgreSQL is unreachable we log loudly and fall back to Mongo so a dev
    machine without compose still starts; production should set
    ``MEMORY_FALLBACK_MONGO=0`` and surface "memory unavailable" instead.
    """
    global _memory_store
    if _memory_store is not None:
        return _memory_store

    with _memory_store_lock:
        if _memory_store is not None:
            return _memory_store

        backend = (os.getenv("MEMORY_BACKEND", "postgres") or "postgres").strip().lower()
        if backend == "mongo":
            from ..store import get_store

            _memory_store = get_store()
            return _memory_store

        try:
            _memory_store = PostgresMemoryRepository.from_env()
            log.info("Memory backend: PostgreSQL")
            return _memory_store
        except Exception as exc:
            fallback = os.getenv("MEMORY_FALLBACK_MONGO", "1").strip().lower()
            if fallback in ("0", "false", "no", "off"):
                raise
            log.warning(
                "PostgreSQL memory unavailable (%s); falling back to Mongo. "
                "Set MEMORY_FALLBACK_MONGO=0 to fail loudly instead.",
                exc,
            )
            from ..store import get_store

            _memory_store = get_store()
            return _memory_store


def reset_memory_store_for_tests() -> None:
    global _memory_store
    with _memory_store_lock:
        _memory_store = None