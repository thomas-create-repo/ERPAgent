"""PostgreSQL 连接池（网关层）。

会话/展示消息/trace 与 LangGraph checkpoint、Store、沙箱映射共用同一个
PostgreSQL 数据库（默认 ``agent_state`` schema），通过 ``AGENT_DB_URL`` 配置；
为空时复用 ``ERP_DB_URL``。
"""

from __future__ import annotations

from erpflow.config import (
    AGENT_DB_CONNECT_TIMEOUT_SECONDS,
    AGENT_DB_SCHEMA,
    AGENT_DB_URL,
)
from erpflow.state_db import (
    ensure_state_schema_async,
    search_path_options,
    to_libpq_conninfo,
)

_pool = None
_schema_ready = False


async def get_pool():
    """返回进程级异步连接池；首次调用时建 schema。"""
    global _pool, _schema_ready
    if _pool is None:
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        pool = AsyncConnectionPool(
            conninfo=to_libpq_conninfo(AGENT_DB_URL),
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
                "options": search_path_options(AGENT_DB_SCHEMA),
                "connect_timeout": AGENT_DB_CONNECT_TIMEOUT_SECONDS,
            },
            min_size=1,
            max_size=10,
            open=False,
            name="erp-agent-gateway",
        )
        await pool.open(wait=True, timeout=AGENT_DB_CONNECT_TIMEOUT_SECONDS)
        _pool = pool

    if not _schema_ready:
        async with _pool.connection() as conn:
            await ensure_state_schema_async(conn, AGENT_DB_SCHEMA)
        _schema_ready = True
    return _pool


async def close_postgres_pool() -> None:
    """关闭连接池（FastAPI lifespan 收尾）。"""
    global _pool, _schema_ready
    if _pool is not None:
        await _pool.close()
    _pool = None
    _schema_ready = False
