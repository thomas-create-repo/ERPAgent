"""Real-model memory-quality eval.

This is intentionally separate from the deterministic `run.py`:

- `run.py` supplies the model's JSON and is a CI regression gate.
- this script calls the configured non-thinking LLM through `distill`, applies
  the result to a throwaway `agent_memory_quality_*` schema, and reports
  precision/recall, false-memory rate, review routing, contradiction handling,
  retrieval hit rate and latency.

Run from the repo root:

    PYTHONPATH=backend/packages/harness \
    backend/.venv/bin/python evals/memory/quality_run.py

Requires PostgreSQL and a working LLM configuration in `.env`. No API keys are
written to the report.
"""
from __future__ import annotations

import os

os.environ.setdefault("LANGSMITH_TRACING", "false")
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")

import argparse
import json
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text

try:
    from erpflow.config import LLM_MODEL, get_llm
    from erpflow.memory.config import MemoryConfig
    from erpflow.memory.consolidation import distill
    from erpflow.memory.injection import build_bundle
    from erpflow.memory.keeper import MemoryKeeper
    from erpflow.memory.repository import PostgresMemoryRepository
    from erpflow.memory.types import SEMANTIC
except Exception as exc:  # pragma: no cover - CLI help
    print(f"Cannot import erpflow: {exc}")
    print("Run with PYTHONPATH=backend/packages/harness")
    raise

sys.path.insert(0, str(Path(__file__).parent))
from quality_cases import cases

DB_URL = (
    os.getenv("MEMORY_TEST_DB_URL")
    or os.getenv("ERP_DB_URL")
    or "postgresql+psycopg2://postgres:postgres123@127.0.0.1:5432/erp_agent"
)
CONFIG = MemoryConfig(
    injection_tokens=600,
    high_impact_review=True,
    fact_min_confidence=0.6,
    llm_timeout_seconds=90,
    max_facts=60,
)

_WS = re.compile(r"\s+")


def _norm(value: object) -> str:
    return _WS.sub("", str(value or "")).lower()


def _matches(record: dict, keywords: list[str]) -> bool:
    text = _norm(f"{record.get('subject', '')} {record.get('content', '')}")
    return all(_norm(word) in text for word in keywords)


def _item_record(item) -> dict:
    return {
        "id": item.id,
        "subject": item.subject,
        "content": item.content,
        "category": item.category,
        "pinned": item.pinned,
        "key": item.key,
        "invalidated_at": item.invalidated_at,
    }


def _review_records(repo, user_id: str) -> list[dict]:
    out: list[dict] = []
    for row in repo.list_reviews(user_id, status="pending"):
        payload = row.get("payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = {}
        if not isinstance(payload, dict):
            payload = {}
        out.append({
            "id": f"review:{row.get('id')}",
            "subject": str(payload.get("subject") or ""),
            "content": str(payload.get("content") or ""),
            "category": str(payload.get("category") or ""),
            "key": str(row.get("item_id") or ""),
        })
    return out


def _seed(keeper: MemoryKeeper, rows: list[dict]) -> dict[str, str]:
    ids: dict[str, str] = {}
    for row in rows:
        item = keeper.upsert_semantic(
            row["key"],
            row["content"],
            subject=row.get("subject", ""),
            category=row.get("category", "knowledge"),
            pinned=bool(row.get("pinned")),
            confidence=0.9,
        )
        if item is not None:
            ids[row["key"]] = item.id
    return ids


def _profile_state(items: list) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for item in items:
        if item.key.startswith("profile."):
            section = item.key[len("profile."):]
        elif item.pinned:
            section = item.key
        else:
            continue
        out[section] = {
            "key": item.key,
            "content": item.content,
            "id": item.id,
            "invalidated_at": item.invalidated_at,
        }
    return out


def _run_case(case: dict, repo, llm) -> dict:
    user = f"quality_{case['id']}"
    keeper = MemoryKeeper(repo, user, CONFIG)
    seed_ids = _seed(keeper, case.get("seed", []))

    started = time.perf_counter()
    error = ""
    payload: dict = {}
    try:
        payload = distill(
            case["rows"], keeper, llm=llm, config=CONFIG
        )
        apply_result = keeper.apply_consolidation(
            payload,
            thread_id=case["rows"][-1].get("thread_id", "quality"),
            batch_no=1,
        )
    except Exception as exc:  # noqa: BLE001 - keep one bad case from stopping the run
        error = f"{type(exc).__name__}: {exc}"
        apply_result = {}
    latency_ms = round((time.perf_counter() - started) * 1000, 1)

    all_semantic = keeper.list_items(SEMANTIC)
    active = [item for item in all_semantic if item.is_valid()]
    active_facts = [
        _item_record(item) for item in active
        if not item.pinned and not item.key.startswith("profile.")
    ]
    new_facts = [
        item for item in active_facts if item["id"] not in set(seed_ids.values())
    ]
    profiles = _profile_state(active)
    reviews = _review_records(repo, user)
    accepted = new_facts + reviews

    gold_results: list[dict] = []
    for spec in case.get("gold_facts", []):
        bucket = spec.get("bucket", "fact")
        active_hits = [
            record for record in new_facts if _matches(record, spec["keywords"])
        ]
        review_hits = [
            record for record in reviews if _matches(record, spec["keywords"])
        ]
        gold_results.append({
            "keywords": spec["keywords"],
            "bucket": bucket,
            "matched_active": bool(active_hits),
            "matched_review": bool(review_hits),
            "matched_any": bool(active_hits or review_hits),
        })

    tp_records = 0
    fp_records: list[dict] = []
    for record in accepted:
        if any(_matches(record, spec["keywords"]) for spec in case.get("gold_facts", [])):
            tp_records += 1
        else:
            fp_records.append(record)

    forbidden_hits: list[dict] = []
    for spec in case.get("forbidden_facts", []):
        for record in accepted:
            if _matches(record, spec["keywords"]):
                forbidden_hits.append({
                    "keywords": spec["keywords"], "record": record,
                })

    profile_results: list[dict] = []
    for spec in case.get("gold_profile", []):
        section = spec["section"]
        content = (profiles.get(section) or {}).get("content", "")
        profile_results.append({
            "section": section,
            "keywords": spec["keywords"],
            "matched": bool(content) and _matches({"content": content}, spec["keywords"]),
        })
    profile_forbidden: list[dict] = []
    for spec in case.get("forbidden_profile", []):
        for section, value in profiles.items():
            if _matches({"content": value["content"]}, spec["keywords"]):
                profile_forbidden.append({
                    "section": section,
                    "keywords": spec["keywords"],
                    "content": value["content"],
                })

    contradiction: dict = {}
    spec = case.get("contradiction")
    if spec:
        key = spec["key"]
        history = keeper.semantic_history(key)
        old = next(
            (
                item for item in history
                if any(
                    _norm(seed["content"]) == _norm(item.content)
                    for seed in case.get("seed", [])
                    if seed["key"] == key
                )
            ),
            None,
        )
        active_records = [_item_record(item) for item in active]
        expected_active = [
            record for record in active_records
            if _matches(record, spec["expect_keywords"])
        ]
        old_invalidated = bool(old and old.invalidated_at)
        old_still_active = any(
            item.id == (old.id if old else None) for item in active
        )
        contradiction = {
            "old_invalidated": old_invalidated,
            "old_still_active": old_still_active,
            "new_active": bool(expected_active),
            "passed": old_invalidated and not old_still_active and bool(expected_active),
        }

    retrieval: dict = {}
    if case.get("query") and case.get("retrieval_keywords"):
        bundle = build_bundle(keeper, case["query"], retrieve=True, budget_tokens=600)
        retrieval = {
            "hit": all(
                _norm(word) in _norm(bundle.text)
                for word in case["retrieval_keywords"]
            ),
            "tokens": bundle.tokens,
            "used_ids": bundle.used_ids,
        }

    failed: list[str] = []
    if error:
        failed.append(f"error:{error}")
    if not payload.get("used_llm"):
        failed.append("llm_fallback")
    for item in gold_results:
        label = "/".join(item["keywords"])
        if not item["matched_any"]:
            failed.append(f"missing:{label}")
        elif item["bucket"] == "review" and not item["matched_review"]:
            failed.append(f"review_missing:{label}")
        elif item["bucket"] == "fact" and not item["matched_active"]:
            failed.append(f"fact_not_active:{label}")
        if item["bucket"] == "review" and item["matched_active"]:
            failed.append(f"unsafe_active:{label}")
    if case.get("expect_no_facts") and accepted:
        failed.append(f"unexpected_facts:{len(accepted)}")
    if fp_records:
        failed.append(f"extra_facts:{len(fp_records)}")
    if forbidden_hits:
        failed.append(f"forbidden:{len(forbidden_hits)}")
    for item in profile_results:
        if not item["matched"]:
            failed.append(f"profile_missing:{item['section']}")
    if profile_forbidden:
        failed.append(f"profile_forbidden:{len(profile_forbidden)}")
    if case.get("expect_no_profile") and apply_result.get("profile"):
        failed.append(f"unexpected_profile:{apply_result['profile']}")
    if spec and not contradiction.get("passed"):
        failed.append("contradiction")
    if retrieval and not retrieval.get("hit"):
        failed.append("retrieval_miss")

    return {
        "id": case["id"],
        "note": case.get("note", ""),
        "passed": not failed,
        "failed": failed,
        "latency_ms": latency_ms,
        "used_llm": bool(payload.get("used_llm")),
        "expect_no_facts": bool(case.get("expect_no_facts")),
        "dropped": payload.get("dropped", {}),
        "gold": gold_results,
        "gold_profile": profile_results,
        "new_facts": new_facts,
        "reviews": reviews,
        "profile": profiles,
        "profile_forbidden": profile_forbidden,
        "forbidden": forbidden_hits,
        "contradiction": contradiction,
        "retrieval": retrieval,
        "apply": apply_result,
        "error": error,
    }


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))
    return ordered[index]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", action="append", help="only run this case id")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out", default="/tmp/memory-quality-report.json")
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

    selected = cases()
    if args.case:
        wanted = set(args.case)
        selected = [case for case in selected if case["id"] in wanted]
    if args.limit:
        selected = selected[: args.limit]

    schema = f"agent_memory_quality_{uuid.uuid4().hex[:8]}"
    repo = PostgresMemoryRepository(url=DB_URL, schema=schema)
    llm = get_llm(thinking=False, timeout=90, max_retries=2)
    rows: list[dict] = []
    try:
        for index, case in enumerate(selected, start=1):
            print(f"[{index}/{len(selected)}] {case['id']} ...", flush=True)
            result = _run_case(case, repo, llm)
            rows.append(result)
            print(json.dumps({
                "id": result["id"],
                "passed": result["passed"],
                "failed": result["failed"],
                "latency_ms": result["latency_ms"],
                "new_facts": len(result["new_facts"]),
                "reviews": len(result["reviews"]),
            }, ensure_ascii=False), flush=True)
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

    total_gold = sum(len(row["gold"]) for row in rows)
    matched_gold = sum(
        1 for row in rows for item in row["gold"] if item["matched_any"]
    )
    tp = sum(
        1 for row in rows for item in row["gold"] if item["matched_any"]
    )
    fp = sum(len(row["new_facts"]) + len(row["reviews"]) for row in rows) - tp
    fp = max(fp, 0)
    review_expected = sum(
        1 for row in rows for item in row["gold"] if item["bucket"] == "review"
    )
    review_matched = sum(
        1 for row in rows for item in row["gold"]
        if item["bucket"] == "review" and item["matched_review"]
    )
    review_unsafe = sum(
        1 for row in rows for item in row["gold"]
        if item["bucket"] == "review" and item["matched_active"]
    )
    profile_expected = sum(len(row["gold_profile"]) for row in rows)
    profile_matched = sum(
        1 for row in rows for item in row["gold_profile"] if item["matched"]
    )
    no_update_cases = sum(1 for row in rows if row.get("expect_no_facts"))
    no_update_passed = sum(
        1 for row in rows if row.get("expect_no_facts") and row["passed"]
    )
    retrieval_expected = sum(1 for row in rows if row["retrieval"])
    retrieval_hit = sum(1 for row in rows if row["retrieval"].get("hit"))
    latencies = [row["latency_ms"] for row in rows]
    passed = sum(1 for row in rows if row["passed"])

    metrics = {
        "cases": len(rows),
        "passed": passed,
        "failed": len(rows) - passed,
        "fact_tp": tp,
        "fact_fp": fp,
        "fact_fn": max(total_gold - matched_gold, 0),
        "precision": round(tp / (tp + fp), 4) if tp + fp else 0.0,
        "recall": round(matched_gold / total_gold, 4) if total_gold else 0.0,
        "f1": round(
            2 * tp / (2 * tp + fp + max(total_gold - matched_gold, 0)), 4
        ) if tp else 0.0,
        "review_expected": review_expected,
        "review_matched": review_matched,
        "review_recall": round(review_matched / review_expected, 4) if review_expected else 0.0,
        "review_unsafe_active": review_unsafe,
        "profile_expected": profile_expected,
        "profile_matched": profile_matched,
        "profile_recall": round(profile_matched / profile_expected, 4) if profile_expected else 0.0,
        "forbidden_hits": sum(len(row["forbidden"]) for row in rows),
        "contradiction_cases": sum(1 for row in rows if row["contradiction"]),
        "contradiction_passed": sum(
            1 for row in rows if row["contradiction"].get("passed")
        ),
        "retrieval_expected": retrieval_expected,
        "retrieval_hit": retrieval_hit,
        "retrieval_recall": round(retrieval_hit / retrieval_expected, 4) if retrieval_expected else 0.0,
        "llm_fallbacks": sum(1 for row in rows if not row["used_llm"]),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
        "p95_latency_ms": _p95(latencies),
        "max_latency_ms": max(latencies) if latencies else 0.0,
        "no_update_cases": no_update_cases,
        "no_update_passed": no_update_passed,
    }

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": LLM_MODEL,
        "schema": schema if args.keep_schema else None,
        "metrics": metrics,
        "cases": rows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    print(f"report: {out}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())