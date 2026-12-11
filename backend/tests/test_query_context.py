"""Query understanding: follow-up resolution, time ranges, glossary, expansion."""
from __future__ import annotations

from datetime import date

import pytest

from erpflow.data.query import (
    CONVERSATION_HEADER,
    build_query_context,
    parse_recent_turns,
    resolve_time_range,
    strip_context_blocks,
)
from erpflow.data.semantic import SemanticCatalog


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("上个月的采购金额", (date(2026, 11, 1), date(2026, 11, 30))),
        ("本月采购金额", (date(2026, 12, 1), date(2026, 12, 11))),
        ("今年采购金额", (date(2026, 1, 1), date(2026, 12, 11))),
        ("去年采购金额", (date(2025, 1, 1), date(2025, 12, 31))),
        ("近7天采购金额", (date(2026, 12, 5), date(2026, 12, 11))),
        ("2026年3月采购金额", (date(2026, 3, 1), date(2026, 3, 31))),
        ("2026 Q1 采购金额", (date(2026, 1, 1), date(2026, 3, 31))),
        ("上季度采购金额", (date(2026, 7, 1), date(2026, 9, 30))),
    ],
)
def test_resolve_time_range(text, expected):
    assert resolve_time_range(text, today=date(2026, 12, 11)) == expected


def test_resolve_time_range_returns_none_without_time_expression():
    assert resolve_time_range("供应商有哪些", today=date(2026, 12, 11)) is None


def test_parse_recent_turns_and_strip_context():
    text = (
        "那上个月呢？\n\n"
        f"{CONVERSATION_HEADER}\n"
        "用户: 今年每月采购金额趋势\n"
        "助手: 已查询 1-10 月\n"
        "用户: 那上个月呢？"
    )
    turns = parse_recent_turns(text)
    assert turns[0] == ("用户", "今年每月采购金额趋势")
    assert strip_context_blocks(text) == "那上个月呢？"


def test_build_query_context_resolves_follow_up_and_glossary():
    catalog = SemanticCatalog.load()
    text = (
        "那核心供应商上个月呢？\n\n"
        f"{CONVERSATION_HEADER}\n"
        "用户: 今年每月采购金额趋势\n"
        "用户: 那核心供应商上个月呢？"
    )
    context = build_query_context(text, catalog, today=date(2026, 12, 11))
    assert "今年每月采购金额趋势" in context.standalone_query
    assert context.time_range == (date(2026, 11, 1), date(2026, 11, 30))
    assert any(card["name"] == "core_supplier" for card in context.glossary)
    # 扩展问法只用于召回，且应使用 glossary 同义词。
    assert any("重点供应商" in q for q in context.expanded_queries)


def test_query_context_adds_vehicle_bom_hints():
    catalog = SemanticCatalog.load()
    context = build_query_context("骑士150 2026款需要什么零部件", catalog)
    text = "\n".join(context.notes())
    assert "replace(model_name" in text
    assert "effective_from" in text


def test_query_context_disambiguates_inventory_warning():
    catalog = SemanticCatalog.load()
    context = build_query_context(
        "帮我找出低于预警值的零部件都是用于哪些车型", catalog
    )
    text = "\n".join(context.notes())
    assert any(card["term"] == "预警值" for card in context.glossary)
    assert "inventory.safety_stock" in text
