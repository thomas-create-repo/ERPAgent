"""Deterministic write/read quality gates.

These run after the LLM proposes facts and before anything is stored. They are
deliberately narrow: a false positive (dropping a useful fact) is cheaper than
a false memory, but the patterns must not catch ordinary user speech
("上次下单失败了" is a fact; "MCP call failed: timeout" is assistant state).
"""
from __future__ import annotations

import re
import warnings

from ..prompts import get_patterns, load_config
from .tokenize import index_terms

_FILTER_PATTERNS = get_patterns("memory/filters")
_OPS_STATE = re.compile(_FILTER_PATTERNS["ops_state"], re.IGNORECASE)
_MEMORY_STATE = re.compile(_FILTER_PATTERNS["memory_state"], re.IGNORECASE)
_TRANSIENT = re.compile(_FILTER_PATTERNS["transient"], re.IGNORECASE)
_HIGH_IMPACT = re.compile(_FILTER_PATTERNS["high_impact"], re.IGNORECASE)


def is_ops_state(fact: dict) -> bool:
    text = f"{fact.get('subject', '')} {fact.get('content', '')}"
    return _OPS_STATE.search(text) is not None


def is_memory_state(fact: dict) -> bool:
    text = f"{fact.get('subject', '')} {fact.get('content', '')}"
    return _MEMORY_STATE.search(text) is not None


def is_transient(fact: dict) -> bool:
    text = f"{fact.get('subject', '')} {fact.get('content', '')}"
    return _TRANSIENT.search(text) is not None


def is_high_impact(fact: dict) -> bool:
    category = str(fact.get("category") or "").lower()
    if category == "price":
        return True
    # "policy" is a broad LLM label; a decision or preference is not high
    # impact unless its text actually names a price/approval/payment term.
    text = f"{fact.get('subject', '')} {fact.get('content', '')}"
    return _HIGH_IMPACT.search(text) is not None


def _term_set(text: str) -> set[str]:
    """jieba terms, including the CJK bigrams used by the FTS index."""
    return set(index_terms(text).split())


def _number_terms(text: str) -> set[str]:
    return {
        term for term in _term_set(text)
        if any(character.isdigit() for character in term)
    }


_QUESTION_END = re.compile(_FILTER_PATTERNS["question_end"], re.IGNORECASE)


def is_question_only(
    fact: dict, *, user_text: str, tool_text: str = ""
) -> bool:
    """True when the fact's numbers only occur in a user question.

    A confirmation from the assistant is not a tool result. "Can you deliver
    in 20 days?" followed by "yes" must not become "lead time is 20 days".
    """
    if tool_text.strip():
        return False
    key = _number_terms(str(fact.get("content", "")))
    if not key:
        return False
    sentences = [
        sentence for sentence in re.split(r"(?<=[。！？!?；;\n])", user_text)
        if sentence.strip()
    ]
    hits = [sentence for sentence in sentences if key & _term_set(sentence)]
    return bool(hits) and all(_QUESTION_END.search(sentence.strip()) for sentence in hits)


def restates(fact: dict, recalled_text: str) -> bool:
    """True when a numbered fact only repeats memory the turn already read.

    Chinese has no spaces, so the old word-regex used to miss "交期为20天".
    Use the same jieba terms as search; only facts carrying a number/date are
    dropped here, and near-duplicate detection handles number-free rewording.
    """
    if not recalled_text:
        return False
    key = _number_terms(str(fact.get("content", "")))
    return bool(key) and key <= _term_set(recalled_text)


def is_assistant_only(
    fact: dict,
    *,
    user_text: str,
    assistant_text: str,
    tool_text: str = "",
) -> bool:
    """Reject a fact whose only numeric/date evidence is the assistant's prose.

    This is deliberately narrower than full attribution: it only targets
    numbers (quotes, report counts, dates) that appear in the assistant answer
    and not in the user message or a tool result.
    """
    key = _number_terms(
        f"{fact.get('subject', '')} {fact.get('content', '')}"
    )
    if not key or not assistant_text:
        return False
    source_terms = _term_set(f"{user_text} {tool_text}")
    if key & source_terms:
        return False
    return bool(key & _term_set(assistant_text))


def strip_high_impact(text: str) -> str:
    """Remove price/policy clauses from a profile summary.

    Profile blocks are pinned and bypass the review queue, so approval limits
    or prices must stay in facts where `is_high_impact` can route them to
    human review.
    """
    text = (text or "").strip()
    if not text or not _HIGH_IMPACT.search(text):
        return text
    parts = re.split(r"(?<=[，,。；;！!？?\n])", text)
    kept = [part for part in parts if not _HIGH_IMPACT.search(part)]
    return "".join(kept).strip(" \t，,。；;！!？?\n")


_PROFILE_DETAIL = re.compile(_FILTER_PATTERNS["profile_detail"], re.IGNORECASE)
_PROFILE_NOISE = set(load_config("memory/filters")["profile"]["noise_words"])


def duplicates_profile(
    fact: dict, profile_texts: list[str], threshold: float = 0.9
) -> bool:
    """True when a fact just repeats a profile/working-style summary.

    Profile blocks are already injected; writing the same preference as a
    separate fact doubles the prompt and makes deletion ambiguous.
    """
    subject = str(fact.get("subject") or "")
    category = str(fact.get("category") or "").lower()
    # Supplier/part/price facts often share words with a business-context
    # summary, but they are evidence, not duplicate profile prose.
    if category in ("supplier", "part", "price", "policy") and not subject.startswith("用户"):
        return False
    candidate = _tokens(str(fact.get("content", ""))) - _PROFILE_NOISE
    if len(candidate) < 3:
        return False
    for text in profile_texts:
        other = _tokens(text) - _PROFILE_NOISE
        if not other:
            continue
        if candidate <= other:
            return True
        overlap = len(candidate & other)
        if overlap / len(candidate) >= threshold:
            return True
        if overlap / len(candidate | other) >= 0.7:
            return True
    return False


def _contains_place(text: str) -> bool:
    """Best-effort place-name check using jieba's ns tag."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import jieba.posseg as pseg
        return any(
            flag.startswith("ns") and len(word) >= 2
            for word, flag in pseg.cut(text)
        )
    except Exception:
        return False


def strip_profile_details(text: str) -> str:
    """Keep profile high-level: no part numbers, addresses, dates or quantities."""
    text = (text or "").strip()
    if not text or (
        not _PROFILE_DETAIL.search(text) and not _contains_place(text)
    ):
        return text
    parts = re.split(r"(?<=[，,。；;！!？?\n])", text)
    kept = [
        part for part in parts
        if not _PROFILE_DETAIL.search(part) and not _contains_place(part)
    ]
    return "".join(kept).strip(" \t，,。；;！!？?\n")


def is_artifact_duplicate(fact: dict, artifact_text: str) -> bool:
    subject = " ".join(str(fact.get("subject", "")).split())
    if len(subject) < 2 or not artifact_text:
        return False
    pattern = r"(?<!\w)" + re.escape(subject) + r"(?!\w)"
    return re.search(pattern, " ".join(artifact_text.split()), re.IGNORECASE) is not None


def _tokens(text: str) -> set[str]:
    return set(index_terms(text).split())


def near_duplicate(fact: dict, existing: list[dict], threshold: float = 0.85) -> bool:
    """Jaccard on jieba tokens; catches reworded facts without embeddings."""
    candidate = _tokens(str(fact.get("content", "")))
    if not candidate:
        return False
    for other in existing:
        if str(other.get("subject", "")).strip() != str(fact.get("subject", "")).strip():
            continue
        other_tokens = _tokens(str(other.get("content", "")))
        if not other_tokens:
            continue
        union = candidate | other_tokens
        if union and len(candidate & other_tokens) / len(union) >= threshold:
            return True
    return False


def drop_reason(fact: dict, *, recalled_text: str = "", artifact_text: str = "") -> str | None:
    if is_ops_state(fact):
        return "ops_state"
    if is_memory_state(fact):
        return "memory_state"
    if is_transient(fact):
        return "transient"
    if restates(fact, recalled_text):
        return "restates"
    if is_artifact_duplicate(fact, artifact_text):
        return "artifact_duplicate"
    return None