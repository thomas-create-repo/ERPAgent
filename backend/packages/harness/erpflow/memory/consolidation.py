"""Distill a batch of turns into facts + one episode.

No keyword extraction: the model decides what is worth keeping. The server
only validates shape, deduplicates exact rows, and stores.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import date

from ..log_utils import middleware_logger
from ..prompts import get_prompt
from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .repository import MemoryRepository

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="memory-consolidate")
CONSOLIDATION_PROMPT = get_prompt("memory/consolidation")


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


def _parse_json(text: str) -> dict | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _conversation(rows: list[dict]) -> str:
    lines: list[str] = []
    for row in rows:
        user = " ".join(str(row.get("user_text") or "").split())[:1200]
        assistant = " ".join(str(row.get("assistant_text") or "").split())[:1200]
        note = " ".join(str(row.get("tool_notes") or "").split())[:500]
        if user:
            lines.append(f"User: {user}")
        if assistant:
            lines.append(f"Assistant: {assistant}")
        if note:
            lines.append(f"Tool note: {note}")
    return "\n\n".join(lines)


def _existing_facts(repo: MemoryRepository, user_id: str) -> str:
    rows = repo.list_facts(user_id, limit=20)
    if not rows:
        return "(empty)"
    return "\n".join(
        f"- [{row.get('subject') or '?'}] {row.get('content')}" for row in rows
    )


def _normalize(data: dict) -> dict:
    facts: list[dict] = []
    for raw in data.get("facts") or []:
        if not isinstance(raw, dict):
            continue
        content = " ".join(str(raw.get("content") or "").split())
        if not content:
            continue
        facts.append(
            {
                "subject": " ".join(str(raw.get("subject") or "").split())[:120],
                "content": content[:500],
            }
        )
        if len(facts) >= 8:
            break
    episode = str(data.get("episode") or "").strip()
    return {"facts": facts, "episode": episode[:500]}


def distill(
    rows: list[dict],
    repo: MemoryRepository,
    user_id: str,
    *,
    llm=None,
    config: MemoryConfig | None = None,
) -> dict | None:
    cfg = config or DEFAULT_MEMORY_CONFIG
    if not rows:
        return {"facts": [], "episode": ""}
    prompt = CONSOLIDATION_PROMPT.format(
        facts=_existing_facts(repo, user_id),
        conversation=_conversation(rows),
    )
    try:
        if llm is None:
            from ..config import get_llm

            llm = get_llm(thinking=False)
        response = _EXECUTOR.submit(lambda: llm.invoke(prompt)).result(
            timeout=cfg.llm_timeout_seconds
        )
        data = _parse_json(_content(response))
        if data is None:
            raise ValueError("consolidation returned no JSON")
        return _normalize(data)
    except (FutureTimeout, Exception) as exc:
        middleware_logger.warning(f"Memory consolidation failed: {exc}")
        return None


def consolidate_user(
    repo: MemoryRepository,
    user_id: str,
    config: MemoryConfig | None = None,
    *,
    worker_id: str = "worker",
) -> int:
    """Claim due turns, distill, store, mark consolidated. Returns kept count."""
    cfg = config or DEFAULT_MEMORY_CONFIG
    rows = repo.claim_turns(user_id, worker_id, limit=cfg.consolidate_every)
    if not rows:
        return 0
    payload = distill(rows, repo, user_id, config=cfg)
    if payload is None:
        # Leave rows claimed; the claim expires and the next worker retries.
        return 0

    kept = 0
    for fact in payload["facts"]:
        if repo.add_fact(
            user_id,
            fact["subject"],
            fact["content"],
            source="consolidation",
        ):
            kept += 1
    episode = payload.get("episode") or ""
    if episode:
        repo.add_episode(user_id, episode, happened_at=date.today())
    repo.mark_consolidated([int(row["id"]) for row in rows])
    return kept