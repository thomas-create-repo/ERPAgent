"""Inject the final-response format contract only when it is needed.

The main agent should not carry a 1k-character Markdown rulebook on every
model call.  A final answer is synthesized after the last tool result, so the
middleware appends a compact format block only when the most recent message is
a tool result.  Simple greetings (no tools) never see it.

This is deliberately a prompt-timing fix, not an intent router: the model still
decides what to say and which tools to call.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import SystemMessage, ToolMessage

FINAL_FORMAT = """## 最终输出格式
- 中文，结论先行。表格 ≤4 列，表头/分隔行/数据行列数一致，表格前后空行。
- 标题、列表、代码块独立成行，块之间空行。
- 图表用 ![标题](URL)，文件链接单独成行。"""


def _system_text(message: SystemMessage | None) -> str:
    if message is None:
        return ""
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(block.get("text", ""))
            for block in content
            if isinstance(block, dict) and block.get("text")
        )
    return str(content)


def _is_tool_result(request: ModelRequest[Any]) -> bool:
    state = getattr(request, "state", None)
    messages = state.get("messages") if isinstance(state, dict) else None
    if not messages:
        return False
    last = messages[-1]
    return isinstance(last, ToolMessage) or str(getattr(last, "type", "")) == "tool"


def _append_format(request: ModelRequest[Any]) -> ModelRequest[Any]:
    if not _is_tool_result(request):
        return request
    base = _system_text(request.system_message)
    if FINAL_FORMAT in base:
        return request
    return dataclasses.replace(
        request,
        system_message=SystemMessage(content=base + "\n\n" + FINAL_FORMAT),
    )


class FinalFormatMiddleware(AgentMiddleware):
    """Append final-output formatting rules only after a tool result."""

    @property
    def name(self) -> str:
        return "FinalFormatMiddleware"

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any]:
        return handler(_append_format(request))

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        return await handler(_append_format(request))


__all__ = ["FINAL_FORMAT", "FinalFormatMiddleware"]
