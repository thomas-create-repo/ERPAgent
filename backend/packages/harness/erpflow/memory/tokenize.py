"""Chinese/English tokenization for memory search.

PostgreSQL cannot call jieba from a trigger without a PL/Python extension, and
installing a Chinese parser extension (zhparser / pg_jieba) is explicitly out
of scope. So the contract is:

    Python writes ``search_terms`` (jieba tokens, space separated)
    PostgreSQL generates ``search_vector`` from ``search_terms``
    PostgreSQL GIN-indexes ``search_vector``
    Python reranks the DB prefilter with BM25

Both index-time and query-time tokenization go through this module, so the
tsvector lexemes and the BM25 tokens always agree.
"""
from __future__ import annotations

import re
import threading

import jieba

# Business vocabulary that must not be split by the generic dictionary.
_BUILTIN = (
    "供应商", "零部件", "采购订单", "采购单", "交期", "账期", "含税", "未税",
    "比价", "询价", "报价", "入库", "出库", "盘点", "库存预警", "库存",
    "审批", "驳回", "合同", "订单明细", "信用评级",
)

_STOP = {
    "的", "了", "是", "在", "和", "与", "及", "或", "而", "被", "把", "让",
    "我", "你", "他", "她", "它", "我们", "你们", "他们",
    "这", "那", "这个", "那个", "这些", "那些", "这里", "那里",
    "一下", "一点", "一些", "什么", "怎么", "怎样", "如何",
    "帮", "请", "麻烦", "看看", "查查", "帮我", "给我",
    "吗", "呢", "吧", "啊", "呀", "哦", "嗯", "就", "都", "也", "很",
    "太", "还", "又", "再", "已经", "可以", "需要", "应该", "能够",
    "上次", "之前", "以前", "原来", "那家", "这家", "那些", "这些",
}

_SAFE = re.compile(r"^[0-9a-zA-Z\u4e00-\u9fff]+$")
_init_lock = threading.Lock()
_initialized = False


def init_tokenizer(userdict_path: str | None = None) -> None:
    """Load the prefix dictionary once per process (about 0.3s)."""
    global _initialized
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        if userdict_path:
            try:
                jieba.load_userdict(userdict_path)
            except Exception:
                # A missing/broken domain dictionary must never break memory.
                pass
        for word in _BUILTIN:
            jieba.add_word(word)
        jieba.initialize()
        _initialized = True


def add_entity(name: str) -> None:
    """Add a supplier/part name to the process dictionary.

    This only changes segmentation; results are still filtered by user_id, so
    it cannot leak one user's memory into another user's search.
    """
    name = (name or "").strip()
    if 2 <= len(name) <= 20 and _SAFE.match(name):
        jieba.add_word(name)


def _clean(tokens) -> list[str]:
    out: list[str] = []
    for token in tokens:
        token = (token or "").strip().lower()
        if not token or token in _STOP or not _SAFE.match(token):
            continue
        # A bare Chinese character is mostly noise. ASCII single chars
        # ("5", "a") are kept because they can be version/number queries.
        if len(token) == 1 and not token.isascii():
            continue
        out.append(token)
    return list(dict.fromkeys(out))


def _fallback_terms(text: str, *, allow_raw: bool) -> list[str]:
    """Last resort when jieba yields nothing (emoji-only, punctuation...)."""
    from .scoring import tokenize

    tokens = [
        t for t in tokenize(text)
        if t.strip() and _SAFE.match(t.strip())
    ]
    if tokens:
        return list(dict.fromkeys(tokens))
    if not allow_raw:
        return []
    safe = " ".join((text or "").lower().split())
    if not safe:
        return []
    # Keep the CHECK constraint satisfiable for unusual content, but never
    # let punctuation-only text become a tsquery operand.
    return [re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "_", safe)[:500] or "_"]


def index_terms(text: str) -> str:
    """Write-time tokens. Never returns empty for non-empty content."""
    init_tokenizer()
    text = (text or "").lower()
    tokens = _clean(jieba.lcut_for_search(text))
    if not tokens:
        tokens = _fallback_terms(text, allow_raw=True)
    # A long CJK entity ("华胜机械") must also match its parts ("华胜"):
    # PostgreSQL's 'simple' tsvector has no prefix matching for lexemes.
    expanded: list[str] = []
    for token in tokens:
        expanded.append(token)
        if len(token) >= 3 and all("\u4e00" <= ch <= "\u9fff" for ch in token):
            expanded.extend(token[i:i + 2] for i in range(len(token) - 1))
    return " ".join(dict.fromkeys(expanded))


def query_terms(text: str) -> list[str]:
    """Query-time tokens. Empty means "unsearchable", not "recent"."""
    init_tokenizer()
    text = (text or "").lower()
    tokens = _clean(jieba.lcut(text))
    if not tokens:
        tokens = _fallback_terms(text, allow_raw=False)
    return tokens


def to_tsquery(text: str) -> str | None:
    """Build a safe OR tsquery.

    Tokens are restricted to ``[0-9A-Za-z\\u4e00-\\u9fff]``, so operators such
    as ``& | ! ( ) :`` can never be injected. OR (not AND) is deliberate: a
    Chinese question often carries several words, and AND would return nothing;
    BM25 reranking is what makes the result precise.
    """
    tokens = query_terms(text)
    return " | ".join(tokens) if tokens else None


def reset_tokenizer_for_tests() -> None:
    global _initialized
    _initialized = False