"""用户偏好相关工具（只给主 Agent）。"""
from __future__ import annotations

from langchain_core.tools import tool

from ..runtime_context import get_current_user_id
from .config import DEFAULT_MEMORY_CONFIG
from .repository import get_memory_repository

SCOPES = ("report", "chart", "quote", "general")


def _repo():
    return get_memory_repository(DEFAULT_MEMORY_CONFIG)


def _line_preference(row: dict) -> str:
    return (
        f"#{row.get('id')} [{row.get('scope') or 'general'}] "
        f"{row.get('key')} = {row.get('value')}"
    )


@tool
def set_preference(scope: str, key: str, value: str) -> str:
    """写入一条有作用域的长期偏好（配置）。

    只在用户明确表达长期规则时调用，例如“以后报告都用 HTML”“报价默认含税”。
    一次性的“这次用 HTML”不要调用。

    Args:
        scope: 作用域：report（报告/文档）、chart（图表）、quote（报价/币种）、general（通用）
        key: 偏好名，例如 output_format、data_labels、currency
        value: 偏好值，例如 html、inline、CNY

    Returns:
        写入结果。
    """
    repo = _repo()
    if repo is None:
        return "当前没有可用的偏好存储。"
    scope = (scope or "general").strip().lower()
    key = (key or "").strip().lower()
    value = " ".join((value or "").split())
    if scope not in SCOPES:
        return "scope 只支持 report / chart / quote / general。"
    if not key or not value:
        return "偏好需要 key 和 value。"
    preference_id = repo.set_preference(get_current_user_id(), scope, key, value, source="user")
    if preference_id is None:
        return "偏好写入失败。"
    return f"已记住偏好：[{scope}] {key} = {value}"


@tool
def manage_preference(
    action: str,
    preference_id: int = 0,
    query: str = "",
    scope: str = "",
    key: str = "",
    value: str = "",
) -> str:
    """查看、修改或删除长期偏好。

    用户说“我的偏好是什么”“改掉报告格式偏好”“忘掉这条偏好”时使用。
    修改/删除前必须先 search 拿到 id。

    Args:
        action: search / update / delete
        preference_id: update / delete 时必填，来自 search 结果里的 #
        query: search 时按 scope/key/value 过滤，可留空
        scope: update 时的新作用域（可选）
        key: update 时的新 key（可选）
        value: update 时的新值（可选）

    Returns:
        搜索结果或操作结果。
    """
    repo = _repo()
    if repo is None:
        return "当前没有可用的偏好存储。"
    user_id = get_current_user_id()
    action = (action or "").strip().lower()

    if action == "search":
        rows = repo.list_preferences(user_id, limit=50)
        needle = (query or "").strip().lower()
        if needle:
            rows = [
                row for row in rows
                if needle in str(row.get("scope", "")).lower()
                or needle in str(row.get("key", "")).lower()
                or needle in str(row.get("value", "")).lower()
            ]
        return "\n".join(_line_preference(row) for row in rows) or "还没有偏好。"

    if action == "update":
        if not preference_id:
            return "update 需要 preference_id，请先 search 拿到 id。"
        if not any([scope.strip(), key.strip(), value.strip()]):
            return "update 至少需要 scope / key / value 之一。"
        if scope.strip() and scope.strip().lower() not in SCOPES:
            return "scope 只支持 report / chart / quote / general。"
        ok = repo.update_preference(
            user_id,
            int(preference_id),
            scope=scope if scope.strip() else None,
            key=key if key.strip() else None,
            value=value if value.strip() else None,
        )
        return "已更新。" if ok else f"没有找到 id 为 {preference_id} 的偏好。"

    if action == "delete":
        if not preference_id:
            return "delete 需要 preference_id，请先 search 拿到 id。"
        ok = repo.delete_preference(user_id, int(preference_id))
        return "已删除该偏好。" if ok else f"没有找到 id 为 {preference_id} 的偏好。"

    return "action 只支持 search / update / delete。"