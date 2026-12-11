"""用户偏好（唯一保留的跨会话状态）单元测试，不需要数据库。"""
from __future__ import annotations

import pytest

from erpflow.memory.config import MemoryConfig
from erpflow.memory.preferences import build_preferences_block, resolve_preference


class _FakeRepo:
    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def list_preferences(self, user_id, scope=None, limit=50):
        rows = self.rows
        if scope:
            rows = [row for row in rows if row["scope"] == scope]
        return rows[:limit]

    def get_preference(self, user_id, scope, key):
        for row in self.rows:
            if row["scope"] == scope and row["key"] == key:
                return row["value"]
        return None

    def stats(self, user_id):
        return {"preferences": len(self.rows)}


@pytest.fixture
def repo():
    return _FakeRepo(
        [
            {"id": 1, "scope": "report", "key": "output_format", "value": "html"},
            {"id": 2, "scope": "chart", "key": "data_labels", "value": "inline"},
        ]
    )


def test_preferences_block_is_scoped(repo):
    report = build_preferences_block(repo, "u1", scopes=("report",))
    assert "[报告] output_format = html" in report
    assert "data_labels" not in report


def test_preferences_block_includes_all_scopes_by_default(repo):
    block = build_preferences_block(repo, "u1")
    assert "output_format = html" in block
    assert "data_labels = inline" in block


def test_preferences_block_is_empty_without_rows():
    assert build_preferences_block(_FakeRepo(), "u1") == ""
    assert build_preferences_block(None, "u1") == ""


def test_preferences_block_respects_budget():
    repo = _FakeRepo(
        [{"id": i, "scope": "general", "key": f"k{i}", "value": "v" * 100} for i in range(30)]
    )
    block = build_preferences_block(repo, "u1", budget_chars=300)
    assert len(block) <= 400
    assert "k29" not in block


def test_resolve_preference(repo):
    assert resolve_preference(repo, "u1", "report", "output_format") == "html"
    assert resolve_preference(repo, "u1", "report", "missing", "md") == "md"
    assert resolve_preference(None, "u1", "report", "output_format", "md") == "md"


def test_config_only_keeps_store_settings():
    config = MemoryConfig()
    assert config.enabled is True
    assert config.db_schema == "agent_memory"
    assert not hasattr(config, "gate_mode")
    assert not hasattr(config, "auto_consolidate")