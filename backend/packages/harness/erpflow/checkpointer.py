"""Checkpointer 工厂（LangGraph Server 入口）。

``langgraph.json`` 的 ``checkpointer.path`` 指向本模块的 ``make_checkpointer``，
server 启动时按文件路径加载（不是按包导入），所以**这里必须用绝对 import**：
相对 import 会报 "attempted relative import with no known parent package"。

存储统一走 PostgreSQL（与网关会话、记忆、沙箱映射同一个库），默认 schema
``agent_state``；``AGENT_DB_URL`` 为空时复用 ``ERP_DB_URL``。
Postgres 不可用时默认回退 InMemorySaver，可在生产设置
``CHECKPOINT_FALLBACK_MEMORY=0`` 让启动直接失败，避免静默丢 checkpoint。
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from erpflow.log_utils import agent_logger


def _allow_memory_fallback() -> bool:
    raw = os.getenv("CHECKPOINT_FALLBACK_MEMORY", "1")
    return raw.strip().lower() in ("1", "true", "yes", "on")


def make_checkpointer():
    """返回 Postgres checkpointer 的异步上下文管理器。

    server 的 ``_yield_checkpointer`` 支持返回 async context manager，并在
    每个事件循环中只进入一次；连接池和 saver 生命周期因此与 server 一致。
    """
    return _postgres_checkpointer()


@asynccontextmanager
async def _postgres_checkpointer():
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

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

    pool = None
    try:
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
            name="erp-agent-checkpoint",
        )
        await pool.open(wait=True, timeout=AGENT_DB_CONNECT_TIMEOUT_SECONDS)
        # 先建 schema，PostgresSaver.setup() 的未限定表名会落在 search_path 里。
        async with pool.connection() as conn:
            await ensure_state_schema_async(conn, AGENT_DB_SCHEMA)
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        agent_logger.info(f"Checkpointer: PostgreSQL ({AGENT_DB_SCHEMA})")
    except Exception as exc:
        if pool is not None:
            await pool.close()
        if not _allow_memory_fallback():
            raise
        from langgraph.checkpoint.memory import InMemorySaver

        agent_logger.warning(f"Postgres checkpointer unavailable ({exc}); falling back to InMemorySaver. Checkpoints will NOT survive a restart. Set CHECKPOINT_FALLBACK_MEMORY=0 to fail fast.")
        yield InMemorySaver()
        return

    try:
        yield saver
    finally:
        await pool.close()


__all__ = ["make_checkpointer"]
