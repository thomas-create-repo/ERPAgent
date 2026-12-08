"""Inject a small cross-session memory block before each model call."""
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
from ..memory.config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from ..memory.injection import MEMORY_SLOT, build_block
from ..memory.preferences import PREFERENCES_SLOT, build_preferences_block
from ..memory.repository import MemoryRepository
from ..run_config import current_thread_id


def _last_human_text(messages) -> str:
    for message in reversed(messages or []):
        if str(getattr(message, "type", "") or "") != "human":
            continue
        content = getattr(message, "content", "")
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
    return ""


class MemoryRetrievalMiddleware(AgentMiddleware):
    def __init__(
        self,
        repo: MemoryRepository | None,
        user_id: str = "default_user",
        config: MemoryConfig | None = None,
    ) -> None:
        self._repo = repo
        self._user_id = user_id or "default_user"
        self._config = config or DEFAULT_MEMORY_CONFIG
        self._cache: dict[tuple, str] = {}

    @property
    def name(self) -> str:
        return "MemoryRetrievalMiddleware"

    def _block_for(self, message: str) -> str:
        thread_id = current_thread_id() or "default"
        key = (thread_id, hash(message), self._user_id)
        if key in self._cache:
            return self._cache[key]
        try:
            block = build_block(self._repo, self._user_id, message, self._config)
        except Exception as exc:
            middleware_logger.warning(f"Memory retrieval failed: {exc}")
            block = ""
        if len(self._cache) > 8:
            self._cache.clear()
        self._cache[key] = block
        return block

    def _refresh(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        message = _last_human_text(request.messages)
        block = self._block_for(message) if self._repo is not None else ""
        injected = block or "（本轮无相关记忆）"
        preferences = (
            build_preferences_block(self._repo, self._user_id)
            if self._repo is not None
            else ""
        )

        message_obj = request.system_message
        blocks = list(message_obj.content_blocks) if message_obj else []
        found_memory = False
        found_preferences = False
        for index, item in enumerate(blocks):
            if item.get("type") != "text":
                continue
            text = item.get("text", "")
            if PREFERENCES_SLOT in text:
                text = text.replace(PREFERENCES_SLOT, preferences or "（无）")
                blocks[index] = {**item, "text": text}
                found_preferences = True
            if MEMORY_SLOT in text:
                text = text.replace(MEMORY_SLOT, injected)
                blocks[index] = {**item, "text": text}
                found_memory = True

        if not found_preferences and preferences:
            blocks.append({"type": "text", "text": "\n" + preferences})
        if not found_memory:
            blocks.append(
                {"type": "text", "text": "\n跨会话记忆（参考，可能过时）：\n" + injected}
            )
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