"""DataAgent 单元测试：SQL 校验、语义层、只读数据源。"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from erpflow.data.semantic import SemanticCatalog
from erpflow.data.source import SqlAlchemySource
from erpflow.data.sql_guard import validate_readonly
from erpflow.data.types import SqlValidationError


def test_validate_readonly_adds_limit():
    sql = validate_readonly("select * from parts", dialect="postgres", max_rows=50)
    assert "LIMIT 51" in sql.upper()


def test_validate_readonly_allows_cte():
    sql = validate_readonly(
        "with x as (select 1 as n) select * from x",
        dialect="postgres",
        max_rows=10,
    )
    assert "WITH" in sql.upper()


@pytest.mark.parametrize(
    "sql",
    [
        "delete from parts",
        "update parts set name='x'",
        "drop table parts",
        "insert into parts (name) values ('x')",
        "select * from parts; drop table parts",
        "select pg_sleep(1)",
        "select * into backup from parts",
    ],
)
def test_validate_readonly_blocks_writes_and_dangerous_sql(sql):
    with pytest.raises(SqlValidationError):
        validate_readonly(sql, dialect="postgres", max_rows=50)


def test_semantic_catalog_search_prefers_relevant_tables():
    catalog = SemanticCatalog.load()
    cards = catalog.search("哪些零件库存低于安全库存", top_k=8)
    haystack = " ".join(card["text"] for card in cards)
    assert "inventory" in haystack
    assert "parts" in haystack


def test_semantic_catalog_render_contains_metrics_and_examples():
    catalog = SemanticCatalog.load()
    rendered = catalog.render("今年每月采购金额趋势")
    assert "SQL_CONTEXT" in rendered
    assert "purchase_amount" in rendered
    assert "参考 SQL" in rendered


def test_sqlalchemy_source_truncates_and_describes():
    source = SqlAlchemySource("sqlite://", max_rows=2, timeout_seconds=5)
    with source._engine.begin() as conn:
        conn.execute(text("create table demo (id integer primary key, name text)"))
        conn.execute(text("insert into demo (name) values ('a'), ('b'), ('c')"))

    result = source.query("select * from demo order by id", max_rows=2)
    assert result.columns == ["id", "name"]
    assert result.row_count == 2
    assert result.truncated is True
    assert result.rows[0][1] == "a"

    description = source.describe_table("demo")
    assert [column["name"] for column in description.columns] == ["id", "name"]
    assert description.primary_key == ["id"]
    source.close()

def test_order_intake_skips_router_for_analytics_question():
    import asyncio

    from langchain_core.messages import HumanMessage

    from erpflow.middlewares.order_intake import OrderIntakeMiddleware

    class _NoCallRouter:
        def with_structured_output(self, *_args, **_kwargs):
            raise AssertionError("analytics question must not call the order router")

    middleware = OrderIntakeMiddleware(router_model=_NoCallRouter())
    state = {"messages": [HumanMessage(content="今年每月采购金额趋势")]}
    assert asyncio.run(middleware._adecide(state)) is False


def test_qdrant_retriever_ingest_and_search():
    from qdrant_client import QdrantClient

    from erpflow.data.ingest import ingest_catalog
    from erpflow.data.retrieval import QdrantRetriever

    class _FakeEmbedder:
        """Deterministic 4-dim embedding; avoids downloading a model in unit tests."""

        def embed(self, texts):
            return [
                [
                    float(text.count("库存")),
                    float(text.count("采购")),
                    float(text.count("供应商")),
                    1.0,
                ]
                for text in texts
            ]

    client = QdrantClient(":memory:")
    retriever = QdrantRetriever("", client=client)
    retriever._embedder = _FakeEmbedder()

    catalog = SemanticCatalog.load()
    counts = ingest_catalog(retriever, catalog, recreate=True)
    assert counts["schema_cards"] > 0
    assert counts["sql_examples"] == len(catalog.examples)

    cards = retriever.search_schema("库存预警", top_k=5)
    assert cards
    assert any("库存" in card["text"] for card in cards)

    examples = retriever.search_examples("采购金额趋势", top_k=2)
    assert examples
    assert any("采购金额" in example["question"] for example in examples)
    retriever.close()


def test_sql_analyst_resolves_only_data_tools():
    from erpflow.data import get_data_source, get_semantic_catalog
    from erpflow.subagents.loader import load_subagent_configs, resolve_subagent_tools
    from erpflow.tools.data_tools import build_data_tools

    tools = build_data_tools(get_data_source(), get_semantic_catalog())
    specs = resolve_subagent_tools(load_subagent_configs(), tools)
    sql = next(spec for spec in specs if spec["name"] == "sql-analyst")
    assert {tool.name for tool in sql["tools"]} == {
        "list_tables",
        "describe_table",
        "run_readonly_sql",
        "search_schema",
        "search_sql_examples",
    }
    assert "model" in sql
    assert not any(tool.name == "generate_chart" for tool in sql["tools"])
