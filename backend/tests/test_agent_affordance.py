"""Affordance 回归：默认不产出图表/报告，且每轮只算一次上下文。

这些测试保护三条设计约束，防止再次退回到“模型顺手画图 / 反复重扫”：
1. 提示词与技能把图表、报告限定为“用户本轮明确要求”；
2. 图表/报告偏好只影响样式，不表示要出图；
3. skill 目录 / SQL 语义层上下文在一个 turn 内只计算一次。
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from erpflow.data.middleware import SqlContextMiddleware
from erpflow.prompts import get_prompt
from erpflow.skills import SLOT, ProgressiveSkillsMiddleware, SkillCatalog

# ---------------------------------------------------------------- 提示词

def test_main_prompt_is_a_thin_routing_contract():
    main = get_prompt("agent/main")

    # 身份废话、用户信息、强制 Harness 流程、Markdown 手册都不再进主 prompt。
    assert "Harness Engineering" not in main
    assert "{user_id}" not in main
    assert "{username}" not in main
    assert "Markdown 输出规范" not in main
    assert "必须严格遵守" not in main

    # 只保留路由与交付契约。
    assert "sql-analyst" in main
    assert "procurement-order" in main
    assert "report-writer" in main
    assert "只做用户本轮要求的事" in main
    assert len(main) < 700


def test_tooling_prompt_only_keeps_cross_agent_routing():
    tooling = get_prompt("agent/tooling")
    assert "sql-analyst" in tooling
    assert "report-writer" in tooling
    # 画图归 sql-analyst，主 Agent 不再直接持有 generate_chart。
    assert "画图" in tooling
    assert "generate_chart" not in tooling
    assert len(tooling) < 300


def test_chart_tool_description_requires_explicit_request():
    from erpflow.tools.chart_generator import generate_chart

    description = generate_chart.description
    assert "仅在用户本轮明确要求图表时调用" in description
    assert "不要主动画图" in description
    # 26 种类型不再逐条塞进 schema（改为指向技能资源），避免每轮占上下文。
    assert "立式柱状图" not in description


# ---------------------------------------------------------------- 技能

CHART_SKILLS = (
    "procurement-analysis",
    "price-comparison",
    "report-generator",
    "supplier-analysis",
)


@pytest.mark.parametrize("name", CHART_SKILLS)
def test_procurement_skills_never_make_chart_mandatory(name):
    from erpflow.config import SKILLS_DIR

    text = (Path(SKILLS_DIR) / "procurement" / name / "SKILL.md").read_text(
        encoding="utf-8"
    )
    # 不允许出现“无条件调用 generate_chart”的指令。
    assert "使用 generate_chart 生成" not in text
    assert "调用 `generate_chart` 生成图表" not in text


def test_procurement_analysis_routes_to_sql_analyst_not_chart():
    from erpflow.config import SKILLS_DIR

    text = (
        Path(SKILLS_DIR) / "procurement" / "procurement-analysis" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "sql-analyst" in text
    assert "仅在本轮被明确要求时" in text


# ---------------------------------------------------------------- 子 Agent

def test_report_writer_registered_for_long_form_work():
    from erpflow.data import get_data_source, get_semantic_catalog
    from erpflow.subagents.loader import load_subagent_configs, resolve_subagent_tools
    from erpflow.tools.chart_generator import generate_chart
    from erpflow.tools.data_tools import build_data_tools
    from erpflow.tools.document_generator import generate_document

    tools = build_data_tools(get_data_source(), get_semantic_catalog()) + [
        generate_chart,
        generate_document,
    ]
    specs = resolve_subagent_tools(load_subagent_configs(), tools)
    writer = next(s for s in specs if s["name"] == "report-writer")

    names = {tool.name for tool in writer["tools"]}
    assert "get_query_result" in names
    assert "generate_document" in names
    # 报告 Agent 可以按需画图，但不直接写 SQL、不查 schema、不写订单。
    assert "generate_chart" in names
    assert "run_readonly_sql" not in names
    assert "search_schema" not in names
    assert "describe_table" not in names
    assert not any(name.startswith("order_") for name in names)
    # 长文写作需要完整模型，不固定成 non_thinking。
    assert "model" not in writer


def test_report_writer_prompt_is_long_form_oriented():
    assert "多步调研" in get_prompt("subagents/report-writer")
    assert "长文写作" in get_prompt("subagents/report-writer")


# ---------------------------------------------------------------- turn 级缓存

class _FakeRequest:
    def __init__(self, messages, system_message=None):
        self.messages = messages
        self.system_message = system_message
        self.state = {}
        self.overridden = None

    def override(self, **kwargs):
        clone = _FakeRequest(self.messages, kwargs.get("system_message"))
        clone.overridden = kwargs
        return clone


class _CountingCatalog(SkillCatalog):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls = 0

    def index(self):
        self.calls += 1
        return "CATALOG"


def test_skill_catalog_is_computed_once_per_turn():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        (root / "demo").mkdir()
        (root / "demo" / "SKILL.md").write_text(
            "---\nname: demo\ndescription: demo skill\n---\nbody", encoding="utf-8"
        )
        catalog = _CountingCatalog(root)
        middleware = ProgressiveSkillsMiddleware(catalog)

        turn = [_FakeRequest([HumanMessage(content="第一个问题")])][0]
        middleware.refresh(turn)
        middleware.refresh(turn)  # 同一轮里的第二次模型调用
        assert catalog.calls == 1

        # 新的一轮（人类消息变化）必须重算。
        next_turn = _FakeRequest(
            [
                HumanMessage(content="第一个问题"),
                HumanMessage(content="第二个问题"),
            ]
        )
        middleware.refresh(next_turn)
        assert catalog.calls == 2


def test_skill_middleware_fills_slot_regardless_of_cache():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        (root / "demo").mkdir()
        (root / "demo" / "SKILL.md").write_text(
            "---\nname: demo\ndescription: demo skill\n---\nbody", encoding="utf-8"
        )
        catalog = _CountingCatalog(root)
        middleware = ProgressiveSkillsMiddleware(catalog)
        from langchain_core.messages import SystemMessage

        request = _FakeRequest(
            [HumanMessage(content="hi")],
            system_message=SystemMessage(content="HEAD " + SLOT),
        )
        first = middleware.refresh(request).system_message.text
        second = middleware.refresh(request).system_message.text
        assert "CATALOG" in first
        assert first == second
        assert catalog.calls == 1


class _CountingSemantic:
    def __init__(self):
        self.calls = 0

    def render(self, query, max_chars=6000, cards=None, examples=None):
        self.calls += 1
        return f"<!-- SQL_CONTEXT -->\nquery={query}"


def test_sql_context_is_computed_once_per_turn():
    catalog = _CountingSemantic()
    middleware = SqlContextMiddleware(catalog)  # type: ignore[arg-type]

    request = _FakeRequest([HumanMessage(content="查一下库存预警")])
    middleware._inject(request)
    middleware._inject(request)
    assert catalog.calls == 1

    other = _FakeRequest([HumanMessage(content="查一下供应商信用")])
    middleware._inject(other)
    assert catalog.calls == 2


def test_sql_context_cache_is_keyed_by_question_not_globally():
    catalog = _CountingSemantic()
    middleware = SqlContextMiddleware(catalog)  # type: ignore[arg-type]
    a = middleware._inject(_FakeRequest([HumanMessage(content="问题A")]))
    b = middleware._inject(_FakeRequest([HumanMessage(content="问题B")]))
    assert "问题A" in a.system_message.text
    assert "问题B" in b.system_message.text


def test_data_context_injects_time_glossary_and_reranked_schema():
    from erpflow.data.query import CONVERSATION_HEADER
    from erpflow.data.semantic import SemanticCatalog

    catalog = SemanticCatalog.load()
    task = (
        "那核心供应商上个月呢？\n\n"
        f"{CONVERSATION_HEADER}\n"
        "用户: 今年每月采购金额趋势\n"
        "用户: 那核心供应商上个月呢？"
    )
    middleware = SqlContextMiddleware(catalog)
    updated = middleware._inject(
        _FakeRequest([HumanMessage(content=task)])
    )
    text = updated.system_message.text

    assert "## 查询理解" in text
    assert "2026-" in text  # 注入明确时间范围，而不是让模型猜 current_date
    assert "核心供应商" in text
    assert "### 选中表" in text
    assert "### 表清单" not in text  # 不再 dump 全部 19 张表


# ---------------------------------------------------------------- 自导出

def test_chart_and_document_tools_do_not_require_a_second_download_hop():
    from erpflow.tools import chart_generator, document_generator

    assert hasattr(chart_generator, "_try_export")
    assert hasattr(document_generator, "_try_export")


def test_write_todos_tool_matches_the_prompt_contract():
    """主提示词要求 write_todos，装配层就必须真的提供它。

    deepagents 只在匹配到 harness profile 时才装 TodoListMiddleware；本项目用
    自定义 DeepSeek 模型，不显式加就会“提示词里有个不存在的工具”，
    同时 HarnessPhaseMiddleware 的 plan/phase 永远拿不到 todos。
    """
    import inspect

    from langchain.agents.middleware import TodoListMiddleware

    from erpflow.agent import build as build_module

    assert [tool.name for tool in TodoListMiddleware().tools] == ["write_todos"]
    assert "TodoListMiddleware" in inspect.getsource(build_module.create_main_agent)
    # 规划是可选的，不再写进主 prompt 强制模型执行。
    assert "write_todos" not in get_prompt("agent/main")


# ---------------------------------------------------------------- 子 Agent 硬上限

def test_subagent_runtime_limits_are_hard_stops():
    """子 Agent 必须有 exit_behavior='end' 的硬上限。

    主 Agent 的 ToolCallLimit/ModelCallLimit 不会传进子 Agent；没有这层，
    一次 SQL 错误会在 sql-analyst 内部放大成几十次工具调用。
    """
    from langchain.agents.middleware import (
        ModelCallLimitMiddleware,
        ToolCallLimitMiddleware,
    )

    from erpflow.agent.build import _apply_subagent_limits

    expected = {"sql-analyst": (10, 12), "report-writer": (16, 20)}
    for name, (tool_limit, model_limit) in expected.items():
        spec = {"name": name}
        assert _apply_subagent_limits(spec) is True
        middleware = spec["middleware"]
        tool_limits = [
            item for item in middleware if isinstance(item, ToolCallLimitMiddleware)
        ]
        model_limits = [
            item for item in middleware if isinstance(item, ModelCallLimitMiddleware)
        ]
        assert tool_limits[0].run_limit == tool_limit
        assert tool_limits[0].exit_behavior == "end"
        assert model_limits[0].run_limit == model_limit
        assert model_limits[0].exit_behavior == "end"

    assert _apply_subagent_limits({"name": "other"}) is False


def test_sql_analyst_prompt_does_not_duplicate_runtime_limits():
    """重试次数和 LIMIT 由代码控制，不再写进提示词。"""
    prompt = get_prompt("subagents/sql-analyst")
    assert "最多重试 2 次" not in prompt
    assert "没有聚合的明细查询要加" not in prompt


# ---------------------------------------------------------------- final format

def _format_request(messages):
    from dataclasses import dataclass

    from langchain_core.messages import SystemMessage

    @dataclass
    class _Request:
        state: dict
        system_message: SystemMessage

    return _Request(state={"messages": messages}, system_message=SystemMessage(content="BASE"))


def test_final_format_only_injected_after_tool_result():
    from langchain_core.messages import HumanMessage, ToolMessage

    from erpflow.middlewares.final_format import FINAL_FORMAT, FinalFormatMiddleware

    middleware = FinalFormatMiddleware()
    human = _format_request([HumanMessage(content="hi")])
    assert middleware.wrap_model_call(human, lambda request: request).system_message.text == "BASE"

    tool = _format_request([ToolMessage(content="rows", tool_call_id="call-1")])
    injected = middleware.wrap_model_call(tool, lambda request: request)
    assert FINAL_FORMAT in injected.system_message.text

    # 同一轮多次模型调用不能重复堆叠。
    again = middleware.wrap_model_call(injected, lambda request: request)
    assert again.system_message.text.count(FINAL_FORMAT) == 1


def test_main_tool_selector_excludes_chart_and_shell_tools():
    from types import SimpleNamespace

    from erpflow.agent.build import _select_main_tools

    names = [
        "generate_chart",
        "generate_document",
        "read_file",
        "execute",
        "write_file",
        "web_fetch",
        "bing_search",
        "read_skill",
    ]
    selected = {
        tool.name
        for tool in _select_main_tools([SimpleNamespace(name=name) for name in names])
    }
    assert "generate_chart" not in selected
    assert "execute" not in selected
    assert "write_file" not in selected
    assert {"generate_document", "web_fetch", "bing_search", "read_skill"} <= selected


def test_sql_analyst_owns_the_chart_tool():
    """画图归数据 Agent：数据在它手里，不需要再传给另一个子 Agent。"""
    from erpflow.data import get_data_source, get_semantic_catalog
    from erpflow.subagents.loader import load_subagent_configs, resolve_subagent_tools
    from erpflow.tools.chart_generator import generate_chart
    from erpflow.tools.data_tools import build_data_tools

    tools = build_data_tools(get_data_source(), get_semantic_catalog()) + [generate_chart]
    specs = resolve_subagent_tools(load_subagent_configs(), tools)
    sql = next(spec for spec in specs if spec["name"] == "sql-analyst")
    assert "generate_chart" in {tool.name for tool in sql["tools"]}
