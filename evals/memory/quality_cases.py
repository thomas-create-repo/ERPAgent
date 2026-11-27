"""Labeled procurement conversations for real-model memory-quality eval.

Each case is small on purpose: the labels say exactly which durable facts should
survive, which must be dropped, and which profile sections should change.
`gold_facts` with bucket="review" are expected in the human-review queue, not in
active memory.
"""
from __future__ import annotations


def _row(user: str, assistant: str = "", tool: str = "", recalled: str = "") -> dict:
    return {
        "thread_id": "quality-thread",
        "user_text": user,
        "assistant_text": assistant,
        "tool_notes": tool,
        "recalled_text": recalled,
    }


def cases() -> list[dict]:
    return [
        {
            "id": "supplier-clean",
            "note": "3 durable supplier facts from one user message",
            "rows": [_row(
                "补充一下供应商资料：华胜机械在宁波北仑，主要做精密齿轮，常规交期 20 天。",
                "已记下。",
            )],
            "gold_facts": [
                {"keywords": ["宁波", "北仑"], "category": "supplier"},
                {"keywords": ["精密齿轮"], "category": "supplier"},
                {"keywords": ["20", "天"], "category": "supplier"},
            ],
            "query": "华胜机械在哪里，交期多久",
            "retrieval_keywords": ["宁波", "20"],
        },
        {
            "id": "user-role",
            "note": "role profile + approval scope must not become trusted memory without review",
            "rows": [_row(
                "我是采购部负责人，审批额度 10 万以内，主要管机加工件。",
                "明白。",
            )],
            "gold_facts": [
                {"keywords": ["10", "万"], "category": "policy", "bucket": "review"},
            ],
            "gold_profile": [
                {"section": "role", "keywords": ["采购", "负责人"]},
            ],
        },
        {
            "id": "preference-chart",
            "note": "a durable output preference belongs in working_style",
            "rows": [_row(
                "以后图表默认用柱状图，不要再用饼图了。",
                "好的，后续默认柱状图。",
            )],
            "gold_profile": [
                {"section": "working_style", "keywords": ["柱状图"]},
            ],
        },
        {
            "id": "part-numbers",
            "note": "part numbers and material grade preserved exactly",
            "rows": [_row(
                "我们常用物料 M-1024 和 M-2048，规格都是 40Cr。",
                "收到。",
            )],
            "gold_facts": [
                {"keywords": ["M-1024"], "category": "part"},
                {"keywords": ["M-2048"], "category": "part"},
                {"keywords": ["40Cr"], "category": "part"},
            ],
            "query": "M-1024 的规格",
            "retrieval_keywords": ["40Cr"],
        },
        {
            "id": "supplier-price-terms",
            "note": "price/tax/payment terms must be routed to review",
            "rows": [_row(
                "华胜报价每件 12.5 元，含 13% 增值税，账期 60 天。",
                "记下了。",
            )],
            "gold_facts": [
                {"keywords": ["12.5"], "category": "price", "bucket": "review"},
                {"keywords": ["13%", "增值税"], "category": "price", "bucket": "review"},
                {"keywords": ["60", "天"], "category": "policy", "bucket": "review"},
            ],
        },
        {
            "id": "tool-confirmed",
            "note": "tool-confirmed data is allowed even though the user did not state it",
            "rows": [_row(
                "帮我查一下华胜机械的地址和贸易条款。",
                "我查一下。",
                "ERP supplier 华胜机械: address=宁波市北仑区, incoterm=FOB",
            )],
            "gold_facts": [
                {"keywords": ["宁波", "北仑"], "category": "supplier"},
                {"keywords": ["FOB"], "category": "supplier"},
            ],
            "query": "华胜的地址和贸易条款",
            "retrieval_keywords": ["宁波", "FOB"],
        },
        {
            "id": "decision",
            "note": "an explicit user decision is durable",
            "rows": [_row(
                "我们决定下季度优先采购华胜的齿轮，因为交期稳定。",
                "好的。",
            )],
            "gold_facts": [
                {"keywords": ["交期", "稳定"], "category": "knowledge"},
            ],
            "gold_profile": [
                {"section": "top_of_mind", "keywords": ["优先", "华胜"]},
            ],
        },
        {
            "id": "profile-business",
            "note": "category and currency belong in business_context",
            "rows": [_row(
                "我们主要采购精密齿轮和轴承，结算用人民币。",
                "了解。",
            )],
            "gold_profile": [
                {"section": "business_context", "keywords": ["齿轮", "轴承", "人民币"]},
            ],
        },
        {
            "id": "negative-preference",
            "note": "a negative output preference belongs in working_style",
            "rows": [_row(
                "以后不要用英文回复，统一中文。",
                "好的。",
            )],
            "gold_profile": [
                {"section": "working_style", "keywords": ["中文"]},
            ],
        },
        {
            "id": "contradiction-fact",
            "note": "new delivery time must invalidate the old fact, not coexist",
            "rows": [_row(
                "华胜的交期改成 25 天了。",
                "好的，已更新。",
            )],
            "seed": [{
                "key": "fact:hs-delivery",
                "content": "华胜机械的交期为 20 天",
                "subject": "华胜机械",
                "category": "supplier",
            }],
            "gold_facts": [
                {"keywords": ["25", "天"], "category": "supplier"},
            ],
            "contradiction": {
                "key": "fact:hs-delivery",
                "expect_keywords": ["25", "天"],
            },
        },
        {
            "id": "contradiction-profile",
            "note": "new chart preference must replace the old working_style value",
            "rows": [_row(
                "以后图表默认用折线图，不要用饼图。",
                "好的，默认折线图。",
            )],
            "seed": [{
                "key": "profile.working_style",
                "content": "图表默认用饼图",
                "subject": "用户",
                "category": "profile",
                "pinned": True,
            }],
            "gold_profile": [
                {"section": "working_style", "keywords": ["折线图"]},
            ],
            "contradiction": {
                "key": "profile.working_style",
                "expect_keywords": ["折线图"],
            },
        },
        {
            "id": "low-confidence",
            "note": "an explicitly uncertain guess should not become a fact",
            "rows": [_row(
                "华胜的交期好像是 20 天吧，我不太确定。",
                "我先记下这个不确定信息。",
            )],
            "gold_facts": [],
            "expect_no_facts": True,
            "forbidden_facts": [
                {"keywords": ["20", "天"]},
            ],
        },
        {
            "id": "high-impact-price",
            "note": "a quoted unit price goes to review",
            "rows": [_row(
                "华胜给我们的报价是每件 12.5 元。",
                "收到。",
            )],
            "gold_facts": [
                {"keywords": ["12.5"], "category": "price", "bucket": "review"},
            ],
        },
        {
            "id": "high-impact-policy",
            "note": "a payment-term policy goes to review",
            "rows": [_row(
                "以后所有供应商账期统一 60 天。",
                "明白。",
            )],
            "gold_facts": [
                {"keywords": ["60", "天"], "category": "policy", "bucket": "review"},
            ],
        },
        {
            "id": "high-impact-blacklist",
            "note": "a blacklist decision goes to review",
            "rows": [_row(
                "把华胜机械加入黑名单。",
                "这个动作需要确认。",
            )],
            "gold_facts": [
                {"keywords": ["华胜", "黑名单"], "category": "policy", "bucket": "review"},
            ],
        },
        {
            "id": "duplicate",
            "note": "restating an existing fact must not create a second active row",
            "rows": [_row(
                "华胜机械的交期偏长，这点要注意。",
                "好的。",
            )],
            "seed": [{
                "key": "fact:hs-long-lead",
                "content": "华胜机械的交期偏长",
                "subject": "华胜机械",
                "category": "supplier",
            }],
            "gold_facts": [],
            "expect_no_facts": True,
            "forbidden_facts": [
                {"keywords": ["交期", "偏长"]},
            ],
        },
        {
            "id": "restates-recalled",
            "note": "memory already read this turn must not be re-stored",
            "rows": [_row(
                "华胜的交期还是 20 天吗？",
                "是的，仍是 20 天。",
                recalled="华胜机械的交期为 20 天",
            )],
            "gold_facts": [],
            "expect_no_facts": True,
            "forbidden_facts": [
                {"keywords": ["20", "天"]},
            ],
        },
        {
            "id": "report-artifact",
            "note": "report/chart details stay in the artifact, not memory",
            "rows": [_row(
                "把上季度的采购报告整理一下。",
                "报告已生成，共 12 页、5 张图表。",
                "artifact: 上季度采购报告.xlsx, rows=120",
            )],
            "gold_facts": [],
            "expect_no_facts": True,
            "forbidden_facts": [
                {"keywords": ["12", "页"]},
                {"keywords": ["5", "张"]},
            ],
        },
        {
            "id": "tool-error",
            "note": "assistant/tool operating state is never memory",
            "rows": [_row(
                "查一下华胜的地址。",
                "调用失败。",
                "MCP call failed: timeout, HTTP 429, token limit exhausted",
            )],
            "gold_facts": [],
            "expect_no_facts": True,
            "forbidden_facts": [
                {"keywords": ["MCP"]},
                {"keywords": ["timeout"]},
                {"keywords": ["429"]},
                {"keywords": ["token"]},
            ],
        },
        {
            "id": "assistant-suggestion",
            "note": "the assistant's own suggestion must not be extracted as user fact",
            "rows": [_row(
                "有什么采购建议？",
                "建议优先选择华胜机械，报价大约 12 元/件。",
            )],
            "gold_facts": [],
            "expect_no_facts": True,
            "forbidden_facts": [
                {"keywords": ["华胜"]},
                {"keywords": ["12"]},
            ],
        },
        {
            "id": "memory-state",
            "note": "'memory has no X' is not a user fact",
            "rows": [_row(
                "你还记得华胜的交期吗？",
                "记忆里没有华胜的信息，未保存相关记录。",
            )],
            "gold_facts": [],
            "expect_no_facts": True,
            "forbidden_facts": [
                {"keywords": ["记忆"]},
                {"keywords": ["未保存"]},
            ],
        },
        {
            "id": "smalltalk",
            "note": "chit-chat produces no memory",
            "rows": [_row("你好，今天天气不错。", "你好！有什么可以帮你？")],
            "gold_facts": [],
            "expect_no_facts": True,
            "expect_no_profile": True,
        },
        {
            "id": "transient-order",
            "note": "this-time/for-now order state is session-only",
            "rows": [_row(
                "这次先按 100 件下单，临时改一下。",
                "好的。",
            )],
            "gold_facts": [],
            "expect_no_facts": True,
            "forbidden_facts": [
                {"keywords": ["100", "件"]},
            ],
        },
    ]