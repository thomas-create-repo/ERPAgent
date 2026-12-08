"""Budget guards for the main agent's per-call scaffolding.

The main agent used to ship ~28k characters of system prompt + tool schemas on
every call.  These tests fail if that regrows through prompt edits or by
re-adding unnecessary filesystem/chart tools to the main allowlist.
"""
from __future__ import annotations

import json
from typing import ClassVar

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage

from erpflow.config import SKILLS_DIR
from erpflow.prompts import get_prompt
from erpflow.skills import SkillCatalog


def test_static_prompt_budget():
    assert len(get_prompt("agent/main")) < 700
    assert len(get_prompt("agent/tooling")) < 300
    assert len(SkillCatalog(SKILLS_DIR).index()) < 1_200


def test_main_agent_actual_request_budget(monkeypatch):
    class RecordingModel(FakeMessagesListChatModel):
        captured_messages: ClassVar[list] = []
        captured_tools: ClassVar[list] = []

        def bind_tools(self, tools, **kwargs):
            type(self).captured_tools = list(tools)
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            type(self).captured_messages = list(messages)
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    model = RecordingModel(responses=[AIMessage(content="你好")])
    import erpflow.agent.build as build

    monkeypatch.setattr(build, "get_llm", lambda *a, **k: model)
    import erpflow.tools.mcp_client as mcp_client

    monkeypatch.setattr(mcp_client, "load_mcp_tools_sync", lambda *a, **k: [])
    monkeypatch.setattr(build, "DATA_AGENT_ENABLED", False)
    monkeypatch.setattr(build, "get_memory_repository", lambda *a, **k: None)
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    from erpflow.schema import ProcurementContext

    agent = build.create_main_agent(
        ProcurementContext(user_id="budget-user", username="预算测试"),
        enable_sandbox=False,
    )
    agent.invoke(
        {"messages": [HumanMessage(content="hi")]},
        config={"configurable": {"thread_id": "prompt-budget"}},
    )

    tools = RecordingModel.captured_tools
    names = {tool.name for tool in tools}
    schema_chars = sum(
        len(getattr(tool, "description", "") or "")
        + len(json.dumps(getattr(tool, "args", {}) or {}, ensure_ascii=False))
        + len(getattr(tool, "name", "") or "")
        for tool in tools
    )

    system = next(
        message
        for message in RecordingModel.captured_messages
        if type(message).__name__ == "SystemMessage"
    )
    content = system.content
    if isinstance(content, list):
        content = "\n".join(
            str(block.get("text", "")) for block in content if isinstance(block, dict)
        )

    assert len(content) < 2_500
    assert schema_chars < 10_000
    assert "generate_chart" not in names
    assert "execute" not in names
    assert "write_file" not in names
    assert "read_file" in names
    assert "Harness Engineering" not in content
    assert "{user_id}" not in content
    assert "子Agent委派上下文协议" not in content
    write_todos = next(tool for tool in tools if tool.name == "write_todos")
    assert len(write_todos.description) < 100
