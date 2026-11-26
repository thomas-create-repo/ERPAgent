"""Turn-end journal middleware (V2 write path).

What happens here is deliberately cheap:
1. keep only the user's message and the final assistant answer;
2. compact tool activity into a short note;
3. append one durable ``memory_journal`` row;
4. apply deterministic preferences immediately (so core prefs work even before
   the batch consolidation runs);
5. wake the consolidation worker.

No LLM call in the response path.
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState, Runtime

from ..log_utils import middleware_logger
from ..memory.config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from ..memory.extractor import extract_preferences
from ..memory.keeper import MemoryKeeper
from ..memory.run_config import current_thread_id
from ..memory.runtime_trace import pop as pop_trace
from ..memory.worker import MemoryWorker

_UPLOAD_RE = re.compile(
    r"<uploaded_files>[\s\S]*?</uploaded_files>\n*", re.IGNORECASE
)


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
    return str(content)


def _role(message) -> str:
    return str(getattr(message, "type", "") or "")


def _filter_messages(messages: list) -> list:
    """Keep human messages (uploads stripped) and final AI answers."""
    filtered = []
    for message in messages:
        role = _role(message)
        if role == "human":
            text = _UPLOAD_RE.sub("", _content(message)).strip()
            if text:
                filtered.append(("human", text))
        elif role == "ai":
            if getattr(message, "tool_calls", None):
                continue
            text = _content(message).strip()
            if text:
                filtered.append(("ai", text))
    return filtered


def _tool_notes(messages: list) -> str:
    outputs: dict[str, str] = {}
    for message in messages:
        if _role(message) == "tool":
            call_id = str(getattr(message, "tool_call_id", "") or "")
            outputs[call_id] = _content(message)[:300]

    notes: list[str] = []
    for message in messages:
        for call in getattr(message, "tool_calls", None) or []:
            if not isinstance(call, dict):
                continue
            name = str(call.get("name") or "")
            args = json.dumps(
                call.get("args") or {}, ensure_ascii=False, default=str
            )[:120]
            output = outputs.get(str(call.get("id") or ""), "")
            notes.append(f"{name}({args}) -> {output[:300]}")
    if not notes:
        return ""
    return "[tools used: " + "; ".join(notes) + "]"


class MemoryJournalMiddleware(AgentMiddleware[AgentState[Any], None, Any]):
    def __init__(
        self,
        store=None,
        user_id: str = "default_user",
        config: MemoryConfig | None = None,
    ) -> None:
        self._store = store
        self._user_id = user_id or "default_user"
        self._config = config or DEFAULT_MEMORY_CONFIG
        self.tools = []

    @property
    def name(self) -> str:
        return "MemoryJournalMiddleware"

    def after_agent(
        self, state: AgentState[Any], runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        if self._store is None or not getattr(self._store, "supports_journal", False):
            return None

        try:
            messages = state.get("messages", []) if isinstance(state, dict) else []
            if not messages:
                return None

            thread_id = current_thread_id(runtime)
            if not thread_id:
                return None

            # Current run = the last user message onwards.
            start = next(
                (i for i in range(len(messages) - 1, -1, -1)
                 if _role(messages[i]) == "human"),
                None,
            )
            if start is None:
                return None
            turn = messages[start:]
            filtered = _filter_messages(turn)
            user_text = next((t for r, t in filtered if r == "human"), "")
            assistant_text = next(
                (t for r, t in reversed(filtered) if r == "ai"), ""
            )
            if not user_text and not assistant_text:
                return None

            turn_index = sum(1 for m in messages if _role(m) == "human")
            trace = pop_trace(thread_id)
            self._store.append_journal(
                user_id=self._user_id,
                thread_id=thread_id,
                turn_index=turn_index,
                user_text=user_text,
                assistant_text=assistant_text,
                tool_notes=_tool_notes(turn),
                used_ids=trace.get("used_ids") or [],
                recalled_text=trace.get("recalled_text") or "",
            )

            # Cheap, deterministic preferences are effective immediately.
            updates = extract_preferences(turn, self._config)
            if updates:
                keeper = MemoryKeeper(self._store, self._user_id, self._config)
                keeper.merge_preferences(
                    updates, source={"thread_id": thread_id}
                )

            MemoryWorker.ensure_started(self._store, self._config)
            middleware_logger.debug(
                "Memory journal appended: thread=%s turn=%s",
                thread_id, turn_index,
            )
        except Exception as exc:  # memory must never break the turn
            middleware_logger.warning(f"Memory journal failed: {exc}")
        return None