"""Write one compact turn to the memory journal after the agent finishes."""
from __future__ import annotations

import json
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState, Runtime

from ..log_utils import middleware_logger
from ..memory.config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from ..memory.repository import MemoryRepository
from ..memory.worker import MemoryWorker
from ..run_config import current_thread_id

_TOOL_OUTPUT_CHARS = 200


def _role(message) -> str:
    return str(getattr(message, "type", "") or "")


def _content(message) -> str:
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


def _short(value: Any, limit: int) -> str:
    if isinstance(value, (dict, list)):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            value = str(value)
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def _tool_notes(messages) -> str:
    parts: list[str] = []
    for message in messages or []:
        for call in getattr(message, "tool_calls", None) or []:
            if not isinstance(call, dict):
                continue
            name = str(call.get("name") or "")
            args = _short(call.get("args"), 120)
            parts.append(f"{name}({args})")
        if _role(message) == "tool":
            name = str(getattr(message, "name", "") or "tool")
            parts.append(f"{name} -> {_short(_content(message), _TOOL_OUTPUT_CHARS)}")
    return "[tools used: " + "; ".join(parts[-10:]) + "]" if parts else ""


class MemoryJournalMiddleware(AgentMiddleware[AgentState[Any], None, Any]):
    def __init__(
        self,
        repo: MemoryRepository | None,
        user_id: str = "default_user",
        config: MemoryConfig | None = None,
    ) -> None:
        self._repo = repo
        self._user_id = user_id or "default_user"
        self._config = config or DEFAULT_MEMORY_CONFIG
        self.tools = []

    @property
    def name(self) -> str:
        return "MemoryJournalMiddleware"

    def after_agent(
        self, state: AgentState[Any], runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        # 默认不写 turn：只有开启自动整合时才需要原始对话日志。
        if self._repo is None or not self._config.auto_consolidate:
            return None
        try:
            messages = state.get("messages", []) if isinstance(state, dict) else []
            if not messages:
                return None
            thread_id = current_thread_id(runtime)
            if not thread_id:
                return None

            start = next(
                (i for i in range(len(messages) - 1, -1, -1) if _role(messages[i]) == "human"),
                None,
            )
            if start is None:
                return None
            turn = messages[start:]
            user_text = _content(messages[start]).strip()
            assistant_text = ""
            for message in reversed(turn):
                if _role(message) not in ("ai", "assistant"):
                    continue
                if getattr(message, "tool_calls", None):
                    continue
                text = _content(message).strip()
                if text:
                    assistant_text = text
                    break
            if not user_text and not assistant_text:
                return None

            turn_index = sum(1 for message in messages if _role(message) == "human")
            self._repo.append_turn(
                self._user_id,
                thread_id,
                turn_index,
                user_text,
                assistant_text,
                _tool_notes(turn),
            )
            MemoryWorker.ensure_started(self._repo, self._config)
        except Exception as exc:
            middleware_logger.warning(f"Memory journal failed: {exc}")
        return None