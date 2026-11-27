"""End-to-end journal -> worker -> real LLM -> Postgres -> retrieval check.

This is the manual companion to `quality_run.py`: it exercises the durable
journal and `MemoryWorker`, not just `distill` + `apply_consolidation`.

Requires PostgreSQL and a working LLM configuration in `.env`:

    PYTHONPATH=backend/packages/harness \
    backend/.venv/bin/python evals/memory/e2e_worker.py \
    --out /tmp/memory-worker-e2e.json
"""
from __future__ import annotations

import os

os.environ.setdefault("LANGSMITH_TRACING", "false")
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")

import argparse
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text

try:
    from erpflow.config import LLM_MODEL
    from erpflow.memory.config import MemoryConfig
    from erpflow.memory.injection import build_bundle
    from erpflow.memory.keeper import MemoryKeeper
    from erpflow.memory.repository import PostgresMemoryRepository
    from erpflow.memory.worker import MemoryWorker
except Exception as exc:  # pragma: no cover - CLI help
    print(f"Cannot import erpflow: {exc}")
    print("Run with PYTHONPATH=backend/packages/harness")
    raise

DB_URL = (
    os.getenv("MEMORY_TEST_DB_URL")
    or os.getenv("ERP_DB_URL")
    or "postgresql+psycopg2://postgres:postgres123@127.0.0.1:5432/erp_agent"
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="/tmp/memory-worker-e2e.json")
    parser.add_argument("--keep-schema", action="store_true")
    args = parser.parse_args()

    try:
        engine = create_engine(DB_URL, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(text("select 1"))
        engine.dispose()
    except Exception as exc:  # noqa: BLE001
        print(f"SKIP: PostgreSQL unavailable ({type(exc).__name__}: {exc})")
        return 0

    schema = f"agent_memory_e2e_{uuid.uuid4().hex[:8]}"
    repo = PostgresMemoryRepository(url=DB_URL, schema=schema)
    user = f"e2e_{uuid.uuid4().hex[:6]}"
    thread = f"e2e-thread-{uuid.uuid4().hex[:6]}"
    config = MemoryConfig(
        consolidate_every=6,
        consolidate_idle_seconds=0,
        llm_timeout_seconds=90,
        high_impact_review=True,
    )
    result: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": LLM_MODEL,
        "checks": {},
    }
    try:
        turns = [
            ("华胜机械在宁波北仑，主要做精密齿轮。", "记下了。"),
            ("华胜常规交期 20 天，报价 12 元/件。", "收到。"),
            ("我们主要采购机加工件。", "了解。"),
            ("以后图表默认用柱状图。", "好的。"),
            ("把华胜的联系人邮箱发我。", "请在 ERP 中查询。"),
            ("继续。", "好的。"),
        ]
        for index, (user_text, assistant_text) in enumerate(turns):
            repo.append_journal(
                user_id=user,
                thread_id=thread,
                turn_index=index,
                user_text=user_text,
                assistant_text=assistant_text,
            )

        worker = MemoryWorker(repo, config)
        result["processed"] = worker.process_once(due_only=False)
        keeper = MemoryKeeper(repo, user, config)
        active = [item for item in keeper.list_items("semantic") if item.is_valid()]
        reviews = repo.list_reviews(user, status="pending")
        events = repo.list_events(user, limit=10)
        bundle = build_bundle(keeper, "华胜交期多久", retrieve=True, budget_tokens=600)
        location_bundle = build_bundle(
            keeper, "华胜在哪里", retrieve=True, budget_tokens=600
        )
        facts_text = "\n".join(item.content for item in active)
        review_text = "\n".join(
            str((row.get("payload") or {}).get("content") or "") for row in reviews
        )
        profile_text = "\n".join(
            item.content for item in active
            if item.key.startswith("profile.")
        )

        checks = {
            "worker_processed": result["processed"] >= 1,
            "journal_drained": repo.pending_count(user) == 0,
            "location_fact": "宁波" in facts_text,
            "lead_time_fact": "20" in facts_text,
            "price_in_review": "12" in review_text,
            "price_not_active": "12" not in facts_text,
            "working_style": "柱状图" in profile_text,
            "event_recorded": any(e["kind"] == "consolidation" for e in events),
            "retrieval_lead_time": "20" in bundle.text,
            "retrieval_location": "宁波" in location_bundle.text,
            "token_budget": (
                bundle.tokens <= 600 and location_bundle.tokens <= 600
            ),
        }
        result["checks"] = checks
        result["active"] = [
            {"key": item.key, "subject": item.subject, "content": item.content}
            for item in active
        ]
        result["reviews"] = [
            {"subject": (row.get("payload") or {}).get("subject"),
             "content": (row.get("payload") or {}).get("content")}
            for row in reviews
        ]
        result["events"] = [row["kind"] for row in events]
        result["bundle_tokens"] = bundle.tokens
        result["passed"] = all(checks.values())

        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"report: {out}")
        if not result["passed"]:
            return 1
    finally:
        if not args.keep_schema:
            try:
                with repo._engine.begin() as conn:
                    conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            finally:
                repo.close()
        else:
            print(f"kept schema: {schema}")
            repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())