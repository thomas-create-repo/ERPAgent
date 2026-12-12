"""进程内 Agent 后端：网关直接构建并运行 erpflow 的图。

``AGENT_BACKEND=local``（默认）时使用，替代 LangGraph Server + SDK：

- checkpointer / store 都在本进程内，不再有「框架注入进程内 Store」的问题
- 只输出 ``(namespace, mode, chunk)``，形状由 ``langgraph_adapter`` 统一
- 审批中断的恢复同样走 ``Command(resume=...)``
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from langgraph.types import Command

from erpflow.agent.graph_cache import get_or_build
from erpflow.schema import ProcurementContext

# 与 server 模式的 STREAM_MODES 等价：messages-tuple 在进程内就是 messages。
STREAM_MODES = ["messages", "values"]


def _config(thread_id: str, user_id: str, username: str) -> dict:
    """与 server 模式保持同一份 configurable：图工厂只读这里。"""
    return {
        "configurable": {
            "thread_id": thread_id,
            "user_id": user_id,
            "username": username,
        }
    }


async def stream_agent(
    *,
    message: str,
    thread_id: str,
    user_id: str,
    username: str,
    resume_payload: dict | None = None,
) -> AsyncIterator[tuple[tuple[str, ...], str, Any]]:
    """运行一轮对话，产出 ``(namespace, mode, chunk)``。

    ``thread_id`` 传 UUID5 映射后的 id，与 checkpointer 中的 thread 保持一致。
    """
    graph = await asyncio.to_thread(
        get_or_build,
        ProcurementContext(user_id=user_id, username=username),
    )

    if resume_payload is not None:
        graph_input: Any = Command(
            resume=resume_payload.get("resume"),
            update=resume_payload.get("update"),
        )
    else:
        graph_input = {"messages": [{"role": "user", "content": message}]}

    async for namespace, mode, chunk in graph.astream(
        graph_input,
        config=_config(thread_id, user_id, username),
        stream_mode=STREAM_MODES,
        subgraphs=True,
    ):
        yield tuple(namespace), mode, chunk