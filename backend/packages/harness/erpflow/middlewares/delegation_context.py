"""Pass prior query result IDs to data/report subagents.

Subagents only receive a ``HumanMessage`` containing the task description; they
do not see the main agent's message history.  This middleware appends a small
list of recent ``result_id`` values so the subagent can call
``get_query_result`` instead of re-running the same SQL.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from ..data.query import CONVERSATION_HEADER
from ..data.results import QueryResultStore

ToolResult = ToolMessage | Command[Any]

DATA_SUBAGENTS = frozenset({"sql-analyst", "report-writer"})
HEADER = "## 已有查询结果（系统自动附带）"
_MAX_RESULTS = 5
_SQL_PREVIEW = 240
_MAX_TASK_RESULT_CHARS = 6_000
_MAX_TURNS = 6
_MAX_TURN_CHARS = 500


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


def _content(message: Any) -> str:
    content = getattr(message, "content", "") or ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return " ".join(parts)
    return str(content)


def _conversation_block(state: Any) -> str:
    messages = state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)
    selected: list[tuple[str, str]] = []
    for message in messages or []:
        role = str(getattr(message, "type", "") or "")
        if role not in ("human", "ai", "assistant"):
            continue
        text = " ".join(_content(message).split())
        if not text:
            continue
        label = "用户" if role == "human" else "助手"
        selected.append((label, text[:_MAX_TURN_CHARS]))
    if not selected:
        return ""
    return CONVERSATION_HEADER + "\n" + "\n".join(
        f"{label}: {text}" for label, text in selected[-_MAX_TURNS:]
    )


def _with_context(request: ToolCallRequest) -> ToolCallRequest:
    call = request.tool_call or {}
    if call.get("name") != "task":
        return request
    args = dict(call.get("args") or {})
    if args.get("subagent_type") not in DATA_SUBAGENTS:
        return request
    description = str(args.get("description") or "")
    if HEADER in description or CONVERSATION_HEADER in description:
        return request
    blocks = []
    conversation = _conversation_block(request.state)
    if conversation:
        blocks.append(conversation)
    result_block = _block()
    if result_block:
        blocks.append(result_block)
    if not blocks:
        return request
    args["description"] = description.rstrip() + "\n\n" + "\n\n".join(blocks)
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
        request = _with_context(request)
        return _limit_task_result(request, handler(request))

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolResult]],
    ) -> ToolResult:
        request = await asyncio.to_thread(_with_context, request)
        return _limit_task_result(request, await handler(request))


__all__ = ["DATA_SUBAGENTS", "DelegationContextMiddleware"]


def _truncate_text(text: str) -> str:
    if len(text) <= _MAX_TASK_RESULT_CHARS:
        return text
    prefix = text[:_MAX_TASK_RESULT_CHARS]
    cut = prefix.rfind("\n")
    if cut > _MAX_TASK_RESULT_CHARS * 0.7:
        prefix = prefix[:cut]
    links = list(dict.fromkeys(re.findall(r"https?://[^\s)\]>]+", text)))
    result_ids = list(dict.fromkeys(re.findall(r"\bqr_[0-9a-f]{16}\b", text)))
    note = [
        "",
        f"[系统截断：子 Agent 结果超过 {_MAX_TASK_RESULT_CHARS} 字符，"
        "避免主回答重复长表/长文；完整内容可用 result_id 或链接查看]",
    ]
    if result_ids:
        note.append("result_id: " + ", ".join(result_ids))
    if links:
        note.append("链接：")
        note.extend(links)
    return prefix.rstrip() + "\n".join(note)


def _limit_task_result(request: ToolCallRequest, result: ToolResult) -> ToolResult:
    call = request.tool_call or {}
    if call.get("name") != "task":
        return result
    if (call.get("args") or {}).get("subagent_type") not in DATA_SUBAGENTS:
        return result

    if isinstance(result, ToolMessage) and isinstance(result.content, str):
        text = _truncate_text(result.content)
        if text != result.content:
            return result.model_copy(update={"content": text})
        return result

    if isinstance(result, Command) and isinstance(result.update, dict):
        messages = result.update.get("messages")
        if not messages:
            return result
        changed = False
        new_messages = []
        for message in messages:
            if isinstance(message, ToolMessage) and isinstance(message.content, str):
                text = _truncate_text(message.content)
                if text != message.content:
                    changed = True
                    message = message.model_copy(update={"content": text})
            new_messages.append(message)
        if changed:
            update = {**result.update, "messages": new_messages}
            return Command(update=update, goto=result.goto, graph=result.graph)
    return result
