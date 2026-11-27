"""Batch consolidation: journal rows -> profile / facts / episode.

Borrowed from waku-agent's consolidation, adapted to ERP:
- extract only what the user said (or a tool confirmed);
- never store the assistant's own operating state or "memory has no X";
- don't restate memory the turn read;
- don't duplicate findings already in an artifact;
- keep high-impact facts (price/policy/approval) for human review.
"""
from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime
from typing import Any

from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .filters import (
    drop_reason,
    duplicates_profile,
    is_assistant_only,
    is_high_impact,
    is_question_only,
    near_duplicate,
    strip_high_impact,
    strip_profile_details,
)
from .types import SEMANTIC, utcnow

log = logging.getLogger("erpflow.memory")

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="memory-consolidate")
_PROFILE_SECTIONS = ("role", "business_context", "working_style", "top_of_mind")

CONSOLIDATION_PROMPT = """\
You distill a procurement assistant's recent conversation into long-term memory.

Current memory:
<profile>
{profile}
</profile>
<facts>
{facts}
</facts>

Recent exchanges:
<conversation>
{conversation}
</conversation>

Extract:
1. profile: a concise update to the user's procurement profile.
   role            — their role, company, approval scope
   business_context— main categories, usual suppliers, units, currency, tax terms
   working_style   — output format, chart, language, reporting habits
   top_of_mind     — ongoing procurement plans / categories in focus
   Set shouldUpdate=false when nothing meaningful changed.
2. facts: durable facts about the user, suppliers, parts, prices, policies or
   decisions. Each fact needs a subject (who/what), one self-contained sentence,
   a category (preference|knowledge|context|behavior|goal|supplier|part|price|policy),
   and confidence 0.0-1.0.
3. episode: one sentence summarising what happened in these exchanges, with a date.

Rules:
- Extract only what the USER said, or what a TOOL confirmed. Never extract from
  the assistant's own prose, suggestions or conclusions.
- Never extract the assistant's operating state: tool errors, timeouts, HTTP
  codes, token counts, sandbox paths, uploads, credits/balances, rate limits.
- Never extract "memory has no X" / "could not find X".
- Do not extract a fact that only repeats memory the user already has; use
  factsToRemove with the memory id when new information contradicts an old fact.
- Do not copy report/chart details into facts; keep the conclusion and let the
  artifact hold the details.
- Skip chit-chat, one-offs and session-only state ("this time", "for now").
- Keep one claim per fact. If a sentence mixes an ordinary fact with a price,
  approval or payment detail, split them so only the sensitive claim is
  reviewed.
- A question, request, lookup or comparison is not a fact. Never infer
  "the user is interested in X" or "the user is looking for X" from a question.
- Put preferences and profile details only in profile. Do not repeat the same
  preference, role or category as a fact.
- Never put prices, quotes, approval limits, payment/settlement terms or
  blacklist decisions in profile; those belong in facts so they can be reviewed.
- Profile is a high-level, durable summary only. Do not put part numbers,
  specifications, supplier addresses, quantities or dates in profile; put those
  details in facts.
- Preserve proper nouns, supplier names, part numbers and numbers exactly.
- Write every profile summary, fact and episode in the same language as the
  USER. If the user writes Chinese, output Chinese; do not translate supplier
  names, addresses, part numbers, units, currencies or dates. JSON keys stay
  English.
- If there is nothing worth keeping, return noUpdate=true.

Reply with ONLY this JSON:
{{
  "profile": {{
    "role": {{"summary": "...", "shouldUpdate": false}},
    "business_context": {{"summary": "...", "shouldUpdate": false}},
    "working_style": {{"summary": "...", "shouldUpdate": false}},
    "top_of_mind": {{"summary": "...", "shouldUpdate": false}}
  }},
  "facts": [
    {{"subject": "...", "content": "...", "category": "knowledge", "confidence": 0.8}}
  ],
  "episode": {{"summary": "...", "goal": "...", "task_type": "general", "tags": []}},
  "factsToRemove": [],
  "noUpdate": false
}}"""


class _Msg:
    def __init__(self, type_: str, content: str):
        self.type = type_
        self.content = content


def _extract_text(response) -> str:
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
        note = " ".join(str(row.get("tool_notes") or "").split())[:600]
        if user:
            lines.append(f"User: {user}")
        if assistant:
            lines.append(f"Assistant: {assistant}")
        if note:
            lines.append(f"Tool note: {note}")
    return "\n\n".join(lines)


# Tool notes contain both source-of-truth results (ERP lookups) and artifact
# metadata. Only the latter should suppress facts; treating every tool note as
# an artifact made "subject appears in tool output" drop confirmed facts.
_ARTIFACT_LINE = re.compile(
    r"(?:\bartifact\b|artifact:|附件|报告已生成|"
    r"\.(?:xlsx|pdf|docx|pptx|csv|png|jpe?g)\b)",
    re.IGNORECASE,
)


def _artifact_text(rows: list[dict]) -> str:
    lines: list[str] = []
    for row in rows:
        for line in str(row.get("tool_notes") or "").splitlines():
            if _ARTIFACT_LINE.search(line):
                lines.append(line)
    return "\n".join(lines)


def _snapshot(keeper, now: datetime | None = None) -> tuple[str, str]:
    now_dt = now or utcnow()
    profile: list[str] = []
    facts: list[str] = []
    for item in keeper.list_items(SEMANTIC):
        if not item.is_valid(now_dt):
            continue
        if item.key.startswith("profile."):
            profile.append(f"- {item.key[8:]}: {item.content}")
        elif not item.pinned:
            facts.append(f"- [{item.id}] {item.subject or item.key}: {item.content}")
    return "\n".join(profile) or "(empty)", "\n".join(facts[:20]) or "(empty)"


def _existing_facts(keeper, now: datetime | None = None) -> list[dict]:
    now_dt = now or utcnow()
    return [
        {"subject": item.subject, "content": item.content}
        for item in keeper.list_items(SEMANTIC)
        if item.is_valid(now_dt) and not item.pinned and not item.key.startswith("profile.")
    ]


def _fallback(rows: list[dict], config: MemoryConfig, thread_id: str) -> dict:
    """No LLM: keep only deterministic preferences and a one-line episode."""
    try:
        from .extractor import extract_preferences, summarize_episode

        messages = []
        for row in rows:
            if row.get("user_text"):
                messages.append(_Msg("human", str(row["user_text"])))
            if row.get("assistant_text"):
                messages.append(_Msg("ai", str(row["assistant_text"])))
        preferences = extract_preferences(messages, config)
        digest = summarize_episode(messages, config, thread_id=thread_id)
        episode = {
            "summary": digest.get("summary", ""),
            "goal": digest.get("goal", ""),
            "task_type": digest.get("task_type", "general"),
            "tags": digest.get("tags", []),
            "tools": digest.get("tools", []),
        } if digest.get("summary") else None
        return {
            "profile": {},
            "facts": [],
            "preferences": {
                k: v for k, v in preferences.items()
                if k.startswith("preferred_")
            },
            "episode": episode,
            "factsToRemove": [],
            "review_facts": [],
            "noUpdate": False,
            "used_llm": False,
            "dropped": {"llm_error": 1},
        }
    except Exception:
        return {
            "profile": {}, "facts": [], "preferences": {},
            "episode": None, "factsToRemove": [], "review_facts": [],
            "noUpdate": True, "used_llm": False,
            "dropped": {"llm_error": 1},
        }


def distill(
    rows: list[dict],
    keeper,
    *,
    llm=None,
    config: MemoryConfig | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Turn a batch of journal rows into a normalized, filtered payload."""
    if not rows:
        return {
            "profile": {}, "facts": [], "preferences": {}, "episode": None,
            "factsToRemove": [], "review_facts": [], "noUpdate": True,
            "used_llm": False, "dropped": {},
        }

    cfg = config or getattr(keeper, "config", DEFAULT_MEMORY_CONFIG)
    thread_id = str(rows[-1].get("thread_id") or "")
    profile_text, facts_text = _snapshot(keeper, now)
    prompt = CONSOLIDATION_PROMPT.format(
        profile=profile_text,
        facts=facts_text,
        conversation=_conversation(rows),
    )

    try:
        if llm is None:
            from ..config import get_llm

            llm = get_llm(thinking=False)
        response = _EXECUTOR.submit(lambda: llm.invoke(prompt)).result(
            timeout=cfg.llm_timeout_seconds
        )
        data = _parse_json(_extract_text(response))
        if not data:
            raise ValueError("consolidation returned no JSON")
    except (FutureTimeout, Exception) as exc:
        log.warning("Memory consolidation LLM failed (%s); using rules", exc)
        return _fallback(rows, cfg, thread_id)

    payload = _normalize(data)
    recalled = "\n".join(str(r.get("recalled_text") or "") for r in rows)
    artifacts = _artifact_text(rows)
    user_text = "\n".join(str(r.get("user_text") or "") for r in rows)
    assistant_text = "\n".join(str(r.get("assistant_text") or "") for r in rows)
    tool_text = "\n".join(str(r.get("tool_notes") or "") for r in rows)
    existing = _existing_facts(keeper, now)
    profile_texts = [profile_text]
    profile_texts.extend(
        block.get("summary", "")
        for block in (payload.get("profile") or {}).values()
        if block.get("shouldUpdate") and block.get("summary")
    )

    kept: list[dict] = []
    review: list[dict] = []
    dropped: dict[str, int] = {}
    for fact in payload["facts"]:
        confidence = float(fact.get("confidence") or 0)
        if confidence < cfg.fact_min_confidence:
            dropped["low_confidence"] = dropped.get("low_confidence", 0) + 1
            continue
        reason = drop_reason(fact, recalled_text=recalled, artifact_text=artifacts)
        if reason:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        if is_assistant_only(
            fact,
            user_text=user_text,
            assistant_text=assistant_text,
            tool_text=tool_text,
        ):
            dropped["assistant_only"] = dropped.get("assistant_only", 0) + 1
            continue
        if is_question_only(
            fact, user_text=user_text, tool_text=tool_text
        ):
            dropped["question_only"] = dropped.get("question_only", 0) + 1
            continue
        if duplicates_profile(fact, profile_texts):
            dropped["profile_duplicate"] = dropped.get("profile_duplicate", 0) + 1
            continue
        if near_duplicate(fact, existing):
            dropped["near_duplicate"] = dropped.get("near_duplicate", 0) + 1
            continue
        if cfg.high_impact_review and is_high_impact(fact):
            review.append(fact)
            continue
        kept.append(fact)

    payload["facts"] = kept
    payload["review_facts"] = review
    payload["dropped"] = dropped
    payload["used_llm"] = True
    return payload


def _normalize(data: dict) -> dict[str, Any]:
    profile: dict[str, dict] = {}
    raw_profile = data.get("profile") or {}
    if isinstance(raw_profile, dict):
        for section in _PROFILE_SECTIONS:
            block = raw_profile.get(section)
            if isinstance(block, dict):
                summary = strip_profile_details(
                    strip_high_impact(
                        str(block.get("summary") or "").strip()
                    )
                )
                profile[section] = {
                    "summary": summary,
                    "shouldUpdate": bool(block.get("shouldUpdate", False))
                    and bool(summary),
                }

    facts: list[dict] = []
    for raw in data.get("facts") or []:
        if not isinstance(raw, dict):
            continue
        subject = str(raw.get("subject") or "").strip()
        content = str(raw.get("content") or "").strip()
        if not content:
            continue
        facts.append(
            {
                "subject": subject,
                "content": content,
                "category": str(raw.get("category") or "knowledge"),
                "confidence": float(raw.get("confidence") or 0.6),
                "ttl_days": raw.get("ttl_days"),
            }
        )

    episode = data.get("episode")
    if isinstance(episode, str):
        episode = {"summary": episode}
    if not isinstance(episode, dict):
        episode = None

    preferences = data.get("preferences")
    if not isinstance(preferences, dict):
        preferences = {}

    return {
        "profile": profile,
        "facts": facts,
        "preferences": preferences,
        "episode": episode,
        "factsToRemove": [
            str(item) for item in (data.get("factsToRemove") or [])
        ],
        "noUpdate": bool(data.get("noUpdate")),
        "review_facts": [],
        "dropped": {},
        "used_llm": True,
    }