"""Prompt tree loading and subagent prompt assembly."""
from __future__ import annotations

from erpflow.prompts import (
    DEFAULT_PROMPTS_DIR,
    get_patterns,
    get_prompt,
    load_config_file,
)
from erpflow.subagents.loader import (
    build_output_contract_prompt,
    get_delegation_context_prompt,
    load_subagent_configs,
)


def test_memory_prompts_and_patterns_load():
    assert DEFAULT_PROMPTS_DIR.exists()
    assert get_prompt("memory/gate").startswith("你是采购助手的记忆检索门控")
    assert "distill a procurement assistant" in get_prompt("memory/consolidation")
    assert "记忆抽取器" in get_prompt("memory/llm_extract")
    filters = get_patterns("memory/filters")
    assert filters["ops_state"]
    assert filters["high_impact"]
    extractor = get_patterns("memory/extractor")
    assert extractor["supplier_name"]


def test_system_prompts_keep_format_placeholders():
    main = get_prompt("agent/main")
    usage = get_prompt("agent/memory_usage")
    assert "{user_id}" in main
    assert "{warm_memory}" in main
    assert "记忆使用规范" in usage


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

    delegation = get_delegation_context_prompt(configs)
    assert delegation.startswith("\n## 子Agent委派上下文协议")
    assert "task_objective" in delegation


def test_custom_prompt_file_is_loadable(tmp_path):
    path = tmp_path / "gate.toml"
    path.write_text("prompt = '''custom prompt'''\n", encoding="utf-8")
    loaded = load_config_file(path)
    assert loaded["prompt"] == "custom prompt"
