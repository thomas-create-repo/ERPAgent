"""把用户偏好注入主 Agent 的系统提示。

偏好是按作用域生效的配置，不做相似度检索。只在主 Agent 上挂载；子 Agent
通过主 Agent 的委派内容拿到具体参数（例如 ``output_format``）。
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallResult,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import SystemMessage

from ..log_utils import middleware_logger
from ..memory.preferences import PREFERENCES_SLOT, build_preferences_block
from ..memory.repository import MemoryRepository


class PreferenceMiddleware(AgentMiddleware):
    def __init__(
        self,
        repo: MemoryRepository | None,
        user_id: str = "default_user",
    ) -> None:
        self._repo = repo
        self._user_id = user_id or "default_user"

    @property
    def name(self) -> str:
        return "PreferenceMiddleware"

    def _preferences(self) -> str:
        try:
            return build_preferences_block(self._repo, self._user_id) or "（无）"
        except Exception as exc:
            middleware_logger.warning(f"Preference injection failed: {exc}")
            return "（无）"

    def _refresh(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        if self._repo is None:
            return request
        block = self._preferences()
        message_obj = request.system_message
        if message_obj is None:
            return request

        blocks = list(message_obj.content_blocks)
        replaced = False
        for index, item in enumerate(blocks):
            if item.get("type") != "text":
                continue
            text = item.get("text", "")
            if PREFERENCES_SLOT in text:
                blocks[index] = {**item, "text": text.replace(PREFERENCES_SLOT, block)}
                replaced = True

        if not replaced:
            blocks.append({"type": "text", "text": "\n" + block})
        return request.override(system_message=SystemMessage(content=blocks))

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelCallResult[Any]:
        return handler(self._refresh(request))

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelCallResult[Any]:
        refreshed = await asyncio.to_thread(self._refresh, request)
        return await handler(refreshed)