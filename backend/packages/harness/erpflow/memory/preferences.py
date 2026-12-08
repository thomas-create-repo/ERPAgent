"""Scoped long-term preferences (policies), separate from facts.

A preference is not retrieved by similarity. It is applied when its scope
matches the current task, e.g. ``[report] output_format = html``.
"""
from __future__ import annotations

from .repository import MemoryRepository

PREFERENCES_SLOT = "<!-- LIVE_PREFERENCES -->"

HEADER = (
    "以下是用户明确设定的长期偏好，只在对应任务类型生效；"
    "与本轮无关的忽略；本轮明确要求优先于偏好。"
)

_SCOPE_LABELS = {
    "report": "报告",
    "chart": "图表",
    "quote": "报价",
    "general": "通用",
}


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def build_preferences_block(
    repo: MemoryRepository | None,
    user_id: str,
    *,
    scopes: tuple[str, ...] | list[str] | None = None,
    limit: int = 30,
    budget_chars: int = 900,
) -> str:
    if repo is None:
        return ""
    wanted = {s.strip().lower() for s in (scopes or []) if s and s.strip()}
    rows = repo.list_preferences(user_id, limit=limit)
    if wanted:
        rows = [row for row in rows if str(row.get("scope") or "").lower() in wanted]
    if not rows:
        return ""

    lines: list[str] = [HEADER]
    used = len(HEADER)
    for row in rows:
        scope = str(row.get("scope") or "general").lower()
        label = _SCOPE_LABELS.get(scope, scope)
        key = str(row.get("key") or "").strip()
        value = _clip(str(row.get("value") or ""), 200)
        if not key or not value:
            continue
        line = f"- [{label}] {key} = {value}"
        if used + len(line) > budget_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines) if len(lines) > 1 else ""


def resolve_preference(
    repo: MemoryRepository | None,
    user_id: str,
    scope: str,
    key: str,
    default: str = "",
) -> str:
    if repo is None:
        return default
    value = repo.get_preference(user_id, scope, key)
    return value if value else default