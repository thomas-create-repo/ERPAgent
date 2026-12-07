"""Pure-logic tests for Memory V2 filters, gates and injection packing."""
from __future__ import annotations

from types import SimpleNamespace

from erpflow.memory.config import MemoryConfig
from erpflow.memory.consolidation import distill
from erpflow.memory.filters import (
    drop_reason,
    duplicates_profile,
    is_assistant_only,
    is_high_impact,
    is_memory_state,
    is_ops_state,
    is_question_only,
    is_transient,
    near_duplicate,
    restates,
    strip_high_impact,
    strip_profile_details,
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
    # Chinese has no spaces; the old word regex missed this case.
    assert restates({"content": "华胜的交期为20天。"}, recalled)
    # A Chinese fact without numbers is not dropped by this rule alone.
    assert not restates({"content": "华胜机械交期偏长"}, recalled)


def test_high_impact_and_near_duplicate():
    assert is_high_impact({"category": "price", "content": "x"})
    assert is_high_impact({"content": "审批额度改成 50 万"})
    assert is_high_impact({"content": "结算账期改为 60 天"})
    assert is_high_impact({"category": "policy", "content": "账期 60 天"})
    # Currency preference and a purchase decision are not price/policy.
    assert not is_high_impact({"content": "结算用人民币"})
    assert not is_high_impact({"category": "policy", "content": "下季度优先采购华胜"})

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


def test_profile_duplicate_detection():
    assert duplicates_profile(
        {"content": "用户主要采购精密齿轮和轴承。"},
        ["主要采购精密齿轮和轴承，结算使用人民币。"],
    )
    assert duplicates_profile(
        {"content": "用户要求以后图表默认使用柱状图，不要使用饼图。"},
        ["图表默认使用柱状图，不使用饼图。"],
    )
    assert duplicates_profile(
        {"content": "用户要求以后不要用英文回复，统一使用中文。"},
        ["要求统一使用中文回复"],
    )
    assert duplicates_profile(
        {"subject": "用户", "category": "policy",
         "content": "用户要求所有采购结算只使用人民币。"},
        ["结算币种为人民币"],
    )
    assert duplicates_profile(
        {"subject": "用户", "category": "policy",
         "content": "用户采用人民币结算。"},
        ["主要采购精密齿轮和轴承，结算使用人民币。"],
    )
    # Supplier evidence is not profile prose even when it shares keywords.
    assert not duplicates_profile(
        {"subject": "华胜机械", "category": "supplier",
         "content": "华胜机械位于宁波北仑，常规交期 20 天。"},
        ["涉及精密齿轮品类，供应商包括华胜机械（宁波北仑）。"],
    )


def test_assistant_only_and_profile_sanitizing():
    assert is_assistant_only(
        {"subject": "华胜机械", "content": "华胜机械的报价约为 12 元/件。"},
        user_text="有什么采购建议？",
        assistant_text="建议优先选择华胜机械，报价大约 12 元/件。",
    )
    assert not is_assistant_only(
        {"subject": "华胜机械", "content": "华胜机械的报价是 12 元/件。"},
        user_text="华胜报价 12 元/件",
        assistant_text="已记录。",
    )
    assert strip_high_impact("采购部负责人，审批额度10万以内") == "采购部负责人"
    assert strip_high_impact("主要采购精密齿轮，结算用人民币") == "主要采购精密齿轮，结算用人民币"
    assert strip_profile_details("常用物料包括 M-1024 和 M-2048，规格均为 40Cr。") == ""
    assert strip_profile_details("主要采购精密齿轮和轴承") == "主要采购精密齿轮和轴承"
    assert strip_profile_details(
        "主要采购机加工件；供应商包括宁波北仑的华胜机械（精密齿轮）"
    ) == "主要采购机加工件"


def test_question_only_detection():
    assert is_question_only(
        {"content": "华胜的交期为20天。"},
        user_text="华胜能在20天交期交货吗？",
    )
    assert not is_question_only(
        {"content": "华胜的交期为20天。"},
        user_text="华胜的交期是20天。",
    )
    assert not is_question_only(
        {"content": "华胜的交期为20天。"},
        user_text="能查一下华胜交期吗？",
        tool_text="ERP supplier 华胜机械: lead_time=20 days",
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
    # mode="on" 显式测模型门控的 fail-open 行为；auto 模式会先用规则命中
    # “上次”这类强回忆线索，不走模型。
    ok, query, reason = should_retrieve(
        "上次那家供应商怎么样", llm=_BrokenLLM(), mode="on"
    )
    assert ok is True
    assert query == "上次那家供应商怎么样"
    assert "failing open" in reason

    ok, query, reason = should_retrieve(
        "上次那家供应商怎么样", llm=_ProseLLM(), mode="on"
    )
    assert ok is True
    assert "failing open" in reason


def test_gate_auto_mode_skips_llm_for_clear_cases():
    """auto 模式：强回忆线索/寒暄/独立请求都由规则判定，不调模型。"""
    class _NoCallLLM:
        def invoke(self, prompt):
            raise AssertionError("rule-decided turns must not call the gate model")

    ok, query, reason = should_retrieve("上次那家供应商怎么样", llm=_NoCallLLM())
    assert ok is True and reason == "recall cue"
    assert query == "上次那家供应商怎么样"

    ok, _, reason = should_retrieve("你好", llm=_NoCallLLM())
    assert ok is False and reason == "smalltalk"

    ok, _, reason = should_retrieve("查询低于预警的零件", llm=_NoCallLLM())
    assert ok is False and reason == "standalone request"

    ok, _, _ = should_retrieve("今年每月采购金额趋势", llm=_NoCallLLM())
    assert ok is False


def test_gate_parses_a_skip_decision():
    class _LLM:
        def invoke(self, prompt):
            return SimpleNamespace(
                content='{"retrieve": false, "query": "", "reason": "smalltalk"}'
            )

    # mode="on" 测模型 JSON 解析路径；auto 模式里“今天几号”会被规则直接判为
    # self-contained question，不会走到模型。
    ok, query, reason = should_retrieve("今天几号", llm=_LLM(), mode="on")
    assert ok is False
    assert query == "今天几号"
    assert reason == "smalltalk"


def test_token_estimate_is_non_zero_for_chinese():
    assert estimate_tokens("华胜机械") > 0
    assert estimate_tokens("") == 0

class _EmptyKeeper:
    config = MemoryConfig()

    def list_items(self, *_args, **_kwargs):
        return []


class _JSONLLM:
    def __init__(self, payload: str):
        self.payload = payload

    def invoke(self, _prompt):
        return SimpleNamespace(content=self.payload)


def test_tool_confirmed_fact_is_not_treated_as_artifact():
    payload = distill(
        [{
            "thread_id": "t",
            "user_text": "帮我查一下华胜机械的地址",
            "assistant_text": "我查一下。",
            "tool_notes": "ERP supplier 华胜机械: address=宁波市北仑区, incoterm=FOB",
            "recalled_text": "",
        }],
        _EmptyKeeper(),
        llm=_JSONLLM(
            '{"facts": [{"subject": "华胜机械", "content": '
            '"华胜机械位于宁波北仑，贸易条款为 FOB", '
            '"category": "supplier", "confidence": 0.9}], '
            '"noUpdate": false}'
        ),
        config=MemoryConfig(),
    )
    assert len(payload["facts"]) == 1
    assert payload["dropped"] == {}


def test_assistant_quote_is_dropped_and_profile_high_impact_is_stripped():
    payload = distill(
        [{
            "thread_id": "t",
            "user_text": "有什么采购建议？",
            "assistant_text": "建议选择华胜机械，报价大约 12 元/件。",
            "tool_notes": "",
            "recalled_text": "",
        }],
        _EmptyKeeper(),
        llm=_JSONLLM(
            '{"profile": {"role": {"summary": "采购负责人，审批额度 10 万", '
            '"shouldUpdate": true}}, '
            '"facts": [{"subject": "华胜机械", "content": '
            '"华胜机械的报价约为12元/件", "category": "price", '
            '"confidence": 0.9}], "noUpdate": false}'
        ),
        config=MemoryConfig(),
    )
    assert payload["profile"]["role"]["summary"] == "采购负责人"
    assert payload["facts"] == []
    assert payload["dropped"].get("assistant_only") == 1
