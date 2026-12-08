"""Deterministic search tokenizer.

No semantic keyword tables: this only turns text into index terms so Postgres
full-text search can work for Chinese. CJK runs become unigrams + bigrams;
Latin/digit runs become whole words.
"""
from __future__ import annotations

import re

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_WORD = re.compile(r"[a-z0-9_]+")
_MAX_TERMS = 64


def terms(text: str, limit: int = _MAX_TERMS) -> list[str]:
    text = (text or "").lower()
    out: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        if term and term not in seen:
            seen.add(term)
            out.append(term)

    for run in _CJK.findall(text):
        for char in run:
            add(char)
        for index in range(len(run) - 1):
            add(run[index:index + 2])

    for word in _WORD.findall(text):
        if len(word) >= 2 or word.isdigit():
            add(word)

    return out[:limit]


def search_terms(text: str) -> str:
    return " ".join(terms(text))


def tsquery(text: str) -> str:
    """Postgres ``to_tsquery`` input: terms OR-ed together.

    Terms are CJK characters / ASCII alnum, so no quoting is needed.
    """
    tokens = terms(text)
    return " | ".join(tokens) if tokens else ""