"""Prompt tree loading and subagent prompt assembly."""
from __future__ import annotations

from erpflow.prompts import (
    DEFAULT_PROMPTS_DIR,
    get_prompt,
    load_config_file,
)
from erpflow.subagents.loader import (
    build_output_contract_prompt,
    load_subagent_configs,
)


def test_prompt_tree_loads():
    assert DEFAULT_PROMPTS_DIR.exists()
    assert get_prompt("agent/main").startswith("你是采购助手")
    assert get_prompt("agent/tooling")
    assert get_prompt("agent/memory_usage")


def test_system_prompt_keeps_preference_slot_but_not_user_identity():
    main = get_prompt("agent/main")
    # 用户身份由 RuntimeBindingMiddleware 在代码层绑定，不再进 prompt。
    assert "{user_id}" not in main
    assert "{username}" not in main
    assert "<!-- LIVE_PREFERENCES -->" in main
    # 跨会话只保留偏好；事实/经历槽已移除。
    assert "<!-- LIVE_MEMORY -->" not in main


def test_memory_prompts_are_preference_only():
    assert not (DEFAULT_PROMPTS_DIR / "memory").exists()
    usage = get_prompt("agent/memory_usage")
    assert "set_preference" in usage
    assert "read_memory" not in usage
    assert "remember" not in usage


def test_subagent_prompts_live_in_tree():
    configs = load_subagent_configs()
    names = {config["name"] for config in configs}
    assert {"sql-analyst", "procurement-order"} <= names
    assert "procurement-analyst" not in names
    for config in configs:
        assert config["system_prompt"]

    order = next(c for c in configs if c["name"] == "procurement-order")
    contract = build_output_contract_prompt(order)
    assert contract.startswith("\n\n## 输出契约")
    assert "operation_type" in contract

    sql = next(c for c in configs if c["name"] == "sql-analyst")
    assert sql.get("model") == "non_thinking"



def test_custom_prompt_file_is_loadable(tmp_path):
    path = tmp_path / "gate.toml"
    path.write_text("prompt = '''custom prompt'''\n", encoding="utf-8")
    loaded = load_config_file(path)
    assert loaded["prompt"] == "custom prompt"
