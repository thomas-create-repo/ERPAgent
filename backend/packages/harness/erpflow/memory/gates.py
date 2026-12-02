"""Retrieval gate: decide whether this turn needs long-term memory at all.

The gate is one small-model call. It fails open: if the model is slow, broken
or returns prose, retrieval still happens (a stale memory beats a lost one).
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from ..prompts import get_prompt

_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="memory-gate")

GATE_PROMPT = get_prompt("memory/gate")



def _content(response) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    return str(content)


def should_retrieve(
    message: str,
    *,
    llm=None,
    timeout: float = 1.5,
) -> tuple[bool, str, str]:
    """Return (retrieve?, query, reason). Never raises."""
    message = (message or "").strip()
    if not message:
        return False, "", "empty message"

    try:
        from ..config import get_llm

        model = llm or get_llm(thinking=False)
    except Exception as exc:
        return True, message, f"gate unavailable ({type(exc).__name__})"

    def _call():
        return model.invoke(GATE_PROMPT.format(message=message[:2000]))

    try:
        response = _EXECUTOR.submit(_call).result(timeout=timeout)
    except FutureTimeout:
        return True, message, "gate timeout — failing open"
    except Exception as exc:
        return True, message, f"gate failing open ({type(exc).__name__})"

    text = _content(response)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return True, message, "gate returned no JSON — failing open"
    try:
        decision = json.loads(text[start:end + 1])
    except (TypeError, ValueError):
        return True, message, "gate JSON invalid — failing open"

    retrieve = bool(decision.get("retrieve"))
    query = str(decision.get("query") or "").strip() or message
    reason = str(decision.get("reason") or "")
    return retrieve, query, reason