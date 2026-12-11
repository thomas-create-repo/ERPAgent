"""召回→精排流水线测试。

覆盖 data/rerank.py 的全部公开函数与边界：
- 表名提取 / 得分汇总
- 动态阈值（常见场景 + 边界）
- join 展开
- filter_cards 端到端
- rerank 端到端（与 SemanticCatalog 集成）
"""
from __future__ import annotations

import pytest

from erpflow.data.rerank import (
    _dynamic_threshold,
    _expand_joins,
    _score_by_table,
    _table_names_from_cards,
    filter_cards,
    rerank,
)
from erpflow.data.semantic import SemanticCatalog


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _make_cards(*specs):
    """快速构造测试用卡片列表。"""
    cards = []
    for spec in specs:
        card = {"kind": "column", "text": spec.get("text", "")}
        if "table" in spec:
            card["table"] = spec["table"]
        if "tables" in spec:
            card["tables"] = spec["tables"]
        if "kind" in spec:
            card["kind"] = spec["kind"]
        if "name" in spec:
            card["name"] = spec["name"]
        if "column" in spec:
            card["column"] = spec["column"]
        cards.append(card)
    return cards


@pytest.fixture(scope="module")
def catalog() -> SemanticCatalog:
    return SemanticCatalog.load()


# ===================================================================
# _table_names_from_cards
# ===================================================================
class TestTableNamesFromCards:
    def test_empty(self):
        assert _table_names_from_cards([]) == []

    def test_single_table(self):
        cards = _make_cards(
            {"table": "a", "column": "x"},
            {"table": "a", "column": "y"},
        )
        assert _table_names_from_cards(cards) == ["a"]

    def test_multiple_tables_preserve_order(self):
        cards = _make_cards(
            {"table": "b", "column": "x"},
            {"table": "a", "column": "y"},
            {"table": "b", "column": "z"},
        )
        assert _table_names_from_cards(cards) == ["b", "a"]

    def test_tables_field_on_metrics(self):
        cards = _make_cards(
            {"kind": "metric", "tables": ["orders", "order_items"]},
            {"table": "orders", "column": "id"},
        )
        assert _table_names_from_cards(cards) == ["orders", "order_items"]


# ===================================================================
# _score_by_table
# ===================================================================
class TestScoreByTable:
    def test_empty(self, catalog):
        assert _score_by_table(catalog, "", []) == {}

    def test_accumulates(self, catalog):
        cards = _make_cards(
            {"table": "a", "column": "x", "text": "a.x: 测试列 (int)"},
            {"table": "a", "column": "y", "text": "a.y: 测试列2 (int)"},
            {"table": "b", "column": "z", "text": "b.z: 测试列3 (int)"},
        )
        result = _score_by_table(catalog, "测试列", cards)
        assert result["a"] >= 2
        assert result["b"] >= 1

    def test_metric_contributes_to_all_tables(self, catalog):
        cards = _make_cards(
            {"kind": "metric", "tables": ["a", "b"], "text": "指标 test: 描述; 口径 SELECT 1"},
        )
        result = _score_by_table(catalog, "test", cards)
        assert result["a"] >= 1
        assert result["b"] >= 1


# ===================================================================
# _dynamic_threshold
# ===================================================================
class TestDynamicThreshold:
    def test_under_target_no_filtering(self):
        """表数 ≤ target_tables 时原样返回。"""
        result = _dynamic_threshold(
            ["a", "b"], {"a": 5, "b": 3}, target_tables=4
        )
        assert result == ["a", "b"]

    def test_equal_to_target(self):
        result = _dynamic_threshold(
            ["a", "b", "c", "d"], {"a": 5, "b": 3, "c": 2, "d": 1}, target_tables=4
        )
        assert result == ["a", "b", "c", "d"]

    def test_raises_threshold_to_meet_target(self):
        """10 张表得分分散，阈值递减应收到 ≤ 4 张。"""
        names = ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j"]
        scores = {name: idx for idx, name in enumerate(reversed(names), 1)}
        # scores: j=1, i=2, h=3, g=4, f=5, e=6, d=7, c=8, b=9, a=10
        result = _dynamic_threshold(names, scores, target_tables=4, base_threshold=1)
        assert 1 <= len(result) <= 4
        # 得分最高的前几张表应该保留
        for name in result:
            assert scores.get(name, 0) >= 3  # 阈值至少收到 3

    def test_never_returns_zero(self):
        """极端情况：阈值太高收到 0 张时必须回退到 top target_tables。"""
        names = ["a", "b", "c"]
        scores = {"a": 1, "b": 1, "c": 1}
        result = _dynamic_threshold(names, scores, target_tables=2, base_threshold=20)
        assert len(result) == 2

    def test_empty_input(self):
        assert _dynamic_threshold([], {}, target_tables=4) == []

    def test_single_table_always_kept(self):
        result = _dynamic_threshold(["a"], {"a": 1}, target_tables=4)
        assert result == ["a"]


# ===================================================================
# _expand_joins
# ===================================================================
class TestExpandJoins:
    def test_no_joins(self):
        assert _expand_joins(["a", "b"], []) == ["a", "b"]

    def test_left_join_expands(self):
        joins = [{"left": "a.id", "right": "c.a_id", "description": "a → c"}]
        result = _expand_joins(["a"], joins)
        assert set(result) == {"a", "c"}

    def test_right_join_expands(self):
        joins = [{"left": "b.id", "right": "a.b_id", "description": "b → a"}]
        result = _expand_joins(["a"], joins)
        assert set(result) == {"a", "b"}

    def test_preserves_original_order(self):
        joins = [
            {"left": "a.id", "right": "c.a_id"},
            {"left": "b.id", "right": "d.b_id"},
        ]
        result = _expand_joins(["a", "b"], joins)
        assert result[:2] == ["a", "b"]
        assert set(result[2:]) == {"c", "d"}


# ===================================================================
# filter_cards (集成)
# ===================================================================
class TestFilterCards:
    def test_few_tables_passthrough(self, catalog):
        """表数 ≤ target 时不过滤。"""
        query = "采购金额"
        cards = catalog.search(query, top_k=5)
        result = filter_cards(catalog, query, cards, target_tables=4)
        assert len(result["tables"]) >= 1
        # columns 应该都属于选中的表
        selected = set(result["tables"])
        for col in result["columns"]:
            assert col["table"] in selected

    def test_many_tables_filtered(self, catalog):
        """空查询返回全表时，应被过滤到 ≤ 4 张。"""
        cards = catalog.search("", top_k=30)
        assert len(cards) > 10  # 空查询返回所有卡片
        result = filter_cards(catalog, "", cards, target_tables=4)
        assert len(result["tables"]) <= 4

    def test_columns_match_selected_tables(self, catalog):
        query = "库存预警"
        cards = catalog.search(query, top_k=10)
        result = filter_cards(catalog, query, cards, target_tables=4)
        selected = set(result["tables"])
        for col in result["columns"]:
            assert col["table"] in selected, f"{col['table']} not in {selected}"

    def test_joins_are_relevant(self, catalog):
        query = "库存预警"
        cards = catalog.search(query, top_k=10)
        result = filter_cards(catalog, query, cards, target_tables=4)
        selected = set(result["tables"])
        for join in result["joins"]:
            left_table = str(join.get("left", "")).split(".")[0]
            right_table = str(join.get("right", "")).split(".")[0]
            assert left_table in selected or right_table in selected, (
                f"join {left_table}↔{right_table} irrelevant to {selected}"
            )

    def test_metrics_filtered_to_selected_tables(self, catalog):
        query = "采购金额"
        cards = catalog.search(query, top_k=10)
        result = filter_cards(catalog, query, cards, target_tables=4)
        selected = set(result["tables"])
        for metric in result["metrics"]:
            metric_tables = set(metric.get("tables") or [])
            assert metric_tables & selected, (
                f"metric tables {metric_tables} disjoint from {selected}"
            )

    def test_enums_always_present(self, catalog):
        result = filter_cards(catalog, "", [], target_tables=4)
        assert isinstance(result["enums"], dict)
        assert result["enums"] == catalog.enums

    def test_output_is_json_serializable(self, catalog):
        import json

        query = "订单状态统计"
        cards = catalog.search(query)
        result = filter_cards(catalog, query, cards)
        json.dumps(result, default=str)  # 不应抛异常


# ===================================================================
# rerank (端到端)
# ===================================================================
class TestRerank:
    def test_returns_filtered_structure(self, catalog):
        result = rerank(catalog, "供应商评价")
        assert "tables" in result
        assert "columns" in result
        assert "metrics" in result
        assert "joins" in result
        assert "enums" in result

    def test_tables_within_target(self, catalog):
        for query in ("采购金额", "库存", "供应商", "订单"):
            result = rerank(catalog, query, target_tables=4)
            assert 1 <= len(result["tables"]) <= 4, (
                f"query={query!r} got {len(result['tables'])} tables {result['tables']}"
            )

    def test_rerank_results_subset_of_catalog(self, catalog):
        """精排结果不应产生幻觉表/列。"""
        all_tables = set(catalog.tables)
        for query in ("采购金额趋势", "库存预警"):
            result = rerank(catalog, query, target_tables=4)
            for table_name in result["tables"]:
                assert table_name in all_tables, f"hallucinated table {table_name}"
            for col in result["columns"]:
                assert col["table"] in all_tables
                assert col["column"] in (catalog.tables.get(col["table"], {}).get("columns") or {}), (
                    f"hallucinated column {col['table']}.{col['column']}"
                )

    def test_relevant_tables_appear(self, catalog):
        """确认典型查询能命中预期表。"""
        result = rerank(catalog, "库存预警", target_tables=4)
        tables = set(result["tables"])
        assert tables & {"inventory", "parts", "stock_movements"}

        result2 = rerank(catalog, "采购订单金额", target_tables=4)
        tables2 = set(result2["tables"])
        assert tables2 & {"purchase_orders", "purchase_order_items", "suppliers"}

    def test_same_query_stable(self, catalog):
        """同一查询多次调用结果一致。"""
        first = rerank(catalog, "供应商评估")
        second = rerank(catalog, "供应商评估")
        assert first["tables"] == second["tables"]


# ===================================================================
# schema / semantic 一致性
# ===================================================================
class TestSchemaConsistency:
    """精排输出的列名必须与 erp.yaml 的 schema 一致。"""

    def test_column_names_match_schema(self, catalog):

        query = "库存预警"
        result = rerank(catalog, query, target_tables=4)
        for col in result["columns"]:
            table_name = col["table"]
            column_name = col["column"]
            table_def = catalog.tables.get(table_name)
            assert table_def is not None, f"Table {table_name} not in semantic catalog"
            columns_def = table_def.get("columns") or {}
            assert column_name in columns_def, (
                f"Column {table_name}.{column_name} not in {list(columns_def)}"
            )
            # 类型也应在 schema 定义中
            col_def = columns_def[column_name]
            assert "type" in col_def, f"Column {table_name}.{column_name} missing type"