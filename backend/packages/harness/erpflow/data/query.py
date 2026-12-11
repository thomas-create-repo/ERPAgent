"""Query understanding for the data subagent.

The data subagent only receives a task description, not the main agent's
message history.  This module turns that description + a compact conversation
block into a :class:`DataQueryContext`:

- resolve anaphoric follow-ups into a standalone question
- normalize relative time ranges deterministically (no LLM date math)
- retrieve business glossary definitions
- build a canonical question for schema/rerank
- produce retrieval-only expanded questions

It intentionally does **not** call an LLM.  The SQL model can still reason over
the compact context block; a rewrite model can be added later without changing
the rest of the pipeline.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .semantic import SemanticCatalog

CONVERSATION_HEADER = "## 最近对话（系统自动附带）"
RESULT_HEADER = "## 已有查询结果（系统自动附带）"
QUERY_CONTEXT_HEADER = "## 查询理解（系统自动生成）"

_ANAPHORA_RE = re.compile(
    r"^(那|那么|这|这个|这些|它|他们|她们|继续|还有|另外|再看|再查|呢)|呢[？?]?$"
)
_TURN_RE = re.compile(r"^(用户|助手)[:：]\s*(.*)$")


@dataclass
class DataQueryContext:
    standalone_query: str
    canonical_query: str
    time_range: tuple[date, date] | None = None
    glossary: list[dict[str, Any]] = field(default_factory=list)
    expanded_queries: list[str] = field(default_factory=list)

    def notes(self) -> list[str]:
        lines = [f"- 独立问题: {self.standalone_query}"]
        if self.time_range:
            start, end = self.time_range
            lines.append(f"- 时间范围: {start.isoformat()} 至 {end.isoformat()}")
        if self.glossary:
            lines.append("- 业务术语:")
            lines.extend(f"  - {card.get('text', '')}" for card in self.glossary)
        hints = _query_hints(self.standalone_query)
        if hints:
            lines.append("- 查询提示:")
            lines.extend(f"  - {hint}" for hint in hints)
        return lines


def _query_hints(query: str) -> list[str]:
    """Deterministic hints for common ERP join/filter traps."""
    hints: list[str] = []
    if any(word in query for word in ("车型", "BOM", "bom", "零部件", "款")):
        hints.append(
            "车型名称可能含空格（如「骑士 150」）；用 "
            "replace(model_name, ' ', '') 匹配，或直接用 model_code。"
        )
        hints.append(
            "BOM 必须同时满足 effective_from <= current_date 且 "
            "(effective_to IS NULL OR effective_to >= current_date)。"
        )
    if "选装" not in query and any(
        word in query for word in ("BOM", "bom", "零部件")
    ):
        hints.append("选装件 is_optional=true 默认不计入，除非用户明确要求。")
    if any(word in query for word in ("预警", "安全库存", "低于库存")):
        hints.append(
            "库存预警使用 inventory.safety_stock（仓库级）。"
        )
        hints.append(
            "按零件跨仓汇总时：sum(inventory.on_hand) < sum(inventory.safety_stock)，"
            "先按 part_id 聚合再比较。"
        )
    return hints


def parse_recent_turns(task_text: str) -> list[tuple[str, str]]:
    """Extract ``(role, text)`` from the conversation block injected by the main agent."""
    if CONVERSATION_HEADER not in task_text:
        return []
    section = task_text.split(CONVERSATION_HEADER, 1)[1]
    section = section.split("\n## ", 1)[0]
    turns: list[tuple[str, str]] = []
    for line in section.splitlines():
        match = _TURN_RE.match(line.strip())
        if match:
            turns.append((match.group(1), match.group(2).strip()))
    return turns


def strip_context_blocks(task_text: str) -> str:
    """Remove system-added conversation/result blocks from a task description."""
    text = task_text
    for header in (CONVERSATION_HEADER, RESULT_HEADER, QUERY_CONTEXT_HEADER):
        if header in text:
            text = text.split(header, 1)[0]
    return " ".join(text.split()).strip()


def resolve_time_range(text: str, today: date | None = None) -> tuple[date, date] | None:
    """Resolve common Chinese relative/absolute date expressions.

    The returned range is inclusive.  This is deliberately deterministic: the
    SQL model should receive explicit dates instead of guessing ``current_date``.
    """
    today = today or date.today()
    query = text or ""

    if "今天" in query or "今日" in query:
        return today, today
    if "昨天" in query or "昨日" in query:
        day = today - timedelta(days=1)
        return day, day
    if "前天" in query:
        day = today - timedelta(days=2)
        return day, day

    if "上周" in query:
        this_monday = today - timedelta(days=today.weekday())
        start = this_monday - timedelta(days=7)
        return start, start + timedelta(days=6)
    if "本周" in query or "这周" in query:
        start = today - timedelta(days=today.weekday())
        return start, today

    if "上月" in query or "上个月" in query:
        first = today.replace(day=1)
        last_month_end = first - timedelta(days=1)
        start = last_month_end.replace(day=1)
        return start, last_month_end
    if "本月" in query or "这个月" in query:
        return today.replace(day=1), today

    if "上季度" in query:
        quarter = (today.month - 1) // 3
        if quarter == 0:
            year, start_month = today.year - 1, 10
        else:
            year, start_month = today.year, (quarter - 1) * 3 + 1
        end_month = start_month + 2
        return date(year, start_month, 1), date(
            year, end_month, calendar.monthrange(year, end_month)[1]
        )
    if "本季度" in query or "这季度" in query:
        start_month = ((today.month - 1) // 3) * 3 + 1
        return date(today.year, start_month, 1), today

    if "去年" in query:
        year = today.year - 1
        return date(year, 1, 1), date(year, 12, 31)
    if "今年" in query:
        return date(today.year, 1, 1), today

    match = re.search(r"近\s*(\d+)\s*天", query)
    if match:
        days = max(1, int(match.group(1)))
        return today - timedelta(days=days - 1), today
    match = re.search(r"近\s*(\d+)\s*个?月", query)
    if match:
        months = max(1, int(match.group(1)))
        start = _months_before(today, months)
        return start, today

    match = re.search(r"(20\d{2})\s*[年\-/]\s*(\d{1,2})\s*月?", query)
    if match:
        year, month = int(match.group(1)), int(match.group(2))
        if 1 <= month <= 12:
            return date(year, month, 1), date(
                year, month, calendar.monthrange(year, month)[1]
            )

    match = re.search(r"(20\d{2})\s*年?\s*[Qq]\s*([1-4])", query)
    if match:
        year, quarter = int(match.group(1)), int(match.group(2))
        start_month = (quarter - 1) * 3 + 1
        end_month = start_month + 2
        return date(year, start_month, 1), date(
            year, end_month, calendar.monthrange(year, end_month)[1]
        )

    match = re.search(r"(20\d{2})\s*年", query)
    if match:
        year = int(match.group(1))
        return date(year, 1, 1), date(year, 12, 31)

    return None


def _months_before(day: date, months: int) -> date:
    month_index = day.year * 12 + (day.month - 1) - months
    year, month = divmod(month_index, 12)
    month += 1
    day = min(day.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _standalone_query(current: str, turns: list[tuple[str, str]]) -> str:
    users = [text for role, text in turns if role == "用户" and text]
    # The injected block can already contain the current user message; skip it
    # and use the previous distinct question as the follow-up antecedent.
    previous = ""
    for text in reversed(users):
        if text.strip() != current.strip():
            previous = text
            break
    if not previous:
        return current
    if previous in current:
        return current
    if _ANAPHORA_RE.search(current) or len(current) <= 10:
        return f"{previous}；追问：{current}"
    return current


def _glossary_cards(
    query: str,
    catalog: SemanticCatalog,
    retriever: Any = None,
    *,
    top_k: int = 4,
) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    if retriever is not None:
        try:
            cards = retriever.search_cards(
                query, kinds=("glossary",), top_k=top_k
            )
        except Exception:
            cards = []
    if not cards:
        search_kind = getattr(catalog, "search_kind", None)
        if callable(search_kind):
            cards = search_kind(query, "glossary", top_k=top_k * 2)
        else:
            cards = [
                card for card in catalog.search(query, top_k=top_k * 4)
                if card.get("kind") == "glossary"
            ]
    # If the user wrote an exact term/synonym, don't mix in other glossary
    # entries that only share a common prefix (e.g. 骑士150 vs 骑士125).
    normalized_query = re.sub(r"\s+", "", query.lower())
    exact = []
    for card in cards:
        aliases = [card.get("term"), *(card.get("synonyms") or [])]
        if any(
            alias and re.sub(r"\s+", "", str(alias).lower()) in normalized_query
            for alias in aliases
        ):
            exact.append(card)
    # Precision first: without an exact term/synonym match, glossary cards are
    # often just keyword noise (e.g. "零件" matching an unrelated term).
    cards = exact
    return cards[:top_k]


def _expanded_queries(
    standalone: str,
    glossary: list[dict[str, Any]],
    catalog: SemanticCatalog,
    *,
    limit: int = 3,
) -> list[str]:
    expanded: list[str] = []
    for card in glossary:
        term = str(card.get("term") or "")
        if not term or term not in standalone:
            continue
        item = catalog.glossary.get(str(card.get("name") or "")) or {}
        for synonym in item.get("synonyms") or []:
            candidate = standalone.replace(term, str(synonym))
            if candidate and candidate not in expanded and candidate != standalone:
                expanded.append(candidate)
            if len(expanded) >= limit:
                return expanded
    return expanded


def build_query_context(
    task_text: str,
    catalog: SemanticCatalog,
    retriever: Any = None,
    *,
    today: date | None = None,
) -> DataQueryContext:
    """Build the data-agent query context from a task description + conversation block."""
    turns = parse_recent_turns(task_text)
    current = strip_context_blocks(task_text) or task_text
    standalone = _standalone_query(current, turns)
    time_range = resolve_time_range(standalone, today=today)
    glossary = _glossary_cards(standalone, catalog, retriever)
    expanded = _expanded_queries(standalone, glossary, catalog)
    return DataQueryContext(
        standalone_query=standalone,
        canonical_query=standalone,
        time_range=time_range,
        glossary=glossary,
        expanded_queries=expanded,
    )


__all__ = [
    "CONVERSATION_HEADER",
    "RESULT_HEADER",
    "QUERY_CONTEXT_HEADER",
    "DataQueryContext",
    "build_query_context",
    "parse_recent_turns",
    "resolve_time_range",
    "strip_context_blocks",
]
