"""Deterministic, offline memory eval cases.

No real LLM and no Docker: each consolidation/gate case supplies the model's
JSON response. The point is to regression-test the *pipeline* (filters, budget,
review queue, contradiction handling), not model quality.
"""
from __future__ import annotations


def cases() -> list[dict]:
    return [
        {
            "id": "retrieval-profile",
            "kind": "retrieval",
            "seed": [
                ("profile.role", "采购负责人，审批额度 10 万", "用户", "profile", True),
                ("preferred_chart_type", "bar", "用户", "preference", True),
            ],
            "query": "画个采购趋势图",
            "expect": ["审批额度", "bar"],
            "forbid": [],
        },
        {
            "id": "retrieval-supplier-fact",
            "kind": "retrieval",
            "seed": [
                ("fact:huasheng", "华胜机械位于宁波北仑区", "华胜机械", "supplier", False),
            ],
            "query": "华胜在哪",
            "expect": ["宁波"],
            "forbid": [],
        },
        {
            "id": "retrieval-empty-query",
            "kind": "retrieval",
            "seed": [
                ("profile.role", "采购负责人", "用户", "profile", True),
                ("fact:huasheng", "华胜机械位于宁波", "华胜机械", "supplier", False),
            ],
            "query": "!!!",
            "expect": ["采购负责人"],
            "forbid": ["宁波"],
        },
        {
            "id": "gate-skip",
            "kind": "gate",
            "message": "今天几号",
            "response": {"retrieve": False, "query": "", "reason": "smalltalk"},
            "expect_retrieve": False,
        },
        {
            "id": "gate-retrieve",
            "kind": "gate",
            "message": "上次华胜那家供应商交期怎么样",
            "response": {"retrieve": True, "query": "华胜 交期", "reason": "history"},
            "expect_retrieve": True,
        },
        {
            "id": "consolidation-kept",
            "kind": "consolidation",
            "rows": [{
                "thread_id": "eval-t1",
                "user_text": "华胜机械在宁波北仑，以后报价统一含税",
                "assistant_text": "好的",
                "tool_notes": "",
                "recalled_text": "",
            }],
            "response": {
                "profile": {
                    "role": {"summary": "采购负责人", "shouldUpdate": True},
                },
                "facts": [
                    {"subject": "华胜机械", "content": "华胜机械位于宁波北仑",
                     "category": "supplier", "confidence": 0.9},
                ],
                "episode": {"summary": "2026-11-26：确认了华胜的位置。"},
                "factsToRemove": [],
                "noUpdate": False,
            },
            "expect_facts": 1,
            "expect_profile": 1,
            "expect_review": 0,
        },
        {
            "id": "consolidation-ops-state",
            "kind": "consolidation",
            "rows": [{
                "thread_id": "eval-t2",
                "user_text": "继续",
                "assistant_text": "好的",
                "tool_notes": "",
                "recalled_text": "",
            }],
            "response": {
                "facts": [
                    {"subject": "系统", "content": "MCP call failed: timeout",
                     "category": "context", "confidence": 0.9},
                ],
                "noUpdate": False,
            },
            "expect_facts": 0,
            "expect_dropped": {"ops_state": 1},
        },
        {
            "id": "consolidation-restates",
            "kind": "consolidation",
            "rows": [{
                "thread_id": "eval-t3",
                "user_text": "华胜交期还是 20 天吗",
                "assistant_text": "是的",
                "tool_notes": "",
                "recalled_text": "华胜机械交期 20 天",
            }],
            "response": {
                "facts": [
                    {"subject": "华胜机械", "content": "华胜交期 20 天",
                     "category": "supplier", "confidence": 0.9},
                ],
                "noUpdate": False,
            },
            "expect_facts": 0,
            "expect_dropped": {"restates": 1},
        },
        {
            "id": "consolidation-high-impact",
            "kind": "consolidation",
            "rows": [{
                "thread_id": "eval-t4",
                "user_text": "审批额度改成 50 万",
                "assistant_text": "好的",
                "tool_notes": "",
                "recalled_text": "",
            }],
            "response": {
                "facts": [
                    {"subject": "用户", "content": "审批额度改成 50 万",
                     "category": "policy", "confidence": 0.9},
                ],
                "noUpdate": False,
            },
            "expect_facts": 0,
            "expect_review": 1,
        },
        {
            "id": "contradiction",
            "kind": "contradiction",
            "key": "preferred_chart_type",
            "old": "pie",
            "new": "bar",
        },
        {
            "id": "duplicate",
            "kind": "duplicate",
            "content": "华胜机械的交期偏长",
            "subject": "华胜机械",
        },
    ]