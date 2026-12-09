"""Pass prior query result IDs to data/report subagents.

Subagents only receive a ``HumanMessage`` containing the task description; they
do not see the main agent's message history.  This middleware appends a small
list of recent ``result_id`` values so the subagent can call
``get_query_result`` instead of re-running the same SQL.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from ..data.results import QueryResultStore

ToolResult = ToolMessage | Command[Any]

DATA_SUBAGENTS = frozenset({"sql-analyst", "report-writer"})
HEADER = "## 已有查询结果（系统自动附带）"
_MAX_RESULTS = 5
_SQL_PREVIEW = 240


def _block() -> str:
    try:
        recent = QueryResultStore().list_recent(limit=_MAX_RESULTS)
    except Exception:
        return ""
    if not recent:
        return ""
    lines = [
        HEADER,
        "以下 result_id 来自本会话已执行的只读查询。需要完整数据时调用 "
        "`get_query_result(result_id)`，不要重复执行相同 SQL。",
    ]
    for item in recent:
        sql = str(item.get("sql") or "").replace("\n", " ")[:_SQL_PREVIEW]
        lines.append(
            f"- {item.get('result_id')}: rows={item.get('row_count')} "
            f"truncated={item.get('truncated')} created={item.get('created_at')} "
            f"sql={sql}"
        )
    return "\n".join(lines)


def _with_context(request: ToolCallRequest) -> ToolCallRequest:
    call = request.tool_call or {}
    if call.get("name") != "task":
        return request
    args = dict(call.get("args") or {})
    if args.get("subagent_type") not in DATA_SUBAGENTS:
        return request
    description = str(args.get("description") or "")
    if HEADER in description:
        return request
    block = _block()
    if not block:
        return request
    args["description"] = description.rstrip() + "\n\n" + block
    return request.override(tool_call={**call, "args": args})


class DelegationContextMiddleware(AgentMiddleware):
    """Attach recent query-result IDs to ``task`` calls for data subagents."""

    @property
    def name(self) -> str:
        return "DelegationContextMiddleware"

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolResult],
    ) -> ToolResult:
        return handler(_with_context(request))

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolResult]],
    ) -> ToolResult:
        return await handler(await asyncio.to_thread(_with_context, request))


__all__ = ["DATA_SUBAGENTS", "DelegationContextMiddleware"]
