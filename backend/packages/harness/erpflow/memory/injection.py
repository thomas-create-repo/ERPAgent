"""Prompt injection packing: pinned profile + query-relevant memory.

The budget is a hard cap. Priority: pinned profile/preferences, then
procedural rules, then episodes, then facts. Lines are dropped, never cut
mid-sentence across sections.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime

from .types import EPISODIC, PROCEDURAL, SEMANTIC, MemoryItem, utcnow

try:  # optional; loading it may try to download the BPE file
    import tiktoken

    _ENC = None
    _ENC_ATTEMPTED = False
    _ENC_LOCK = threading.Lock()
    _ENC_EVENT = threading.Event()
    _ENC_RESULT: dict = {}

    def _load_encoder() -> None:
        try:
            _ENC_RESULT["enc"] = tiktoken.get_encoding("cl100k_base")
        except Exception:
            pass
        finally:
            _ENC_EVENT.set()

    def _encoder():
        global _ENC, _ENC_ATTEMPTED
        if _ENC_ATTEMPTED:
            return _ENC
        with _ENC_LOCK:
            if _ENC_ATTEMPTED:
                return _ENC
            _ENC_ATTEMPTED = True
            thread = threading.Thread(
                target=_load_encoder, daemon=True, name="memory-tokenizer"
            )
            thread.start()
            # Offline environments make tiktoken block on a download; never
            # let prompt injection wait on it. Fall back to a CJK-aware estimate.
            _ENC_EVENT.wait(timeout=1.5)
            _ENC = _ENC_RESULT.get("enc")
            return _ENC
except Exception:  # pragma: no cover - fallback path
    _ENC = None

    def _encoder():
        return None


HEADER = (
    "以下为跨会话记忆，仅供参考，可能过时；"
    "与用户当前说法冲突时以当前说法为准；不要编造记忆中没有的内容。"
)


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    enc = _encoder()
    if enc is not None:
        try:
            return len(enc.encode(text))
        except Exception:
            pass
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk + max(0, len(text) - cjk) // 4


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _line(item: MemoryItem, limit: int = 220) -> str:
    stamp = (item.created_at or "")[:10]
    label = item.category or item.type
    body = _clip(item.summary or item.content, limit)
    return f"- [{stamp or '未知时间'}][{label}] {body}（id: {item.id}）"


@dataclass
class InjectionBundle:
    text: str = ""
    used_ids: list[str] = field(default_factory=list)
    sections: list[str] = field(default_factory=list)
    tokens: int = 0


def _take_lines(
    title: str,
    lines: list[str],
    *,
    budget: int,
    used: int,
    used_ids: list[str],
) -> tuple[str, int]:
    if not lines:
        return "", used
    chosen: list[str] = [f"### {title}"]
    for line in lines:
        cost = estimate_tokens(line)
        if used + cost > budget:
            break
        chosen.append(line)
        used += cost
    if len(chosen) == 1:
        return "", used
    return "\n".join(chosen), used


def _dedupe_hits(hits, *, limit: int, skip_ids: set[str]) -> list[MemoryItem]:
    """Deduplicate exact hits, not all facts sharing a subject.

    A supplier can legitimately have an address and a lead time; suppressing
    every fact after the first one made a location query return the lead-time
    fact instead. The token budget and `limit` already cap the result.
    """
    out: list[MemoryItem] = []
    seen_ids: set[str] = set()
    seen_content: set[str] = set()
    for item, _score in hits:
        if item.id in skip_ids or item.id in seen_ids:
            continue
        content_key = " ".join((item.content or "").lower().split())
        if content_key and content_key in seen_content:
            continue
        seen_ids.add(item.id)
        if content_key:
            seen_content.add(content_key)
        out.append(item)
        if len(out) >= limit:
            break
    return out


def build_bundle(
    keeper,
    query: str,
    *,
    retrieve: bool = True,
    budget_tokens: int | None = None,
    now: datetime | None = None,
) -> InjectionBundle:
    """Build the WARM block for one model call."""
    if not getattr(keeper, "available", False):
        return InjectionBundle()

    budget = budget_tokens or keeper.config.injection_tokens
    now_dt = now or utcnow()

    pinned_text = keeper.build_pinned_block(now_dt)
    pinned_lines = pinned_text.splitlines() if pinned_text else []

    used = estimate_tokens(HEADER)
    sections: list[str] = []
    used_ids: list[str] = []

    # Pinned block may use at most 45% of the budget.
    pinned_budget = max(120, int(budget * 0.45))
    block, used = _take_lines(
        "用户画像与偏好", pinned_lines,
        budget=pinned_budget, used=used, used_ids=used_ids,
    )
    if block:
        sections.append(block)

    if retrieve and query.strip():
        skip_ids = {
            item.id for item in keeper.list_items(SEMANTIC)
            if item.pinned or item.key.startswith("profile.")
        }
        # Rules first: they are short and change the answer.
        rule_hits = keeper.search(query, k=4, types=[PROCEDURAL])
        rules = _dedupe_hits(rule_hits, limit=2, skip_ids=skip_ids)
        rule_lines = [_line(item, 160) for item in rules]
        block, used = _take_lines(
            "相关经验", rule_lines,
            budget=min(budget, used + int(budget * 0.2)),
            used=used, used_ids=used_ids,
        )
        if block:
            sections.append(block)
            used_ids.extend(item.id for item in rules)

        episode_hits = keeper.search(query, k=4, types=[EPISODIC])
        episodes = _dedupe_hits(episode_hits, limit=2, skip_ids=set(used_ids))
        episode_lines = [_line(item, 180) for item in episodes]
        block, used = _take_lines(
            "相关近期任务", episode_lines,
            budget=min(budget, used + int(budget * 0.15)),
            used=used, used_ids=used_ids,
        )
        if block:
            sections.append(block)
            used_ids.extend(item.id for item in episodes)

        fact_hits = keeper.search(query, k=5, types=[SEMANTIC])
        facts = _dedupe_hits(
            fact_hits, limit=3, skip_ids=set(used_ids) | skip_ids
        )
        fact_lines = [_line(item, 200) for item in facts]
        block, used = _take_lines(
            "相关事实", fact_lines,
            budget=budget, used=used, used_ids=used_ids,
        )
        if block:
            sections.append(block)
            used_ids.extend(item.id for item in facts)

    if not sections:
        return InjectionBundle()

    text = HEADER + "\n\n" + "\n\n".join(sections)
    return InjectionBundle(
        text=text,
        used_ids=list(dict.fromkeys(used_ids)),
        sections=[s.splitlines()[0].removeprefix("### ") for s in sections],
        tokens=estimate_tokens(text),
    )