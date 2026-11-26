"""Per-thread trace of what memory the current run injected.

Retrieval middleware writes it; the journal middleware reads it. Kept out of
AgentState because it is telemetry, not conversation state, and should not be
checkpointed.
"""
from __future__ import annotations

import threading

_TRACE: dict[str, dict] = {}
_LOCK = threading.Lock()


def record(thread_id: str, used_ids: list[str], recalled_text: str) -> None:
    if not thread_id:
        return
    with _LOCK:
        _TRACE[thread_id] = {
            "used_ids": list(used_ids),
            "recalled_text": recalled_text or "",
        }


def pop(thread_id: str) -> dict:
    if not thread_id:
        return {"used_ids": [], "recalled_text": ""}
    with _LOCK:
        return _TRACE.pop(thread_id, {"used_ids": [], "recalled_text": ""})


def clear() -> None:
    with _LOCK:
        _TRACE.clear()