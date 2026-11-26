"""Retrieval gate: decide whether this turn needs long-term memory at all.

The gate is one small-model call. It fails open: if the model is slow, broken
or returns prose, retrieval still happens (a stale memory beats a lost one).
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="memory-gate")

GATE_PROMPT = """\
你是采购助手的记忆检索门控。判断回答用户这条消息是否需要跨会话记忆。

需要检索：
- 提到“上次 / 之前 / 以前 / 那家 / 老供应商 / 之前那单 / 我说过 / 沿用 / 还是按…”
- 问题依赖用户画像、历史决策、历史报价、老供应商/老零件
- 需要把“华胜 / 上次那个零件”等指代替换成具体实体

不需要检索：
- 寒暄、通用知识、数学、与用户历史无关的独立请求
- 当前对话上下文已经足够
- 只是查实时 ERP 数据且不涉及历史（如“查一下订单 123 的状态”）

只输出 JSON，不要解释：
{{"retrieve": true/false, "query": "检索关键词，不需要时为空", "reason": "不超过 10 个字"}}
用户消息：{message}"""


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