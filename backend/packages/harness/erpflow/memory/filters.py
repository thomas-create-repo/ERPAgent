"""Deterministic write/read quality gates.

These run after the LLM proposes facts and before anything is stored. They are
deliberately narrow: a false positive (dropping a useful fact) is cheaper than
a false memory, but the patterns must not catch ordinary user speech
("上次下单失败了" is a fact; "MCP call failed: timeout" is assistant state).
"""
from __future__ import annotations

import re
import warnings

from .tokenize import index_terms

_OPS_STATE = re.compile(
    r"沙箱|工具调用|MCP\s*(?:call|error|failed)|"
    r"\bHTTP\s*[45]\d\d\b|\b(?:402|429)\b|"
    r"\btokens?\b|token\s*(?:数|数量|消耗)|"
    r"\b(?:credits?|balance)\b|余额|额度不足|"
    r"rate[- ]?limit|限流|配额|insufficient|"
    r"/mnt/user-data|<uploaded_files>|uploaded_files|"
    r"tool\s*(?:error|timeout|failed)|调用失败|连接超时|"
    r"超时\s*(?:失败|中断|退出)|执行失败|未生成|"
    r"用户(?:正在)?(?:关注|查询|查看|跟踪)|正在(?:查询|查找|关注|跟踪)",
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
    r"价格|报价|单价|折扣|账期|审批|额度|黑名单|禁用|"
    r"结算(?:方式|账期|周期|条件|条款)|付款(?:方式|账期|周期|条件|条款)|"
    r"\bprice\b|\bdiscount\b|\bpayment\b|\bcredit\s*limit\b|\bblacklist\b",
    re.IGNORECASE,
)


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


_QUESTION_END = re.compile(
    r"(?:吗|呢|么|是否|能否|可不可以|多少|几(?:天|个|件|台|吨|月|年)|[？?])\s*$"
)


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


_PROFILE_DETAIL = re.compile(
    r"\b[A-Za-z]{1,6}[-_]?\d{2,}\b|"
    r"\b\d+Cr\b|"
    r"位于|地址|坐落|"
    r"\b(?:19|20)\d{2}[-/年]\d{1,2}|"
    r"\d+\s*(?:件|台|吨|个|套|天|周|月|年)\b",
    re.IGNORECASE,
)

_PROFILE_NOISE = {
    "用户", "主要", "负责", "品类", "方面", "相关", "进行", "使用",
    "要求", "以后", "不要", "不", "采购", "所有", "只", "采用",
}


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