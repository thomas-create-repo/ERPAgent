"""PostgreSQL 持久化 Store（替代 InMemoryStore）。

基于 LangGraph ``BaseStore`` 接口，使用 PostgreSQL 作为后端。给：
- 用户自定义 Skills（``persisted-skills``）
- 旧版用户偏好（``user-preferences``）
- web_fetch 缓存等跨会话通用数据

与记忆库分开：记忆走 :mod:`erpflow.memory.repository` 的专用表与 FTS；
这里复用 langgraph-checkpoint-postgres 提供的 ``PostgresStore``，表落在
``agent_state`` schema（与 checkpoint / 网关会话同一个库）。

Store 是同步接口（Agent 装配在 graph-build 线程里执行），所以使用 psycopg
同步连接池；进程内单例。
"""

from __future__ import annotations

import atexit
import os
import threading
from typing import Any

from erpflow.log_utils import web_logger

_store: Any = None
_pool: Any = None
_lock = threading.Lock()


def _allow_memory_fallback() -> bool:
    raw = os.getenv("STORE_FALLBACK_MEMORY", "1")
    return raw.strip().lower() in ("1", "true", "yes", "on")


def get_store():
    """返回进程内共享的 Store；首次调用时创建。

    PostgreSQL 不可用时默认回退 InMemoryStore（与 checkpointer 策略一致），
    本地没起 compose 也能开发；生产可设置 ``STORE_FALLBACK_MEMORY=0`` 让
    启动直接失败，避免技能/偏好静默不落盘。
    """
    global _store, _pool
    if _store is not None:
        return _store

    with _lock:
        if _store is not None:
            return _store

        from .config import (
            AGENT_DB_CONNECT_TIMEOUT_SECONDS,
            AGENT_DB_SCHEMA,
            AGENT_DB_URL,
        )
        from .state_db import (
            ensure_state_schema,
            search_path_options,
            to_libpq_conninfo,
        )

        try:
            from langgraph.store.postgres import PostgresStore
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool

            pool = ConnectionPool(
                conninfo=to_libpq_conninfo(AGENT_DB_URL),
                kwargs={
                    "autocommit": True,
                    "prepare_threshold": 0,
                    "row_factory": dict_row,
                    "options": search_path_options(AGENT_DB_SCHEMA),
                    "connect_timeout": AGENT_DB_CONNECT_TIMEOUT_SECONDS,
                },
                min_size=1,
                max_size=5,
                open=False,
                name="erp-agent-store",
            )
            pool.open(wait=True, timeout=AGENT_DB_CONNECT_TIMEOUT_SECONDS)
            with pool.connection() as conn:
                ensure_state_schema(conn, AGENT_DB_SCHEMA)
            candidate = PostgresStore(pool)
            candidate.setup()
            _pool = pool
            _store = candidate
            web_logger.info(f"PostgresStore initialized: {AGENT_DB_SCHEMA}")
        except Exception as exc:
            if _pool is not None:
                try:
                    _pool.close()
                except Exception:
                    pass
                _pool = None
            if not _allow_memory_fallback():
                raise
            from langgraph.store.memory import InMemoryStore

            web_logger.warning(f"Postgres store unavailable ({exc}); falling back to InMemoryStore. Skills/preferences will NOT survive a restart. Set STORE_FALLBACK_MEMORY=0 to fail fast.")
            _store = InMemoryStore()

    return _store


def close_store() -> None:
    """关闭连接池（测试/进程关停用）。"""
    global _store, _pool
    with _lock:
        if _pool is not None:
            _pool.close()
        _pool = None
        _store = None


atexit.register(close_store)


__all__ = ["close_store", "get_store"]
