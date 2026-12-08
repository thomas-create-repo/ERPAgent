"""Agent tools for the minimal cross-session memory."""
from __future__ import annotations

from langchain_core.tools import tool

from ..runtime_context import get_current_user_id
from .config import DEFAULT_MEMORY_CONFIG
from .repository import get_memory_repository


def _repo():
    return get_memory_repository(DEFAULT_MEMORY_CONFIG)


def _line_fact(row: dict) -> str:
    subject = str(row.get("subject") or "").strip()
    content = str(row.get("content") or "").strip()
    stamp = str(row.get("created_at") or "")[:10]
    head = f"#{row.get('id')} [{subject}]" if subject else f"#{row.get('id')}"
    return f"{head} {content}" + (f"（{stamp}）" if stamp else "")


def _line_episode(row: dict) -> str:
    day = str(row.get("happened_at") or "")[:10]
    return f"#{row.get('id')} ({day}) {row.get('summary')}"


@tool
def read_memory(query: str, limit: int = 5) -> str:
    """检索跨会话记忆（事实和近期经历）。

    当用户提到“上次 / 之前 / 之前那家供应商 / 还记得”等内容，或需要确认
    过去会话里的结论时，先调用本工具再回答。检索不到就明确说没有记录。

    Args:
        query: 要找什么，用自然语言描述
        limit: 返回条数，默认 5

    Returns:
        命中的事实/经历，没有命中会明确说明。
    """
    repo = _repo()
    if repo is None:
        return "当前没有可用的记忆存储。"
    user_id = get_current_user_id()
    query = (query or "").strip()
    if not query:
        return "请给出要检索的内容。"
    facts = repo.search_facts(user_id, query, max(1, min(int(limit or 5), 20)))
    episodes = repo.search_episodes(user_id, query, 3)
    lines = [_line_fact(row) for row in facts] + [_line_episode(row) for row in episodes]
    if not lines:
        return "没有找到相关的历史记忆。"
    return "检索到的记忆：\n" + "\n".join(lines)


@tool
def remember(content: str, subject: str = "") -> str:
    """把用户明确要求长期记住的事实写入记忆。

    只在用户说“记住……”“以后都……”“默认……”时调用。一次性的任务要求
    （例如“这次用 html 画图”）不要写入。

    Args:
        content: 一句话说清楚要记住的事实
        subject: 这条事实关于谁/什么（供应商、零件、用户等），可留空

    Returns:
        写入结果。
    """
    repo = _repo()
    if repo is None:
        return "当前没有可用的记忆存储。"
    content = " ".join((content or "").split())
    if not content:
        return "记忆内容不能为空。"
    fact_id = repo.add_fact(get_current_user_id(), subject, content, source="user")
    if fact_id is None:
        return "记忆写入失败。"
    return f"已记住：{content}"


@tool
def manage_memory(
    action: str,
    kind: str = "fact",
    memory_id: int = 0,
    query: str = "",
    content: str = "",
    subject: str = "",
) -> str:
    """查看、纠错或删除跨会话记忆。

    当用户说“记错了 / 不是这样 / 把这个忘掉 / 我之前说过什么”时使用。
    修改或删除前必须先 search 拿到 id。

    Args:
        action: search / update / delete
        kind: fact（事实）或 episode（近期经历）
        memory_id: update / delete 时必填，来自 search 结果里的 #
        query: search 的关键词；留空则列出最近的记忆
        content: update 时的新内容
        subject: update 时的新主体（可选）

    Returns:
        搜索结果或操作结果。
    """
    repo = _repo()
    if repo is None:
        return "当前没有可用的记忆存储。"
    user_id = get_current_user_id()
    action = (action or "").strip().lower()
    kind = (kind or "fact").strip().lower()
    if kind not in ("fact", "episode"):
        return "kind 只支持 fact / episode。"

    if action == "search":
        if kind == "episode":
            rows = (
                repo.search_episodes(user_id, query, 8)
                if query.strip()
                else repo.list_episodes(user_id, 20)
            )
            return "\n".join(_line_episode(row) for row in rows) or "没有找到匹配的经历。"
        rows = (
            repo.search_facts(user_id, query, 8)
            if query.strip()
            else repo.list_facts(user_id, 20)
        )
        return "\n".join(_line_fact(row) for row in rows) or "没有找到匹配的事实。"

    if action == "update":
        if kind != "fact":
            return "经历不支持修改（它们是一句话的历史记录）。"
        if not memory_id:
            return "update 需要 memory_id，请先 search 拿到 id。"
        if not content.strip() and not subject.strip():
            return "update 至少需要 content 或 subject。"
        ok = repo.update_fact(
            user_id,
            int(memory_id),
            content=content if content.strip() else None,
            subject=subject if subject.strip() else None,
        )
        return "已更新。" if ok else f"没有找到 id 为 {memory_id} 的事实。"

    if action == "delete":
        if not memory_id:
            return "delete 需要 memory_id，请先 search 拿到 id。"
        if kind == "episode":
            ok = repo.delete_episode(user_id, int(memory_id))
            return "已删除该经历。" if ok else f"没有找到 id 为 {memory_id} 的经历。"
        ok = repo.delete_fact(user_id, int(memory_id))
        return "已删除该事实。" if ok else f"没有找到 id 为 {memory_id} 的事实。"

    return "action 只支持 search / update / delete。"