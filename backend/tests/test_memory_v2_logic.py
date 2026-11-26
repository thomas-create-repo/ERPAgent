"""Pure-logic tests for Memory V2 filters, gates and injection packing."""
from __future__ import annotations

from types import SimpleNamespace

from erpflow.memory.filters import (
    drop_reason,
    is_high_impact,
    is_memory_state,
    is_ops_state,
    is_transient,
    near_duplicate,
    restates,
)
from erpflow.memory.gates import should_retrieve
from erpflow.memory.injection import estimate_tokens


def test_ops_state_is_rejected_but_user_failure_is_not():
    assert is_ops_state({"content": "MCP call failed: timeout"})
    assert is_ops_state({"content": "沙箱启动失败"})
    assert is_ops_state({"content": "used 1234 tokens"})
    assert not is_ops_state({"content": "上次下单失败了，供应商没发货"})


def test_memory_state_is_rejected():
    assert is_memory_state({"content": "记忆中没有华胜的地址"})
    assert is_memory_state({"content": "no record of that supplier in memory"})
    assert not is_memory_state({"content": "华胜机械没有通过资质审核"})


def test_transient_is_rejected():
    assert is_transient({"content": "这次先用柱状图"})
    assert is_transient({"content": "for now use CNY"})
    assert not is_transient({"content": "以后默认用柱状图"})


def test_restates_only_drops_numbered_memory():
    recalled = "华胜机械交期 20 天，报价 12.5 元"
    assert restates(
        {"content": "华胜机械交期 20 天"},
        recalled,
    )
    # A Chinese fact without numbers is not dropped by this rule alone.
    assert not restates({"content": "华胜机械交期偏长"}, recalled)


def test_high_impact_and_near_duplicate():
    assert is_high_impact({"category": "price", "content": "x"})
    assert is_high_impact({"content": "审批额度改成 50 万"})

    existing = [{"subject": "华胜机械", "content": "华胜机械的交期偏长，近两次都超过20天"}]
    assert near_duplicate(
        {"subject": "华胜机械", "content": "华胜机械交期偏长，近两次超过20天"},
        existing,
        threshold=0.8,
    )
    assert not near_duplicate(
        {"subject": "华胜机械", "content": "华胜机械的报价最低"},
        existing,
        threshold=0.8,
    )


def test_drop_reason_returns_the_first_stage():
    assert drop_reason({"content": "沙箱启动失败"}) == "ops_state"
    assert drop_reason({"content": "这次先用柱状图"}) == "transient"
    assert drop_reason({"content": "正常事实"}) is None


class _BrokenLLM:
    def invoke(self, prompt):
        raise RuntimeError("offline")


class _ProseLLM:
    def invoke(self, prompt):
        return SimpleNamespace(content="I think you should retrieve.")


def test_gate_fails_open_on_error_or_non_json():
    ok, query, reason = should_retrieve("上次那家供应商怎么样", llm=_BrokenLLM())
    assert ok is True
    assert query == "上次那家供应商怎么样"
    assert "failing open" in reason

    ok, query, reason = should_retrieve("上次那家供应商怎么样", llm=_ProseLLM())
    assert ok is True
    assert "failing open" in reason


def test_gate_parses_a_skip_decision():
    class _LLM:
        def invoke(self, prompt):
            return SimpleNamespace(
                content='{"retrieve": false, "query": "", "reason": "smalltalk"}'
            )

    ok, query, reason = should_retrieve("今天几号", llm=_LLM())
    assert ok is False
    assert query == "今天几号"
    assert reason == "smalltalk"


def test_token_estimate_is_non_zero_for_chinese():
    assert estimate_tokens("华胜机械") > 0
    assert estimate_tokens("") == 0