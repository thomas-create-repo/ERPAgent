"""偏好仓储 / 中间件 / 工具的测试。

仓储用例需要 PostgreSQL（docker compose 里的 ERP_pg），连不上就跳过；
其余用例不依赖数据库。
"""
from __future__ import annotations

import pytest
from langchain_core.messages import SystemMessage

from erpflow.memory.config import MemoryConfig
from erpflow.memory.preferences import PREFERENCES_SLOT, build_preferences_block
from erpflow.memory.repository import MemoryRepository
from erpflow.middlewares.preference import PreferenceMiddleware

USER = "test-preferences-user"


# ---------------------------------------------------------------- repository

@pytest.fixture(scope="module")
def repo():
    try:
        candidate = MemoryRepository(MemoryConfig())
        candidate.stats(USER)  # 触发建表；连不上会抛异常
    except Exception as exc:  # pragma: no cover - 环境相关
        pytest.skip(f"PostgreSQL unavailable: {exc}")
    yield candidate
    candidate.close()


@pytest.fixture(autouse=True)
def _clean(repo):
    for row in repo.list_preferences(USER, limit=500):
        repo.delete_preference(USER, int(row["id"]))
    yield


def test_set_and_get_preference(repo):
    preference_id = repo.set_preference(USER, "report", "output_format", "html")
    assert preference_id
    assert repo.get_preference(USER, "report", "output_format") == "html"


def test_set_preference_upserts_same_scope_and_key(repo):
    first = repo.set_preference(USER, "report", "output_format", "html")
    second = repo.set_preference(USER, "report", "output_format", "docx")
    assert first == second
    assert len(repo.list_preferences(USER)) == 1
    assert repo.get_preference(USER, "report", "output_format") == "docx"


def test_scope_and_key_are_normalized(repo):
    repo.set_preference(USER, "  Report ", "  Output_Format ", "  html  ")
    assert repo.get_preference(USER, "report", "output_format") == "html"


def test_same_key_in_different_scopes_are_independent(repo):
    repo.set_preference(USER, "report", "output_format", "html")
    repo.set_preference(USER, "chart", "output_format", "png")
    assert repo.get_preference(USER, "report", "output_format") == "html"
    assert repo.get_preference(USER, "chart", "output_format") == "png"


def test_empty_key_or_value_is_rejected(repo):
    assert repo.set_preference(USER, "report", "", "html") is None
    assert repo.set_preference(USER, "report", "output_format", "   ") is None
    assert repo.list_preferences(USER) == []


def test_list_preferences_filters_by_scope(repo):
    repo.set_preference(USER, "report", "output_format", "html")
    repo.set_preference(USER, "chart", "data_labels", "inline")
    scoped = repo.list_preferences(USER, scope="report")
    assert [row["key"] for row in scoped] == ["output_format"]


def test_update_and_delete_preference(repo):
    preference_id = repo.set_preference(USER, "report", "output_format", "html")
    assert repo.update_preference(USER, preference_id, value="docx") is True
    assert repo.get_preference(USER, "report", "output_format") == "docx"
    assert repo.delete_preference(USER, preference_id) is True
    assert repo.get_preference(USER, "report", "output_format") is None
    assert repo.delete_preference(USER, preference_id) is False


def test_stats_counts_preferences(repo):
    repo.set_preference(USER, "report", "output_format", "html")
    assert repo.stats(USER) == {"preferences": 1}


def test_preferences_of_other_users_are_isolated(repo):
    repo.set_preference(USER, "report", "output_format", "html")
    assert repo.get_preference("someone-else", "report", "output_format") is None
    assert repo.list_preferences("someone-else") == []


def test_block_built_from_repository(repo):
    repo.set_preference(USER, "report", "output_format", "html")
    repo.set_preference(USER, "chart", "data_labels", "inline")
    report_only = build_preferences_block(repo, USER, scopes=("report",))
    assert "[报告] output_format = html" in report_only
    assert "data_labels" not in report_only


# ---------------------------------------------------------------- middleware


class _Request:
    def __init__(self, text: str):
        self.system_message = SystemMessage(content=text)
        self.messages: list = []

    def override(self, **kwargs):
        return _Request(kwargs["system_message"].text)


def test_middleware_replaces_preference_slot(repo):
    repo.set_preference(USER, "report", "output_format", "html")
    middleware = PreferenceMiddleware(repo, USER)
    request = _Request(f"系统提示\n{PREFERENCES_SLOT}\n正文")
    refreshed = middleware._refresh(request)
    assert "output_format = html" in refreshed.system_message.text
    assert PREFERENCES_SLOT not in refreshed.system_message.text


def test_middleware_reports_empty_state(repo):
    middleware = PreferenceMiddleware(repo, USER)
    refreshed = middleware._refresh(_Request(PREFERENCES_SLOT))
    assert refreshed.system_message.text.strip() == "（无）"


def test_middleware_appends_block_when_slot_missing(repo):
    repo.set_preference(USER, "report", "output_format", "html")
    middleware = PreferenceMiddleware(repo, USER)
    refreshed = middleware._refresh(_Request("系统提示"))
    assert "output_format = html" in refreshed.system_message.text


def test_middleware_is_noop_without_repository():
    middleware = PreferenceMiddleware(None, USER)
    request = _Request(f"{PREFERENCES_SLOT}")
    assert middleware._refresh(request) is request

# ---------------------------------------------------------------- tools


@pytest.fixture
def bound_tools(repo, monkeypatch):
    from erpflow.memory import tools as memory_tools
    from erpflow.runtime_context import bind_runtime, reset_runtime

    monkeypatch.setattr(memory_tools, "_repo", lambda: repo)
    tokens = bind_runtime(USER, None)
    yield memory_tools
    reset_runtime(tokens)


def test_set_preference_tool_writes(bound_tools, repo):
    result = bound_tools.set_preference.invoke(
        {"scope": "report", "key": "output_format", "value": "html"}
    )
    assert "output_format = html" in result
    assert repo.get_preference(USER, "report", "output_format") == "html"


def test_set_preference_tool_rejects_unknown_scope(bound_tools, repo):
    result = bound_tools.set_preference.invoke(
        {"scope": "invoice", "key": "x", "value": "y"}
    )
    assert "scope" in result
    assert repo.list_preferences(USER) == []


def test_manage_preference_search_update_delete(bound_tools, repo):
    bound_tools.set_preference.invoke(
        {"scope": "report", "key": "output_format", "value": "html"}
    )
    found = bound_tools.manage_preference.invoke({"action": "search"})
    assert "output_format = html" in found

    preference_id = repo.list_preferences(USER)[0]["id"]
    updated = bound_tools.manage_preference.invoke(
        {"action": "update", "preference_id": preference_id, "value": "docx"}
    )
    assert updated == "已更新。"
    assert repo.get_preference(USER, "report", "output_format") == "docx"

    deleted = bound_tools.manage_preference.invoke(
        {"action": "delete", "preference_id": preference_id}
    )
    assert deleted == "已删除该偏好。"
    assert repo.list_preferences(USER) == []


def test_manage_preference_rejects_unknown_scope(bound_tools):
    bound_tools.set_preference.invoke(
        {"scope": "report", "key": "output_format", "value": "html"}
    )
    preference_id = bound_tools._repo().list_preferences(USER)[0]["id"]
    result = bound_tools.manage_preference.invoke(
        {"action": "update", "preference_id": preference_id, "scope": "invoice"}
    )
    assert "scope" in result


# ---------------------------------------------------------------- wiring


def test_main_agent_only_exposes_preference_tools():
    from erpflow.agent.build import _MAIN_TOOL_ALLOWLIST

    assert {"set_preference", "manage_preference"} <= _MAIN_TOOL_ALLOWLIST
    assert not ({"remember", "read_memory", "manage_memory"} & _MAIN_TOOL_ALLOWLIST)


def test_memory_package_has_no_fact_layer():
    import erpflow.memory as memory

    assert not hasattr(memory, "MemoryWorker")
    assert not hasattr(memory, "build_block")
    assert "facts" not in memory.__all__
