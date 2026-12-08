"""Pack retrieved facts/episodes into one small prompt block."""
from __future__ import annotations

from .config import MemoryConfig
from .gate import should_retrieve
from .repository import MemoryRepository

MEMORY_SLOT = "<!-- LIVE_MEMORY -->"

HEADER = (
    "以下为跨会话记忆，仅供参考，可能过时；"
    "与用户当前说法冲突时以当前说法为准；不要编造记忆中没有的内容。"
)


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def build_block(
    repo: MemoryRepository | None,
    user_id: str,
    message: str,
    config: MemoryConfig,
) -> str:
    if repo is None or not config.enabled or not (message or "").strip():
        return ""

    retrieve, query, _reason = should_retrieve(message, config)
    if not retrieve:
        return ""

    facts = repo.search_facts(user_id, query, config.retrieval_k)
    episodes = repo.search_episodes(user_id, query, config.episode_k)
    if not facts and not episodes:
        return ""

    lines: list[str] = [HEADER]
    used = len(HEADER)

    if facts:
        lines.append("相关事实：")
        for fact in facts:
            subject = str(fact.get("subject") or "").strip()
            body = _clip(str(fact.get("content") or ""), 220)
            line = f"- [{subject}] {body}" if subject else f"- {body}"
            if used + len(line) > config.injection_chars:
                break
            lines.append(line)
            used += len(line) + 1

    if episodes:
        lines.append("相关经历：")
        for episode in episodes:
            day = str(episode.get("happened_at") or "")[:10]
            body = _clip(str(episode.get("summary") or ""), 180)
            line = f"- ({day}) {body}" if day else f"- {body}"
            if used + len(line) > config.injection_chars:
                break
            lines.append(line)
            used += len(line) + 1

    return "\n".join(lines) if len(lines) > 1 else ""