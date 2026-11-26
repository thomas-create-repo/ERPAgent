"""Deterministic write/read quality gates.

These run after the LLM proposes facts and before anything is stored. They are
deliberately narrow: a false positive (dropping a useful fact) is cheaper than
a false memory, but the patterns must not catch ordinary user speech
("上次下单失败了" is a fact; "MCP call failed: timeout" is assistant state).
"""
from __future__ import annotations

import re

from .tokenize import index_terms

_OPS_STATE = re.compile(
    r"沙箱|工具调用|MCP\s*(?:call|error|failed)|"
    r"\bHTTP\s*[45]\d\d\b|\b(?:402|429)\b|"
    r"\btokens?\b|token\s*(?:数|数量|消耗)|"
    r"\b(?:credits?|balance)\b|余额|额度不足|"
    r"rate[- ]?limit|限流|配额|insufficient|"
    r"/mnt/user-data|<uploaded_files>|uploaded_files|"
    r"tool\s*(?:error|timeout|failed)|调用失败|连接超时|"
    r"超时\s*(?:失败|中断|退出)|执行失败|未生成",
    re.IGNORECASE,
)

_MEMORY_STATE = re.compile(
    r"记忆(?:中|里)?(?:没有|未|查不到|找不到)|"
    r"未(?:记录|保存|存储)|没有(?:相关)?记录|"
    r"(?:stored|saved|kept|found)\s+in\s+(?:the\s+)?memory|"
    r"memory\s+(?:has|holds|contains|lacks)\s+(?:no|nothing)|"
    r"no\s+(?:record|trace|mention)\s+of",
    re.IGNORECASE,
)

_TRANSIENT = re.compile(
    r"这次|本次|当前|暂时|临时|目前|现在|今天的|今天的|刚刚|"
    r"this\s+(?:time|turn)|for\s+now|temporar(?:y|ily)",
    re.IGNORECASE,
)

_HIGH_IMPACT = re.compile(
    r"价格|报价|单价|折扣|结算|付款|账期|审批|额度|黑名单|禁用|"
    r"\bprice\b|\bdiscount\b|\bpayment\b|\bcredit\s*limit\b|\bblacklist\b",
    re.IGNORECASE,
)

_WORD_RE = re.compile(r"[\w$'.,%-]+", re.UNICODE)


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
    if category in ("price", "policy"):
        return True
    text = f"{fact.get('subject', '')} {fact.get('content', '')}"
    return _HIGH_IMPACT.search(text) is not None


def _words(text: str) -> set[str]:
    """Normalize names/numbers/dates so '$10M,' and '10m' compare equal."""
    text = re.sub(r"\\[nrt]", " ", text or "")
    text = text.replace("\\u2019", "'").replace("\u2019", "'")
    found: set[str] = set()
    for word in _WORD_RE.findall(text):
        word = word.strip("'.,-").lstrip("$").lower()
        word = word.removesuffix("'s")
        if word:
            found.add(word)
    return found


def restates(fact: dict, recalled_text: str) -> bool:
    """True when a fact only repeats memory the turn already read.

    Like waku: only facts that carry a number/date are dropped this way. A
    Chinese fact without numbers is never dropped here; near-duplicate
    detection below handles rewording.
    """
    if not recalled_text:
        return False
    content = str(fact.get("content", ""))
    key = _words(
        " ".join(
            w for w in content.split()
            if any(c.isupper() or c.isdigit() for c in w)
        )
    )
    has_number = any(w and w[0].isdigit() for w in key)
    return has_number and key <= _words(recalled_text)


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