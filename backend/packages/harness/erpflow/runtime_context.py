"""每个流式 Agent 请求的轻量运行时上下文。

LangChain 工具实例在 Agent 构建时创建，不能把特定用户的 Store 或用户 ID
闭包进全局工具对象；ContextVar 让同一个工具在并发请求中仍能读取自己的上下文。

这里有两个 Store：
- ``store``：LangGraph 通用 Store（PostgreSQL），给 skills / web_fetch 用
- ``memory_store``：记忆专用 Store（Postgres），给 read_memory / remember 用
两者分开，避免把技能写入记忆库，或把记忆写入技能库。
"""
from __future__ import annotations

from contextvars import ContextVar, Token

from langgraph.store.base import BaseStore

_current_user_id: ContextVar[str] = ContextVar(
    "erp_agent_current_user_id", default="default_user"
)
_current_store: ContextVar[BaseStore | None] = ContextVar(
    "erp_agent_current_store", default=None
)
_current_memory_store: ContextVar[BaseStore | None] = ContextVar(
    "erp_agent_current_memory_store", default=None
)


def bind_runtime(
    user_id: str,
    store: BaseStore | None,
    memory_store: BaseStore | None = None,
) -> tuple[
    Token[str],
    Token[BaseStore | None],
    Token[BaseStore | None],
]:
    """绑定本请求的 user/store/memory_store，供工具读取。"""
    return (
        _current_user_id.set(user_id),
        _current_store.set(store),
        _current_memory_store.set(memory_store if memory_store is not None else store),
    )


def reset_runtime(
    tokens: tuple[
        Token[str],
        Token[BaseStore | None],
        Token[BaseStore | None],
    ],
) -> None:
    """复位 ``bind_runtime`` 产生的上下文。"""
    user_token, store_token, memory_token = tokens
    _current_user_id.reset(user_token)
    _current_store.reset(store_token)
    _current_memory_store.reset(memory_token)


def get_current_user_id() -> str:
    return _current_user_id.get()


def get_current_store() -> BaseStore | None:
    return _current_store.get()


def get_current_memory_store() -> BaseStore | None:
    return _current_memory_store.get()