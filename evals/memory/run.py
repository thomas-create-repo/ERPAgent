"""Offline Memory V2 eval.

Run from the repo root:

    PYTHONPATH=backend/packages/harness \
    backend/.venv/bin/python evals/memory/run.py

Uses PostgreSQL via MEMORY_TEST_DB_URL / ERP_DB_URL. Skips cleanly when no
database is reachable. No real model calls: consolidation/gate cases supply
the model's JSON response.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine, text

try:
    from erpflow.memory.config import MemoryConfig
    from erpflow.memory.consolidation import distill
    from erpflow.memory.gates import should_retrieve
    from erpflow.memory.injection import build_bundle
    from erpflow.memory.keeper import MemoryKeeper
    from erpflow.memory.repository import PostgresMemoryRepository
except Exception as exc:  # pragma: no cover - CLI help
    print(f"Cannot import erpflow: {exc}")
    print("Run with PYTHONPATH=backend/packages/harness")
    raise

sys.path.insert(0, str(Path(__file__).parent))
from dataset import cases

DB_URL = (
    os.getenv("MEMORY_TEST_DB_URL")
    or os.getenv("ERP_DB_URL")
    or "postgresql+psycopg2://postgres:postgres123@127.0.0.1:5432/erp_agent"
)

CONFIG = MemoryConfig(
    injection_tokens=260,
    high_impact_review=True,
    fact_min_confidence=0.6,
    llm_timeout_seconds=5,
)


class FakeLLM:
    def __init__(self, payload: dict):
        self.payload = payload

    def invoke(self, _prompt):
        return SimpleNamespace(content=json.dumps(self.payload, ensure_ascii=False))


def _seed(keeper: MemoryKeeper, rows: list[tuple]) -> None:
    for key, content, subject, category, pinned in rows:
        keeper.upsert_semantic(
            key, content, subject=subject, category=category,
            pinned=pinned, confidence=0.9,
        )


def _check(condition: bool, details: dict, key: str, value) -> None:
    details[key] = value
    if not condition:
        details["failed"] = details.get("failed", []) + [key]


def _case_retrieval(case: dict, keeper: MemoryKeeper) -> dict:
    _seed(keeper, case["seed"])
    bundle = build_bundle(keeper, case["query"], retrieve=True, budget_tokens=260)
    text_value = bundle.text
    details: dict = {"tokens": bundle.tokens, "used_ids": bundle.used_ids}
    for expected in case.get("expect", []):
        _check(expected in text_value, details, f"contains:{expected}", expected in text_value)
    for forbidden in case.get("forbid", []):
        _check(
            forbidden not in text_value, details,
            f"forbids:{forbidden}", forbidden not in text_value,
        )
    _check(bundle.tokens <= 260, details, "budget", bundle.tokens)
    return details


def _case_gate(case: dict) -> dict:
    ok, query, reason = should_retrieve(
        case["message"], llm=FakeLLM(case["response"])
    )
    details = {"retrieve": ok, "query": query, "reason": reason}
    _check(ok == case["expect_retrieve"], details, "decision", ok)
    return details


def _case_consolidation(case: dict, keeper: MemoryKeeper) -> dict:
    payload = distill(
        case["rows"], keeper, llm=FakeLLM(case["response"]), config=CONFIG
    )
    details = {
        "facts": len(payload.get("facts") or []),
        "review": len(payload.get("review_facts") or []),
        "profile": sum(
            1 for block in (payload.get("profile") or {}).values()
            if block.get("shouldUpdate")
        ),
        "dropped": payload.get("dropped", {}),
    }
    if "expect_facts" in case:
        _check(
            len(payload.get("facts") or []) == case["expect_facts"],
            details, "facts_count", details["facts"],
        )
    if "expect_profile" in case:
        _check(details["profile"] == case["expect_profile"], details, "profile_count", details["profile"])
    if "expect_review" in case:
        _check(
            len(payload.get("review_facts") or []) == case["expect_review"],
            details, "review_count", details["review"],
        )
    for reason, count in (case.get("expect_dropped") or {}).items():
        _check(
            details["dropped"].get(reason) == count,
            details, f"dropped:{reason}", details["dropped"].get(reason),
        )

    if payload.get("facts") or payload.get("profile") or payload.get("episode"):
        keeper.apply_consolidation(
            payload,
            thread_id=case["rows"][0]["thread_id"],
            batch_no=1,
        )
    return details


def _case_contradiction(case: dict, keeper: MemoryKeeper) -> dict:
    keeper.upsert_semantic(case["key"], case["old"], category="preference")
    keeper.upsert_semantic(case["key"], case["new"], category="preference")
    active = keeper.active_semantic(case["key"])
    details = {"active": active.content if active else None}
    _check(active is not None and active.content == case["new"], details, "new_active", details["active"])
    history = keeper.semantic_history(case["key"])
    _check(len(history) >= 2, details, "history", len(history))
    _check(
        any(item.content == case["old"] and item.invalidated_at for item in history),
        details, "old_invalidated", True,
    )
    return details


def _case_duplicate(case: dict, keeper: MemoryKeeper) -> dict:
    keeper.upsert_semantic("fact:dup", case["content"], subject=case["subject"])
    keeper.upsert_semantic("fact:dup", case["content"], subject=case["subject"])
    active = [
        item for item in keeper.list_items("semantic")
        if item.key == "fact:dup" and item.is_valid()
    ]
    details = {"active": len(active)}
    _check(len(active) == 1, details, "one_active", len(active))
    return details


def main() -> int:
    try:
        engine = create_engine(DB_URL, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(text("select 1"))
        engine.dispose()
    except Exception as exc:  # noqa: BLE001
        print(f"SKIP: PostgreSQL unavailable ({type(exc).__name__}: {exc})")
        return 0

    schema = f"agent_memory_eval_{uuid.uuid4().hex[:8]}"
    repo = PostgresMemoryRepository(url=DB_URL, schema=schema)
    rows: list[dict] = []
    try:
        for index, case in enumerate(cases()):
            user = f"eval_{index}"
            keeper = MemoryKeeper(repo, user, CONFIG)
            try:
                kind = case["kind"]
                if kind == "retrieval":
                    details = _case_retrieval(case, keeper)
                elif kind == "gate":
                    details = _case_gate(case)
                elif kind == "consolidation":
                    details = _case_consolidation(case, keeper)
                elif kind == "contradiction":
                    details = _case_contradiction(case, keeper)
                elif kind == "duplicate":
                    details = _case_duplicate(case, keeper)
                else:
                    raise ValueError(f"unknown case kind: {kind}")
                passed = "failed" not in details
            except Exception as exc:  # noqa: BLE001
                details = {"error": f"{type(exc).__name__}: {exc}"}
                passed = False
            rows.append({
                "id": case["id"], "kind": case["kind"],
                "passed": passed, "details": details,
            })
            print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    finally:
        try:
            with repo._engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        finally:
            repo.close()

    passed = sum(1 for row in rows if row["passed"])
    summary = {
        "passed": passed,
        "total": len(rows),
        "pass_rate": round(passed / len(rows), 4) if rows else 0,
        "failed": [row["id"] for row in rows if not row["passed"]],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())