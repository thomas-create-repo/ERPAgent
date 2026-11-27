"""记忆工具：让 Agent 能按需检索 COLD 层、并显式写入长期记忆。

COLD 层不进 system_prompt，靠这两个工具按需取用——这也是"按需检索"和
"全量注入"的分界线：系统提示词里只有 WARM 的少量高信号内容，历史细节
等真正被问到时再捞。
"""
from __future__ import annotations

from langchain_core.tools import tool

from ..memory.config import DEFAULT_MEMORY_CONFIG
from ..memory.keeper import MemoryKeeper
from ..memory.types import EPISODIC, PROCEDURAL, SEMANTIC
from ..runtime_context import (
    get_current_memory_store,
    get_current_store,
    get_current_user_id,
)


@tool
def read_memory(query: str, limit: int = 5) -> str:
    """检索与当前问题相关的历史记忆（跨会话）。

    当出现以下情况时先调用本工具，再回答：
    - 用户提到"上次""之前""之前那家供应商"等跨会话指代
    - 用户问起过去做过的分析、下过的订单、得出的结论
    - 需要沿用用户此前表达过的偏好或约定

    Args:
        query: 检索意图，用自然语言描述要找什么
        limit: 返回条数，默认 5

    Returns:
        命中的历史记忆列表（含类型、日期、相关度），没有命中会明确说明。
    """
    store = get_current_memory_store() or get_current_store()
    if store is None:
        return "当前没有可用的持久化 Store，无法检索历史记忆。"

    user_id = get_current_user_id()
    try:
        keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
        return keeper.search_text(query, k=max(1, min(int(limit or 5), 20)))
    except Exception as exc:
        return f"检索历史记忆失败: {exc}"


@tool
def remember(content: str, key: str = "", memory_type: str = "semantic") -> str:
    """把需要长期记住的信息写入记忆，后续会话会自动生效。

    当用户说"记住…""以后都…""默认…"时调用本工具，而不是只在当前回答里应付。

    Args:
        content: 要记住的内容，一句话说清楚
        key: 冲突键。同一 key 再次写入会替换旧值（旧值保留为历史），
             例如图表偏好用 preferred_chart_type；留空则按内容自动生成
        memory_type: semantic（事实/偏好，默认）或 procedural（做事的方法/经验）

    Returns:
        写入结果说明。
    """
    store = get_current_memory_store() or get_current_store()
    if store is None:
        return "当前没有可用的持久化 Store，无法写入记忆。"

    normalized = (memory_type or "semantic").strip().lower()
    if normalized not in (SEMANTIC, PROCEDURAL, EPISODIC):
        return f"不支持的记忆类型: {memory_type}（可选 semantic / procedural）"
    if normalized == EPISODIC:
        return "情节记忆由系统在会话结束时自动归档，不能手动写入；请改用 semantic 或 procedural。"

    user_id = get_current_user_id()
    content = (content or "").strip()
    if not content:
        return "记忆内容不能为空。"

    try:
        keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
        if normalized == PROCEDURAL:
            item = keeper.upsert_procedural(
                key=key or content[:40], content=content, confidence=0.9,
                pinned=True,
            )
        else:
            item = keeper.upsert_semantic(
                key=key or content[:40], content=content, confidence=0.9,
                evidence="用户显式要求记住",
                subject="用户", category="preference", pinned=True,
            )
        if item is None:
            return "记忆写入失败。"
        return f"已记住（{normalized}）：{content}"
    except Exception as exc:
        return f"写入记忆失败: {exc}"


@tool
def manage_memory(
    action: str,
    kind: str = "fact",
    memory_id: str = "",
    query: str = "",
    content: str = "",
    subject: str = "",
    category: str = "",
) -> str:
    """查看、纠错或删除用户的长期记忆。

    当用户说“记错了”“不是这样”“把这个忘掉”“我之前说过什么”时使用。
    修改/删除前**必须先 search 拿到 memory_id**，不要凭内容猜 id。

    Args:
        action: search / update / delete
        kind: fact（语义事实/偏好，默认）、rule（经验）或 episode（情节）
        memory_id: update / delete 时必填，来自 search 结果里的 id
        query: search 的关键词；留空则列出最近记忆
        content: update 时的新内容
        subject: update 时的新主体（可选）
        category: update 时的新分类（可选）

    Returns:
        搜索结果列表或操作结果。
    """
    store = get_current_memory_store() or get_current_store()
    if store is None:
        return "当前没有可用的持久化 Store，无法管理记忆。"

    action = (action or "").strip().lower()
    kind = (kind or "fact").strip().lower()
    type_map = {
        "fact": SEMANTIC,
        "semantic": SEMANTIC,
        "rule": PROCEDURAL,
        "procedural": PROCEDURAL,
        "episode": EPISODIC,
        "episodic": EPISODIC,
    }
    memory_type = type_map.get(kind)
    if memory_type is None:
        return f"不支持的 kind: {kind}（可选 fact / rule / episode）"

    user_id = get_current_user_id()
    keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)

    def line(item) -> str:
        body = (item.summary or item.content or "").strip().replace("\n", " ")
        if len(body) > 180:
            body = body[:179] + "…"
        stamp = (item.created_at or "")[:10]
        return (
            f"#{item.id} [{item.type}/{item.category or '-'}] "
            f"{item.subject or '-'}｜{stamp}｜{body}"
        )

    try:
        if action == "search":
            if query.strip():
                hits = keeper.search(
                    query, k=8, types=[memory_type], touch=False
                )
                items = [item for item, _ in hits]
            else:
                items = [
                    item for item in keeper.list_items(memory_type, limit=20)
                    if item.is_valid()
                ]
            if not items:
                return "没有找到匹配的记忆。"
            return "匹配的记忆：\n" + "\n".join(line(item) for item in items)

        if action == "update":
            if not memory_id:
                return "update 需要 memory_id，请先 search 拿到 id。"
            fields = {
                key: value for key, value in {
                    "content": content.strip() or None,
                    "subject": subject.strip() or None,
                    "category": category.strip() or None,
                }.items() if value is not None
            }
            if not fields:
                return "update 至少需要 content / subject / category 之一。"
            item = keeper.update_item(memory_id, **fields)
            return "已更新。" + ("\n" + line(item) if item else "")

        if action == "delete":
            if not memory_id:
                return "delete 需要 memory_id，请先 search 拿到 id。"
            ok = keeper.delete_item(memory_id)
            return "已删除该记忆。" if ok else f"没有找到 id 为 {memory_id} 的记忆。"

        return "action 必须是 search / update / delete。"
    except Exception as exc:
        return f"管理记忆失败: {exc}"
