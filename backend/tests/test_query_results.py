"""Query-result handoff: store, delegation IDs, and writer-only report tools."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import yaml
from langchain.agents.middleware import ToolCallRequest
from langgraph.store.memory import InMemoryStore

from erpflow.data.results import QueryResultStore
from erpflow.data.types import QueryResult


def test_query_result_store_round_trip():
    store = QueryResultStore(store=InMemoryStore(), user_id="u", thread_id="t")
    result = QueryResult(
        sql="select month, amount from x",
        columns=["month", "amount"],
        rows=[["2026-01", 100], ["2026-02", 200]],
        row_count=2,
    )
    result_id = store.put(result, question="月度金额")
    assert result_id.startswith("qr_")

    page = store.get(result_id, offset=0, limit=1)
    assert page is not None
    assert page["columns"] == ["month", "amount"]
    assert page["rows"] == [["2026-01", 100]]
    assert page["next_offset"] == 1
    assert page["row_count"] == 2

    recent = store.list_recent(limit=5)
    assert recent[0]["result_id"] == result_id
    assert recent[0]["question"] == "月度金额"


def test_run_readonly_sql_returns_and_reads_result_id():
    from erpflow.tools.data_tools import build_data_tools

    class _Source:
        def query(self, sql, max_rows=None):
            return QueryResult(
                sql=sql, columns=["x"], rows=[[1]], row_count=1
            )

    tools = {
        tool.name: tool
        for tool in build_data_tools(_Source(), SimpleNamespace())
    }
    raw = asyncio.run(
        tools["run_readonly_sql"].ainvoke({"sql": "select 1 as x", "max_rows": 10})
    )
    payload = json.loads(raw)
    result_id = payload["result_id"]
    assert result_id.startswith("qr_")

    reread = asyncio.run(
        tools["get_query_result"].ainvoke({"result_id": result_id, "limit": 10})
    )
    page = json.loads(reread)
    assert page["rows"] == [[1]]
    assert page["sql"] == "select 1 as x"


def test_delegation_context_attaches_result_ids(monkeypatch):
    import erpflow.middlewares.delegation_context as module

    class _Store:
        def list_recent(self, limit=5):
            return [
                {
                    "result_id": "qr_demo",
                    "sql": "select 1",
                    "row_count": 1,
                    "truncated": False,
                    "created_at": "2026-12-09T00:00:00+00:00",
                }
            ]

    monkeypatch.setattr(module, "QueryResultStore", lambda: _Store())
    middleware = module.DelegationContextMiddleware()

    request = ToolCallRequest(
        tool_call={
            "name": "task",
            "args": {"description": "写报告", "subagent_type": "report-writer"},
            "id": "call-1",
        },
        tool=None,
        state={},
        runtime=None,
    )
    updated = middleware.wrap_tool_call(request, lambda req: req)
    description = updated.tool_call["args"]["description"]
    assert module.HEADER in description
    assert "qr_demo" in description

    # 非数据 Agent 不附带。
    order = ToolCallRequest(
        tool_call={
            "name": "task",
            "args": {"description": "创建订单", "subagent_type": "procurement-order"},
            "id": "call-2",
        },
        tool=None,
        state={},
        runtime=None,
    )
    unchanged = middleware.wrap_tool_call(order, lambda req: req)
    assert unchanged.tool_call["args"]["description"] == "创建订单"


def test_delegation_context_attaches_recent_conversation(monkeypatch):
    from langchain_core.messages import AIMessage, HumanMessage

    import erpflow.middlewares.delegation_context as module

    monkeypatch.setattr(module, "_block", lambda: "")
    middleware = module.DelegationContextMiddleware()
    request = ToolCallRequest(
        tool_call={
            "name": "task",
            "args": {"description": "那上个月呢？", "subagent_type": "sql-analyst"},
            "id": "call-conv",
        },
        tool=None,
        state={
            "messages": [
                HumanMessage(content="今年每月采购金额趋势"),
                AIMessage(content="已查询 1-10 月"),
                HumanMessage(content="那上个月呢？"),
            ]
        },
        runtime=None,
    )
    updated = middleware.wrap_tool_call(request, lambda req: req)
    description = updated.tool_call["args"]["description"]
    assert module.CONVERSATION_HEADER in description
    assert "今年每月采购金额趋势" in description
    assert "已查询 1-10 月" in description


def test_report_writer_has_no_raw_sql_or_schema_tools():
    from erpflow.prompts import get_prompt
    from erpflow.subagents.loader import load_subagent_configs

    config = next(
        item for item in load_subagent_configs() if item["name"] == "report-writer"
    )
    tools = set(config["tools"])
    assert "get_query_result" in tools
    assert "run_readonly_sql" not in tools
    assert "search_schema" not in tools
    assert "list_tables" not in tools
    assert "describe_table" not in tools

    prompt = get_prompt("subagents/report-writer")
    assert "query_data" in prompt
    assert "get_query_result" in prompt
    assert "run_readonly_sql" not in prompt


def test_schema_sql_and_semantic_catalog_are_in_sync():
    root = Path(__file__).resolve().parents[1]
    schema = (root / "erp_mock" / "schema.sql").read_text(encoding="utf-8")
    catalog = yaml.safe_load(
        (root / "packages/harness/erpflow/data/semantic/erp.yaml").read_text(
            encoding="utf-8"
        )
    )
    blocks = re.findall(
        r"CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\);",
        schema,
        re.S,
    )
    assert blocks, "schema.sql has no CREATE TABLE"

    assert {name for name, _ in blocks} == set(catalog["tables"])
    for name, body in blocks:
        columns = []
        for line in body.splitlines():
            line = line.strip().rstrip(",")
            match = re.match(r"^(\w+)\s+[A-Za-z]", line)
            if match and match.group(1).upper() not in {
                "PRIMARY",
                "FOREIGN",
                "CONSTRAINT",
                "UNIQUE",
                "CHECK",
            }:
                columns.append(match.group(1))
        semantic = catalog["tables"].get(name) or {}
        assert set(columns) == set(semantic.get("columns") or {}), name


def test_build_wires_query_data_agent_tool():
    import inspect

    import erpflow.agent.build as build

    source = inspect.getsource(build.create_main_agent)
    assert "build_query_data_tool(sql_spec)" in source
    assert 'report_spec.setdefault("tools", []).append(query_data_tool)' in source


def test_data_context_is_wired_only_into_sql_analyst():
    import inspect

    import erpflow.agent.build as build

    source = inspect.getsource(build.create_main_agent)
    assert "DataContextMiddleware(data_catalog, data_retriever)" in source
    # Main middleware list must not own schema/query retrieval.
    main_middlewares = source.split("middlewares = [", 1)[1].split("]", 1)[0]
    assert "DataContextMiddleware" not in main_middlewares
    assert "SqlContextMiddleware" not in main_middlewares


def test_query_data_agent_tool_returns_sql_analyst_answer():
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage

    from erpflow.tools.query_data import build_query_data_tool

    model = FakeMessagesListChatModel(
        responses=[AIMessage(content="SQL: select 1; result_id=qr_demo")]
    )
    tool = build_query_data_tool(
        {"model": model, "tools": [], "system_prompt": "data", "middleware": []}
    )
    answer = asyncio.run(tool.ainvoke({"question": "查一下"}))
    assert "qr_demo" in answer


def test_task_result_is_capped_and_preserves_links(monkeypatch):
    from langchain_core.messages import ToolMessage
    from langgraph.types import Command

    import erpflow.middlewares.delegation_context as module

    monkeypatch.setattr(module, "_block", lambda: "")
    middleware = module.DelegationContextMiddleware()
    request = ToolCallRequest(
        tool_call={
            "name": "task",
            "args": {"description": "写报告", "subagent_type": "report-writer"},
            "id": "call-long",
        },
        tool=None,
        state={},
        runtime=None,
    )
    long_text = ("很长的报告正文\n" * 1200) + "https://example.com/report.html"
    result = middleware.wrap_tool_call(
        request,
        lambda _: ToolMessage(
            content=long_text, tool_call_id="call-long", name="task"
        ),
    )
    assert len(result.content) < 6_500
    assert "系统截断" in result.content
    assert "https://example.com/report.html" in result.content

    command = middleware.wrap_tool_call(
        request,
        lambda _: Command(
            update={
                "messages": [
                    ToolMessage(
                        content=long_text,
                        tool_call_id="call-long",
                        name="task",
                    )
                ]
            }
        ),
    )
    assert len(command.update["messages"][0].content) < 6_500


def test_report_writer_filesystem_is_read_only(monkeypatch):
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage

    import erpflow.agent.build as build
    import erpflow.tools.mcp_client as mcp_client
    from erpflow.schema import ProcurementContext

    class _Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    model = _Model(responses=[AIMessage(content="hi")])
    monkeypatch.setattr(build, "get_llm", lambda *a, **k: model)
    monkeypatch.setattr(build, "get_memory_repository", lambda *a, **k: None)
    monkeypatch.setattr(build, "DATA_AGENT_ENABLED", False)
    monkeypatch.setattr(mcp_client, "load_mcp_tools_sync", lambda *a, **k: [])

    captured = {}
    real = build.create_deep_agent

    def spy(**kwargs):
        captured.update(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(build, "create_deep_agent", spy)
    build.create_main_agent(
        ProcurementContext(user_id="u"), enable_sandbox=False
    )
    writer = next(
        spec for spec in captured["subagents"] if spec["name"] == "report-writer"
    )
    fs = [
        item
        for item in writer.get("middleware", [])
        if type(item).__name__ == "FilesystemMiddleware"
    ][0]
    assert [tool.name for tool in fs.tools] == ["read_file"]
