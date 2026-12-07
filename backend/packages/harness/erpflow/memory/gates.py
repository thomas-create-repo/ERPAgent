"""Retrieval gate: decide whether this turn needs long-term memory at all.

三种模式（``MEMORY_RETRIEVAL_GATE``）:

- ``on``   每次都问一次小模型（旧行为）。
- ``auto`` 先用确定性规则：强回忆线索直接检索、明显的独立操作请求直接跳过；
           只有规则判不出来时才问小模型。**默认**。
- ``off``  从不检索（仍会注入 pinned 画像/偏好）。

无论哪种模式，pinned 画像/偏好都由 ``build_bundle`` 无条件注入，不经过本门控，
所以 auto/off 丢的只是“相关事实/情节/经验”，不是用户画像。
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from ..prompts import get_prompt

_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="memory-gate")

GATE_PROMPT = get_prompt("memory/gate")

# 强回忆线索：命中就必须检索，且不需要再问模型。
_RECALL_CUE = re.compile(
    r"上次|上回|上次那|之前|以前|那家|那单|那个零件|老供应商|老零件|"
    r"我说过|我说的是|还记得|记得我|沿用|还是按|照旧|老样子|"
    r"过去|历史|往期|上个月|上个季度|去年|前年"
)

# 明显的独立操作请求：与用户历史无关，可安全跳过检索。
_STANDALONE = re.compile(
    r"^(?:请|帮我|麻烦)?\s*(?:查询|查一下|查下|看看|列出|统计|汇总|计算|生成|"
    r"创建|新建|修改|删除|导出|画)"
)

# 指向“我/我的”上下文的说法：可能依赖用户画像或历史，不要规则跳过。
_PERSONAL = re.compile(r"我的|我们|咱们|咱|我这边|我司|本人|我这")

# 超过这个长度就交给模型判，避免规则误杀长上下文消息。
_RULE_MAX_CHARS = 140

# 寒暄 / 通用知识：不需要记忆。
_SMALLTALK = re.compile(
    r"^(?:hi|hello|你好|您好|嗨|在吗|谢谢|多谢|好的|ok|收到)\W*$", re.IGNORECASE
)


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


def rule_decision(message: str) -> tuple[bool | None, str]:
    """确定性预判：返回 (决定, 理由)；``None`` 表示需要模型兜底。"""
    text = (message or "").strip()
    if not text:
        return False, "empty message"
    if _SMALLTALK.match(text):
        return False, "smalltalk"
    if _RECALL_CUE.search(text):
        return True, "recall cue"
    if len(text) <= _RULE_MAX_CHARS and not _PERSONAL.search(text):
        # 短、无回忆线索、无“我的/我们”上下文：旧记忆几乎不会改变答案。
        # 注意 pinned 画像/偏好不受本门控影响，仍会注入。
        reason = "standalone request" if _STANDALONE.match(text) else "self-contained question"
        return False, reason
    return None, "ambiguous"


def _ask_model(message: str, llm, timeout: float) -> tuple[bool, str, str]:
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


def should_retrieve(
    message: str,
    *,
    llm=None,
    timeout: float = 1.5,
    mode: str = "auto",
) -> tuple[bool, str, str]:
    """Return (retrieve?, query, reason). Never raises."""
    message = (message or "").strip()
    if not message:
        return False, "", "empty message"

    normalized = (mode or "auto").strip().lower()
    if normalized == "off":
        return False, "", "gate disabled"

    if normalized != "on":
        decision, reason = rule_decision(message)
        if decision is not None:
            # 保留 query=原消息 的旧契约（只在 retrieve=True 时被消费）
            return decision, message, reason

    return _ask_model(message, llm, timeout)


def should_retrieve_with_config(message: str, config, **kwargs) -> tuple[bool, str, str]:
    """按 ``MemoryConfig.retrieval_gate`` 取值，避免调用方到处传 mode。"""
    return should_retrieve(
        message, mode=getattr(config, "retrieval_gate", "auto"), **kwargs
    )
