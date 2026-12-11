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


def test_qdrant_retriever_filters_cards_by_kind():
    from qdrant_client import QdrantClient

    from erpflow.data.ingest import ingest_catalog
    from erpflow.data.retrieval import QdrantRetriever

    class _FakeEmbedder:
        def embed(self, texts):
            return [
                [
                    float(text.count("库存")),
                    float(text.count("供应商")),
                    float(text.count("采购")),
                    1.0,
                ]
                for text in texts
            ]

    client = QdrantClient(":memory:")
    retriever = QdrantRetriever("", client=client)
    retriever._embedder = _FakeEmbedder()
    ingest_catalog(retriever, SemanticCatalog.load(), recreate=True)

    glossary = retriever.search_cards(
        "核心供应商", kinds=("glossary",), top_k=4
    )
    assert glossary
    assert all(card["kind"] == "glossary" for card in glossary)
    assert any(card.get("name") == "core_supplier" for card in glossary)

    columns = retriever.search_cards(
        "供应商名称", kinds=("column",), top_k=8
    )
    assert columns
    assert all(card["kind"] == "column" for card in columns)
    retriever.close()


def test_qdrant_retriever_skips_search_while_loading():
    from qdrant_client import QdrantClient

    from erpflow.data.retrieval import QdrantRetriever

    class _ExplodingEmbedder:
        def embed(self, texts):
            raise AssertionError("must not embed while warmup is still loading")

    retriever = QdrantRetriever("", client=QdrantClient(":memory:"))
    retriever._embedder = _ExplodingEmbedder()
    retriever._warm_state = "loading"

    assert retriever.search_schema("库存预警") == []
    assert retriever.search_examples("采购金额趋势") == []
    retriever.close()


def test_qdrant_warmup_probes_after_loading():
    from qdrant_client import QdrantClient

    from erpflow.data.retrieval import QdrantRetriever

    class _CountingEmbedder:
        def __init__(self):
            self.calls: list[list[str]] = []

        def embed(self, texts):
            self.calls.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

    retriever = QdrantRetriever("", client=QdrantClient(":memory:"))
    embedder = _CountingEmbedder()
    retriever._embedder = embedder

    retriever.warmup()

    assert retriever._warm_state == "ready"
    assert embedder.calls == [["warmup"]]
    retriever.close()


def test_find_vehicle_uses_fuzzy_name_and_code():
    import asyncio
    import json

    from erpflow.data.types import QueryResult
    from erpflow.tools.data_tools import build_data_tools

    class _Source:
        def __init__(self):
            self.sql = ""

        def query(self, sql, max_rows=None):
            self.sql = sql
            return QueryResult(
                sql=sql,
                columns=[
                    "id",
                    "model_code",
                    "model_name",
                    "model_year",
                    "variant",
                    "status",
                ],
                rows=[[17, "M-150A", "骑士 150", 2026, "standard", 1]],
                row_count=1,
            )

    source = _Source()
    tools = {
        tool.name: tool
        for tool in build_data_tools(source, __import__("types").SimpleNamespace())
    }
    payload = json.loads(
        asyncio.run(tools["find_vehicle"].ainvoke({"query": "骑士150", "model_year": 2026}))
    )
    assert payload["vehicles"][0]["model_code"] == "M-150A"
    assert "replace(lower(model_name), ' ', '')" in source.sql
    assert "model_year = 2026" in source.sql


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
        "find_vehicle",
        "run_readonly_sql",
        "get_query_result",
        "search_schema",
        "search_sql_examples",
    }
    assert "model" in sql
    assert not any(tool.name == "generate_chart" for tool in sql["tools"])


def test_validate_readonly_rejects_bind_parameters():
    """DataAgent 只执行自包含 SQL；:name / %(name)s 在执行前就拒绝。"""
    for sql in (
        "select * from parts where name like :pattern",
        "select * from parts where name like %(pattern)s",
        "select * from parts where id = $1",
    ):
        with pytest.raises(SqlValidationError) as caught:
            validate_readonly(sql, dialect="postgres", max_rows=50)
        assert caught.value.code == "BIND_PARAM_UNSUPPORTED"
        assert caught.value.retryable is False


def test_validate_readonly_allows_colons_inside_literals_and_comments():
    """字符串/JSON/注释里的冒号不是绑定参数，不能被误杀。"""
    for sql in (
        "select ':name' as s",
        'select \'{"a":1}\' as raw',
        "select 1 as x -- :name 50%",
        "select 'a:foo' as s",
    ):
        normalized = validate_readonly(sql, dialect="postgres", max_rows=10)
        assert "SELECT" in normalized.upper()


def test_query_uses_no_parameters_execution_option():
    """no_parameters=True 让空参数集合不传给 DBAPI，避免 % 被当占位符。"""
    from unittest.mock import MagicMock

    source = SqlAlchemySource("sqlite://", max_rows=10, timeout_seconds=5)
    source.dialect = "postgres"
    source.schema = None

    result = MagicMock()
    result.keys.return_value = ["x"]
    result.fetchmany.return_value = [(1,)]

    conn = MagicMock()
    conn.exec_driver_sql.side_effect = [None, None, result]

    engine = MagicMock()
    engine.begin.return_value.__enter__.return_value = conn
    source._engine = engine

    out = source.query("select 1 as x", 10)

    assert out.rows == [[1]]
    select_call = conn.exec_driver_sql.call_args_list[-1]
    assert select_call.kwargs["execution_options"] == {"no_parameters": True}


def test_postgres_percent_and_colon_literals_execute():
    """真实 PostgreSQL 上验证 LIKE %、JSON、:name 字面量、注释、取模。"""
    from erpflow.config import DATA_DB_SCHEMA, DATA_DB_URL

    try:
        source = SqlAlchemySource(
            DATA_DB_URL, schema=DATA_DB_SCHEMA, max_rows=10, timeout_seconds=5
        )
        source.list_tables()
    except Exception as exc:  # pragma: no cover - 取决于本机是否有 PostgreSQL
        pytest.skip(f"PostgreSQL unavailable: {exc}")

    cases = {
        "select '后制动片' like '%制动%' as m": True,
        "select '{\"a\":1}' as raw": '{"a":1}',
        "select ':name' as s": ":name",
        "select 5 % 2 as m": 1,
        "select '50%' as s": "50%",
        "select 1 as x -- :name 50%": 1,
    }
    try:
        for sql, expected in cases.items():
            result = source.query(sql, 10)
            assert result.rows[0][0] == expected, (sql, result.rows)
    finally:
        source.close()


def test_sql_errors_expose_code_and_retryable():
    from erpflow.data.types import SqlExecutionError

    validation = SqlValidationError(
        "bad", code="BIND_PARAM_UNSUPPORTED", retryable=False
    )
    assert validation.to_dict() == {
        "code": "BIND_PARAM_UNSUPPORTED",
        "retryable": False,
        "message": "bad",
    }
    execution = SqlExecutionError("boom")
    assert execution.code == "SQL_EXECUTION"
    assert execution.retryable is True


def test_run_readonly_sql_returns_structured_validation_error():
    """工具结果给 code/retryable，不在 prompt 里解释“要不要重试”。"""
    import asyncio
    import json
    from types import SimpleNamespace

    from erpflow.tools.data_tools import build_data_tools

    class _RejectingSource:
        def query(self, sql, max_rows=None):
            raise SqlValidationError(
                "no bind params", code="BIND_PARAM_UNSUPPORTED", retryable=False
            )

    tools = {
        tool.name: tool
        for tool in build_data_tools(_RejectingSource(), SimpleNamespace())
    }
    raw = asyncio.run(
        tools["run_readonly_sql"].ainvoke({"sql": "select :bad", "max_rows": 10})
    )
    payload = json.loads(raw)
    assert payload["error"] == {
        "code": "BIND_PARAM_UNSUPPORTED",
        "retryable": False,
        "message": "no bind params",
    }
