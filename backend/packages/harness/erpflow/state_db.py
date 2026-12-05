"""PostgreSQL 状态库：连接串归一化、schema DDL。

Mongo 移除后，网关会话、沙箱映射、LangGraph checkpoint 与 Store 统一落在
同一个 PostgreSQL 数据库（默认 ``agent_state`` schema）。

这里只依赖 psycopg / 标准库，不依赖 FastAPI 或 Agent 运行时，方便
checkpointer（按文件路径加载）和网关仓储共用。
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SQLALCHEMY_DRIVERS = (
    "postgresql+psycopg2",
    "postgresql+psycopg",
    "postgresql+asyncpg",
    "postgres+psycopg2",
)


def validate_schema(schema: str) -> str:
    """schema 会拼进 DDL，只允许普通标识符。"""
    schema = (schema or "").strip()
    if not _SCHEMA_RE.match(schema):
        raise ValueError(f"invalid PostgreSQL schema: {schema!r}")
    return schema


def to_libpq_conninfo(url: str) -> str:
    """把 SQLAlchemy URL 归一化成 psycopg/libpq 可用的连接串。

    项目历史配置使用 ``postgresql+psycopg2://...``；psycopg 3 与
    langgraph-checkpoint-postgres 只接受 ``postgresql://...``。
    """
    raw = (url or "").strip()
    if not raw:
        raise ValueError("AGENT_DB_URL is empty")
    parts = urlsplit(raw)
    scheme = parts.scheme
    for prefix in _SQLALCHEMY_DRIVERS:
        if scheme == prefix:
            scheme = "postgresql"
            break
    if scheme == "postgres":
        scheme = "postgresql"
    if scheme != "postgresql":
        raise ValueError(f"unsupported PostgreSQL URL scheme: {parts.scheme!r}")
    return urlunsplit((scheme, parts.netloc, parts.path, parts.query, parts.fragment))


def search_path_options(schema: str) -> str:
    """libpq ``options``：让 LangGraph 的未限定表名落在 agent_state。"""
    schema = validate_schema(schema)
    return f"-c search_path={schema},public"


def state_schema_statements(schema: str) -> list[str]:
    """业务状态表 DDL（会话 / 展示消息 / trace / 沙箱映射）。

    返回逐条语句：psycopg 扩展协议不允许多条语句放进一次 execute，
    checkpointer/store 的连接又配置了 ``prepare_threshold=0``。
    """
    schema = validate_schema(schema)
    sql = f"""
CREATE SCHEMA IF NOT EXISTS {schema};

CREATE TABLE IF NOT EXISTS {schema}.conversations (
    thread_id   TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT '新对话',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_conversations_user_updated
    ON {schema}.conversations (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS {schema}.display_messages (
    thread_id   TEXT PRIMARY KEY,
    messages    JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.harness_traces (
    thread_id   TEXT PRIMARY KEY,
    trace       JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.sandbox_cache (
    user_id            TEXT PRIMARY KEY,
    container_name     TEXT NOT NULL,
    container_id       TEXT,
    state              TEXT NOT NULL DEFAULT 'cached',
    created_at         TIMESTAMPTZ,
    claimed_at         TIMESTAMPTZ,
    last_active_at     TIMESTAMPTZ,
    active_runs        INTEGER NOT NULL DEFAULT 0,
    lease_last_updated TIMESTAMPTZ,
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_sandbox_cache_container
    ON {schema}.sandbox_cache (container_name);

CREATE TABLE IF NOT EXISTS {schema}.artifacts (
    artifact_id    TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL,
    kind           TEXT NOT NULL,
    relative_path  TEXT NOT NULL,
    object_key     TEXT NOT NULL UNIQUE,
    filename       TEXT NOT NULL,
    content_type   TEXT NOT NULL,
    size           BIGINT NOT NULL,
    sha256         TEXT NOT NULL,
    thread_id      TEXT,
    status         TEXT NOT NULL DEFAULT 'ready',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_artifacts_user_kind
    ON {schema}.artifacts (user_id, kind, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_artifacts_thread
    ON {schema}.artifacts (thread_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_artifacts_ready_path
    ON {schema}.artifacts (user_id, kind, relative_path)
    WHERE status = 'ready';
"""
    return [stmt.strip() for stmt in sql.split(";") if stmt.strip()]


def state_schema_sql(schema: str) -> str:
    """兼容文本视图；执行请用 ``state_schema_statements``。"""
    return ";\n\n".join(state_schema_statements(schema)) + ";"


def ensure_state_schema(conn, schema: str) -> None:
    """同步 psycopg 连接上执行 DDL；调用方负责 autocommit/事务。"""
    with conn.cursor() as cur:
        for stmt in state_schema_statements(schema):
            cur.execute(stmt)


async def ensure_state_schema_async(conn, schema: str) -> None:
    """异步 psycopg 连接上执行 DDL。"""
    async with conn.cursor() as cur:
        for stmt in state_schema_statements(schema):
            await cur.execute(stmt)


__all__ = [
    "ensure_state_schema",
    "ensure_state_schema_async",
    "search_path_options",
    "state_schema_sql",
    "state_schema_statements",
    "to_libpq_conninfo",
    "validate_schema",
]
