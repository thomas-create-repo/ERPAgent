"""Retrieval trace regression tests.

These are deterministic retrieval-only tests: no LLM, no Qdrant warmup, no SQL
generation.  They assert the intermediate artifacts that decide whether the
SQL model receives the right schema.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from erpflow.data import get_semantic_catalog
from erpflow.data.middleware import DataContextMiddleware
from erpflow.prompts import get_prompt

CASES_PATH = Path(__file__).parent / "retrieval" / "cases.yaml"


def _load_cases():
    data = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))
    return data["cases"]


CASES = _load_cases()


@pytest.fixture(scope="module")
def middleware():
    return DataContextMiddleware(get_semantic_catalog(), None)


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_retrieval_trace(case, middleware):
    trace = middleware.build_trace(
        case["query"],
        system_prompt=get_prompt("subagents/sql-analyst"),
    )

    # (1) 原始 query
    assert trace["input"]["raw_query"] == case["query"]

    # (2) 改写结果：standalone / canonical / time / glossary / expansion
    rewrite = trace["rewrite"]
    assert rewrite["standalone_query"]
    assert rewrite["canonical_query"]
    expected_terms = case["expected"].get("glossary_terms")
    if expected_terms is not None:
        assert [item["term"] for item in rewrite["glossary"]] == expected_terms

    if "time_range" in case["expected"]:
        expected_range = case["expected"]["time_range"]
        if expected_range is None:
            assert rewrite["time_range"] is None
        else:
            assert rewrite["time_range"] == [str(value) for value in expected_range]
    if case["expected"].get("time_range_present"):
        assert rewrite["time_range"] is not None

    # (3) 召回：Qdrant/keyword 至少有一条；merged count 与候选一致
    recall = trace["recall"]
    assert recall["queries"]
    assert recall["merged_count"] > 0
    assert recall["keyword"] or recall["qdrant"]

    # (4) 精排：分数、阈值、选中表/列/指标
    rerank = trace["rerank"]
    assert rerank["table_scores"]
    assert "threshold" in rerank
    tables = rerank["selected_tables"]
    expected = case["expected"]
    assert len(tables) <= expected.get("tables_max", 5)
    for table in expected.get("tables_include", []):
        assert table in tables, f"{case['id']}: missing table {table}: {tables}"
    for column in expected.get("columns_include", []):
        assert column in rerank["selected_columns"], (
            f"{case['id']}: missing column {column}: {rerank['selected_columns']}"
        )
    for column in expected.get("columns_exclude", []):
        assert column not in rerank["selected_columns"]

    for metric in expected.get("metrics_include", []):
        assert any(metric in text for text in rerank["metrics"]), (
            f"{case['id']}: missing metric {metric}: {rerank['metrics']}"
        )

    # (5) 最终 prompt
    prompt = trace["prompt"]
    assert prompt["context"]
    assert prompt["system_prompt"]
    assert prompt["context_chars"] <= 9000
    for text in expected.get("prompt_contains", []):
        needle = str(text)
        assert needle in prompt["context"], f"{case['id']}: prompt missing {needle}"
    for text in expected.get("prompt_forbidden", []):
        needle = str(text)
        assert needle not in prompt["context"], f"{case['id']}: prompt contains {needle}"

    # (6) SQL 字段存在。检索测试不调用 LLM，因此为 null。
    assert "sql" in trace
    assert trace["sql"] is None


def test_trace_can_include_qdrant_candidates(monkeypatch):
    """The same trace shape must work when a vector retriever is available."""
    from erpflow.data.semantic import SemanticCatalog

    catalog = SemanticCatalog.load()

    class _FakeRetriever:
        def search_cards(self, query, *, kinds=(), top_k=20):
            cards = []
            for card in catalog.search(query, top_k=top_k):
                cards.append({**card, "_vector_score": 0.9})
            return cards

        def search_examples(self, query, top_k=3):
            return catalog.search_examples(query, top_k=top_k)

    trace = DataContextMiddleware(catalog, _FakeRetriever()).build_trace(
        "帮我找出低于预警值的零部件都是用于哪些车型"
    )
    assert trace["backend"]["vector_enabled"] is True
    assert trace["recall"]["qdrant"]
    assert trace["recall"]["merged_count"] > 0
    assert "inventory.safety_stock" in trace["prompt"]["context"]


def test_schema_has_no_duplicate_part_warning_field():
    from pathlib import Path

    from erpflow.data.semantic import SemanticCatalog

    schema = (
        Path(__file__).resolve().parents[1] / "erp_mock" / "schema.sql"
    ).read_text(encoding="utf-8")
    assert "stock_warning_value" not in schema
    catalog = SemanticCatalog.load()
    assert "stock_warning_value" not in catalog.tables["parts"]["columns"]


def test_trace_fields_are_complete(middleware):
    trace = middleware.build_trace("帮我找出低于预警值的零部件都是用于哪些车型")
    for key in ("input", "rewrite", "recall", "rerank", "schema", "prompt", "sql"):
        assert key in trace
    assert trace["rewrite"]["standalone_query"]
    assert trace["rewrite"]["canonical_query"]
    assert trace["recall"]["merged_count"]
    assert trace["rerank"]["selected_tables"]
    assert trace["rerank"]["selected_columns"] is not None
    assert trace["prompt"]["context"]
    assert trace["sql"] is None
