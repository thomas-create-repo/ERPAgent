"""从对话里抽取记忆。

默认走**确定性规则**（零 LLM 调用、零额外延迟），覆盖 UserPreferences 里
声明的全部维度——包括之前 README 写了但代码里没实现的 ``recent_suppliers``
和 ``recent_queries``。

可选的 LLM 抽取（``MEMORY_LLM_EXTRACTION=1``）作为增强，失败时自动回退到规则。
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from ..prompts import get_patterns, get_prompt, load_config
from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import BaseMessage

# ---------------------------------------------------------------- 关键词表
# All keyword tables and extraction patterns live in prompts/memory/extractor.toml.

_EXTRACTOR_CONFIG = load_config("memory/extractor")
_EXTRACTOR_RULES = _EXTRACTOR_CONFIG["extractor"]
_EXTRACTOR_PATTERNS = get_patterns("memory/extractor")

CHART_KEYWORDS = dict(_EXTRACTOR_RULES["keywords"]["chart"])
OUTPUT_KEYWORDS = dict(_EXTRACTOR_RULES["keywords"]["output"])
CURRENCY_KEYWORDS = dict(_EXTRACTOR_RULES["keywords"]["currency"])
LANGUAGE_KEYWORDS = dict(_EXTRACTOR_RULES["keywords"]["language"])
PREFERENCE_TRIGGERS = tuple(_EXTRACTOR_RULES["preference_triggers"])
IMPERATIVE_HINTS = tuple(_EXTRACTOR_RULES["imperative_hints"])

_SUPPLIER_SPLIT_RE = re.compile(_EXTRACTOR_PATTERNS["supplier_split"])
_SUPPLIER_NAME_RE = re.compile(_EXTRACTOR_PATTERNS["supplier_name"])
_SUPPLIER_TRAILING_NOISE = str(_EXTRACTOR_RULES["supplier_trailing_noise"])
_SUPPLIER_TOOLS = ("supplier_query", "supplier_get", "supplier_page")
TASK_TYPE_KEYWORDS = {
    name: tuple(values)
    for name, values in _EXTRACTOR_RULES["keywords"]["task_type"].items()
}


# ---------------------------------------------------------------- 消息工具

def _role_of(message: BaseMessage) -> str:
    role = getattr(message, "type", None)
    if isinstance(role, str) and role:
        return role
    role = getattr(message, "role", None)
    if isinstance(role, str) and role:
        return role
    return message.__class__.__name__.lower()


def _content_of(message: BaseMessage) -> str:
    content = getattr(message, "content", None)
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


def _tool_calls_of(message: BaseMessage) -> list[dict[str, Any]]:
    calls = getattr(message, "tool_calls", None)
    if isinstance(calls, list):
        return [c for c in calls if isinstance(c, dict)]
    return []


def _tool_name_of(message: BaseMessage) -> str:
    name = getattr(message, "name", None)
    return str(name) if isinstance(name, str) else ""


# ---------------------------------------------------------------- 偏好抽取

def _has_trigger(text: str) -> bool:
    return any(t in text for t in PREFERENCE_TRIGGERS)


def _has_imperative(text: str) -> bool:
    return any(h in text for h in IMPERATIVE_HINTS)


def _pick(text: str, table: dict[str, str], *, require_trigger: bool) -> str | None:
    """在一段文本里按关键词表取值。

    长键优先匹配（"饼状图" 要先于 "饼图"），避免子串误命中。
    """
    explicit = _has_trigger(text)
    if require_trigger and not explicit:
        return None
    if not explicit and not _has_imperative(text):
        return None
    selected = None
    # Prefer the last affirmative clause; do not turn a rejection into a
    # positive preference. Ambiguous / temporary instructions are not stored.
    for clause in re.split(r"[，。；！？,;!?]|改成|改为|换成", text):
        if re.search(r"不要|别用|不用|不想|不喜欢|不再|不能|无需|这次|本次|临时|仅此|don't|do not", clause):
            continue
        for keyword in sorted(table, key=len, reverse=True):
            if keyword in clause:
                selected = table[keyword]
                break
    return selected


def _extract_supplier_names(text: str) -> list[str]:
    """从用户原话里回退式抽取供应商名。

    优先使用工具调用参数（见 ``_collect_tool_entities``），这里只在拿不到
    参数时兜底：先按分隔符切成片段，再匹配"X + 供应商/公司/厂家/集团"，
    最后剥掉"这两家"这类指示词。宁可少抽，也不抽出一长串废话。
    """
    names: list[str] = []
    for chunk in _SUPPLIER_SPLIT_RE.split(text or ""):
        if not chunk:
            continue
        for match in _SUPPLIER_NAME_RE.finditer(chunk):
            name = match.group(1).strip(_SUPPLIER_TRAILING_NOISE)
            if len(name) >= 2 and name not in names:
                names.append(name)
    return names


def _collect_tool_entities(messages: Sequence[BaseMessage]) -> dict[str, list[str]]:
    """从工具调用参数里收集实体（供应商、零部件）。

    判定规则（按优先级）：
    1. 工具名含 supplier / 参数名含 supplier → 供应商
    2. 工具名含 part / 参数名含 part → 零部件
    两者都命不上时忽略（比如 order_page 的 status 参数不是实体名）。
    """
    suppliers: list[str] = []
    parts: list[str] = []
    for message in messages:
        for call in _tool_calls_of(message):
            name = str(call.get("name") or "").lower()
            args = call.get("args")
            if not isinstance(args, dict):
                continue
            for arg_key, value in args.items():
                if not isinstance(value, str) or not value.strip():
                    continue
                low = arg_key.lower()
                text = value.strip()
                if "supplier" in name or "supplier" in low:
                    if text not in suppliers:
                        suppliers.append(text)
                elif "part" in name or "part" in low:
                    if text not in parts:
                        parts.append(text)
    return {"suppliers": suppliers, "parts": parts}


def extract_preferences(
    messages: Sequence[BaseMessage],
    config: MemoryConfig | None = None,
    max_messages: int = 30,
) -> dict[str, Any]:
    """从最近的消息里抽取偏好增量，只返回**确实抽到**的字段。"""
    cfg = config or DEFAULT_MEMORY_CONFIG
    window = list(messages or [])[-max_messages:] if messages else []
    if not window:
        return {}

    updates: dict[str, Any] = {}

    for message in window:
        role = _role_of(message)
        if role not in ("human", "user"):
            continue
        text = _content_of(message).strip()
        if not text:
            continue
        lowered = text.lower()

        chart = _pick(lowered, CHART_KEYWORDS, require_trigger=False)
        if chart:
            updates["preferred_chart_type"] = chart

        output = _pick(lowered, OUTPUT_KEYWORDS, require_trigger=False)
        if output:
            updates["preferred_output"] = output

        currency = _pick(lowered, CURRENCY_KEYWORDS, require_trigger=False)
        if currency:
            updates["preferred_currency"] = currency

        language = _pick(lowered, LANGUAGE_KEYWORDS, require_trigger=False)
        if language:
            updates["preferred_language"] = language

    # 最近查询：用户原话（去重、截断）
    recent_queries: list[str] = []
    for message in reversed(window):
        if _role_of(message) not in ("human", "user"):
            continue
        text = _content_of(message).strip().replace("\n", " ")
        if not text or text in recent_queries:
            continue
        recent_queries.append(text[:60])
        if len(recent_queries) >= cfg.max_recent_queries:
            break
    if recent_queries:
        updates["recent_queries"] = recent_queries

    # 最近供应商：优先取工具调用参数，其次回落到正则
    entities = _collect_tool_entities(window)
    suppliers: list[str] = []
    for name in entities.get("suppliers", []):
        if name not in suppliers:
            suppliers.append(name)
    if not suppliers:
        for message in window:
            if _role_of(message) not in ("human", "user"):
                continue
            for name in _extract_supplier_names(_content_of(message)):
                if name not in suppliers:
                    suppliers.append(name)
    if suppliers:
        updates["recent_suppliers"] = suppliers[: cfg.max_recent_suppliers]

    return updates


# ---------------------------------------------------------------- 情节摘要

def _classify(text: str) -> str:
    for task_type, keywords in TASK_TYPE_KEYWORDS.items():
        if any(k in text for k in keywords):
            return task_type
    return "general"


def summarize_episode(
    messages: Sequence[BaseMessage],
    config: MemoryConfig | None = None,
    thread_id: str = "",
) -> dict[str, Any]:
    """把一轮会话压成一条情节记忆。"""
    cfg = config or DEFAULT_MEMORY_CONFIG
    window = list(messages or [])
    if not window:
        return {}

    goal = ""
    for message in window:
        if _role_of(message) in ("human", "user"):
            goal = _content_of(message).strip().replace("\n", " ")
            break

    outcome = ""
    for message in reversed(window):
        if _role_of(message) in ("ai", "assistant"):
            text = _content_of(message).strip().replace("\n", " ")
            if text:
                outcome = text
                break

    tools: list[str] = []
    for message in window:
        for call in _tool_calls_of(message):
            name = str(call.get("name") or "")
            if name and name not in tools:
                tools.append(name)
        standalone = _tool_name_of(message)
        if standalone and _role_of(message) == "tool" and standalone not in tools:
            tools.append(standalone)

    limit = max(80, cfg.episode_summary_chars)
    summary_parts = []
    if goal:
        summary_parts.append(f"目标：{goal[:120]}")
    if outcome:
        summary_parts.append(f"结论：{outcome[:limit]}")
    summary = " ｜ ".join(summary_parts) or "（无有效内容）"

    task_type = _classify(f"{goal} {outcome}")
    tags = [task_type]
    if tools:
        tags.append("tools")

    return {
        "goal": goal[:200],
        "summary": summary,
        "task_type": task_type,
        "tags": tags,
        "tools": tools[:20],
        "turns": sum(1 for m in window if _role_of(m) in ("human", "user")),
        "thread_id": thread_id,
    }


# ---------------------------------------------------------------- LLM 抽取（可选）

_LLM_EXTRACT_PROMPT = get_prompt("memory/llm_extract")


def llm_extract_preferences(
    messages: Sequence[BaseMessage],
    llm: BaseChatModel | None,
    max_messages: int = 20,
) -> dict[str, Any]:
    """可选的 LLM 抽取；返回空 dict 表示失败，调用方回退到规则抽取。"""
    import json

    if llm is None:
        return {}
    window = list(messages or [])[-max_messages:]
    if not window:
        return {}
    transcript = []
    for message in window:
        role = _role_of(message)
        text = _content_of(message).strip()
        if role in ("human", "user", "ai", "assistant") and text:
            transcript.append(f"{role}: {text[:300]}")
    if not transcript:
        return {}

    try:
        response = llm.invoke(_LLM_EXTRACT_PROMPT.format(conversation="\n".join(transcript)))
        raw = getattr(response, "content", response)
        if not isinstance(raw, str):
            return {}
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            return {}
        data = json.loads(raw[start:end + 1])
        if not isinstance(data, dict):
            return {}
        allowed = {
            "preferred_chart_type", "preferred_output",
            "preferred_currency", "preferred_language", "recent_suppliers",
        }
        return {k: v for k, v in data.items() if k in allowed and v}
    except Exception:
        return {}
