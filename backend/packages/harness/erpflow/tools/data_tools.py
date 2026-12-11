"""DataAgent 工具：只读 schema 查询与 SQL 执行。

SQL/schema 工具只给 ``sql-analyst``；``report-writer`` 只通过
``get_query_result`` 读取已存结果，不直接写 SQL。
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from langchain_core.tools import BaseTool, tool

from ..data.results import QueryResultStore
from ..data.semantic import SemanticCatalog
from ..data.source import SqlSource
from ..data.types import SqlExecutionError, SqlValidationError
from ..log_utils import agent_logger


def _dumps(value: Any) -> str:
    """紧凑 JSON：工具结果会进入 LLM 上下文，不要 pretty-print。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _search_schema(retriever, catalog: SemanticCatalog, query: str, top_k: int):
    """优先 Qdrant；不可用/无结果时回退本地关键词匹配。"""
    if retriever is not None:
        try:
            search_cards = getattr(retriever, "search_cards", None)
            cards = (
                search_cards(query, top_k=top_k)
                if callable(search_cards)
                else retriever.search_schema(query, top_k)
            )
            if cards:
                return cards
        except Exception as exc:
            agent_logger.warning(f"Qdrant schema search failed, fallback to catalog: {exc}")
    return catalog.search(query, top_k)


def _search_examples(retriever, catalog: SemanticCatalog, query: str, top_k: int):
    if retriever is not None:
        try:
            examples = retriever.search_examples(query, top_k)
            if examples:
                return examples
        except Exception as exc:
            agent_logger.warning(f"Qdrant example search failed, fallback to catalog: {exc}")
    return catalog.search_examples(query, top_k)


def build_data_tools(
    source: SqlSource, catalog: SemanticCatalog, retriever=None
) -> list[BaseTool]:
    """绑定数据源、语义层和可选 Qdrant，构造 sql-analyst 的工具列表。"""

    @tool
    async def list_tables() -> str:
        """列出当前业务库中的表名及业务描述。"""
        try:
            names = await asyncio.to_thread(source.list_tables)
        except Exception as exc:
            agent_logger.warning(f"list_tables failed: {exc}")
            return _dumps({"error": f"读取表列表失败: {exc}"})

        tables = []
        for name in names:
            semantic = catalog.table(name) or {}
            tables.append(
                {"table": name, "description": semantic.get("description", "")}
            )
        return _dumps({"tables": tables})

    @tool
    async def describe_table(table: str) -> str:
        """查看一张表的字段、主键和外键；语义层中的业务描述会一并返回。"""
        try:
            description = await asyncio.to_thread(source.describe_table, table)
        except Exception as exc:
            agent_logger.warning(f"describe_table({table}) failed: {exc}")
            return _dumps({"error": f"读取表 {table} 失败: {exc}"})

        semantic = catalog.table(table) or {}
        semantic_columns = semantic.get("columns") or {}
        columns = []
        for column in description.columns:
            name = str(column.get("name"))
            columns.append(
                {
                    **column,
                    "description": (semantic_columns.get(name) or {}).get(
                        "description", ""
                    ),
                }
            )

        return _dumps(
            {
                "table": description.name,
                "description": semantic.get("description", ""),
                "columns": columns,
                "primary_key": description.primary_key,
                "foreign_keys": description.foreign_keys,
            }
        )

    @tool
    async def run_readonly_sql(sql: str, max_rows: int = 50) -> str:
        """执行一条只读 SQL（仅 SELECT/WITH），返回紧凑的列和行数据。

        只用于查询数据；不要用它做任何写操作。没有 LIMIT 时会自动限流。
        """
        try:
            result = await asyncio.to_thread(source.query, sql, max_rows)
        except (SqlValidationError, SqlExecutionError) as exc:
            # 结构化错误：code/retryable 直接给模型和调用方，不用在 prompt 里
            # 追加“不要重试”之类的说明。
            return _dumps({"error": exc.to_dict(), "sql": sql})
        except Exception as exc:
            agent_logger.warning(f"run_readonly_sql failed: {exc}")
            return _dumps(
                {
                    "error": {
                        "code": "SQL_EXECUTION",
                        "retryable": False,
                        "message": str(exc),
                    },
                    "sql": sql,
                }
            )
        result_id = await asyncio.to_thread(
            QueryResultStore().put, result, question=sql
        )
        payload = result.to_dict()
        payload["result_id"] = result_id
        return _dumps(payload)

    @tool
    async def get_query_result(
        result_id: str, offset: int = 0, limit: int = 50
    ) -> str:
        """按 result_id 读取前序查询结果；用于报告/图表复用已查数据。"""
        try:
            payload = await asyncio.to_thread(
                QueryResultStore().get, result_id, offset=offset, limit=limit
            )
        except Exception as exc:
            agent_logger.warning(f"get_query_result failed: {exc}")
            payload = None
        if payload is None:
            return _dumps(
                {
                    "error": {
                        "code": "RESULT_NOT_FOUND",
                        "retryable": False,
                        "message": f"查询结果 {result_id} 不存在或已过期",
                    }
                }
            )
        return _dumps(payload)

    @tool
    async def find_vehicle(query: str, model_year: int = 0) -> str:
        """按车型名称或车型编码模糊查找车型，返回 id / model_code / model_name / 年款。

        用户说「骑士150」「骑士 150」「M-150A」时先用本工具确认车型；
        不要直接用 model_name = '骑士150' 精确匹配。
        """
        term = " ".join((query or "").split())
        if not term:
            return _dumps({"error": "请提供车型名称或编码"})
        escaped = term.replace("'", "''")
        compact = escaped.replace(" ", "")
        year_clause = f" AND model_year = {int(model_year)}" if int(model_year) > 0 else ""
        sql = (
            "SELECT id, model_code, model_name, model_year, variant, status "
            "FROM vehicles "
            "WHERE (replace(lower(model_name), ' ', '') LIKE "
            f"'%{compact.lower()}%' OR lower(model_code) LIKE '%{escaped.lower()}%')"
            f"{year_clause} "
            "ORDER BY model_year DESC, model_code "
            "LIMIT 20"
        )
        try:
            result = await asyncio.to_thread(source.query, sql)
        except Exception as exc:
            agent_logger.warning(f"find_vehicle({term}) failed: {exc}")
            return _dumps({"error": f"车型查询失败: {exc}"})
        rows = [
            dict(zip(result.columns, row, strict=True))
            for row in result.rows
        ]
        return _dumps({"query": term, "vehicles": rows, "count": len(rows)})

    @tool
    async def search_schema(query: str, top_k: int = 5) -> str:
        """按自然语言问题检索相关的表、字段、指标、join 和枚举。"""
        cards = await asyncio.to_thread(
            _search_schema, retriever, catalog, query, top_k
        )
        return _dumps({"query": query, "cards": cards})

    @tool
    async def search_sql_examples(query: str, top_k: int = 3) -> str:
        """检索相似问题的参考 SQL。"""
        examples = await asyncio.to_thread(
            _search_examples, retriever, catalog, query, top_k
        )
        return _dumps({"query": query, "examples": examples})

    return [
        list_tables,
        describe_table,
        find_vehicle,
        run_readonly_sql,
        get_query_result,
        search_schema,
        search_sql_examples,
    ]


__all__ = ["build_data_tools"]