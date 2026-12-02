"""The memory prompt/rule file is the single source for text and patterns."""
from __future__ import annotations

from erpflow.memory import rules
from erpflow.memory.prompts import MAIN_SYSTEM_PROMPT, MEMORY_USAGE_PROMPT


def test_memory_rules_load_prompts_and_patterns():
    assert rules.DEFAULT_RULES_PATH.exists()
    assert rules.prompt("gate").startswith("你是采购助手的记忆检索门控")
    assert "distill a procurement assistant" in rules.prompt("consolidation")
    assert "记忆抽取器" in rules.prompt("llm_extract")
    assert rules.pattern("ops_state")
    assert rules.pattern("high_impact")
    assert rules.PROFILE_NOISE_WORDS


def test_system_prompts_keep_format_placeholders():
    assert "{user_id}" in MAIN_SYSTEM_PROMPT
    assert "{warm_memory}" in MAIN_SYSTEM_PROMPT
    assert "记忆使用规范" in MEMORY_USAGE_PROMPT


def test_custom_rules_path_is_loadable(tmp_path):
    path = tmp_path / "memory.toml"
    path.write_text(
        '[prompts]\ngate = "custom"\n'
        '[patterns]\nops_state = "x"\n'
        '[profile]\nnoise_words = ["x"]\n'
        '[extractor]\nsupplier_trailing_noise = ""\n'
        'preference_triggers = []\nimperative_hints = []\n'
        '[extractor.keywords]\nchart = {}\noutput = {}\n'
        'currency = {}\nlanguage = {}\ntask_type = {}\n',
        encoding="utf-8",
    )
    loaded = rules.load_rules(path)
    assert loaded["prompts"]["gate"] == "custom"