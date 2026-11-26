"""Unit tests for jieba/tsquery tokenization (no database needed)."""
from __future__ import annotations

from erpflow.memory.tokenize import (
    add_entity,
    index_terms,
    query_terms,
    to_tsquery,
)


def test_query_terms_keep_business_words_and_drop_reference_words():
    terms = query_terms("上次华胜那家供应商交期怎么样")
    assert "华胜" in terms
    assert "供应商" in terms
    assert "交期" in terms
    assert "上次" not in terms
    assert "那家" not in terms


def test_index_terms_are_never_empty_for_normal_content():
    terms = index_terms("华胜机械的交期偏长，超过 20 天")
    assert terms
    assert "华胜" in terms or "华胜机械" in terms
    assert "交期" in terms


def test_entity_dictionary_keeps_supplier_name_whole():
    add_entity("华胜机械")
    terms = index_terms("华胜机械的交期偏长")
    assert "华胜机械" in terms.split()


def test_to_tsquery_is_or_and_never_contains_operators():
    tsq = to_tsquery("华胜 & 交期 | ! 供应商")
    assert tsq is not None
    assert "&" not in tsq
    assert "!" not in tsq
    assert "华胜" in tsq
    assert "交期" in tsq
    assert "供应商" in tsq


def test_empty_or_punctuation_query_means_unsearchable():
    assert to_tsquery("") is None
    assert to_tsquery("!!! ??? ...") is None


def test_index_terms_handles_emoji_only_content():
    # The DB CHECK requires non-empty search_terms for non-empty content.
    assert index_terms("🙂🙂") != ""


def test_english_is_lowercased_and_searchable():
    terms = index_terms("Supplier Müller lead time 20 days")
    assert "supplier" in terms
    assert "20" in terms