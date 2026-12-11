"""Conversation-history retrieval evaluation (no LLM required).

This evaluates the description that the main agent would pass to a data
subagent: current question + a compact conversation block.  It does not test
the memory store itself and does not call a real model.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import yaml

BACKEND_ROOT = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from erpflow.data import get_semantic_catalog  # noqa: E402
from erpflow.data.middleware import DataContextMiddleware  # noqa: E402
from erpflow.middlewares import delegation_context  # noqa: E402
from erpflow.prompts import get_prompt  # noqa: E402

CASES_PATH = Path(__file__).with_name("cases.yaml")


def load_cases() -> list[dict]:
    return yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))["cases"]


def build_task_text(case: dict) -> str:
    """Build the same description the main agent attaches to ``task``."""
    turns = case.get("turns") or []
    current = str(case["current"])
    if not turns:
        return current
    messages = [
        SimpleNamespace(
            type="human" if turn["role"] == "user" else "ai",
            content=turn["text"],
        )
        for turn in turns
    ]
    messages.append(SimpleNamespace(type="human", content=current))
    block = delegation_context._conversation_block({"messages": messages})
    return current + ("\n\n" + block if block else "")


def _needle(value) -> str:
    return str(value)


def evaluate(case: dict, middleware: DataContextMiddleware) -> dict:
    trace = middleware.build_trace(
        build_task_text(case),
        system_prompt=get_prompt("subagents/sql-analyst"),
    )
    expected = case.get("expected") or {}
    checks: dict[str, bool] = {}

    for text in expected.get("standalone_contains", []):
        checks[f"standalone:{text}"] = _needle(text) in trace["rewrite"]["standalone_query"]

    if "time_range" in expected:
        value = expected["time_range"]
        expected_range = None if value is None else [str(item) for item in value]
        checks["time_range"] = trace["rewrite"]["time_range"] == expected_range

    if "glossary_terms" in expected:
        actual = [item["term"] for item in trace["rewrite"]["glossary"]]
        checks["glossary"] = actual == expected["glossary_terms"]

    for table in expected.get("tables_include", []):
        checks[f"table:{table}"] = table in trace["rerank"]["selected_tables"]

    if "tables_max" in expected:
        checks["tables_max"] = len(trace["rerank"]["selected_tables"]) <= int(
            expected["tables_max"]
        )

    for text in expected.get("prompt_contains", []):
        checks[f"prompt:{text}"] = _needle(text) in trace["prompt"]["context"]

    for text in expected.get("prompt_forbidden", []):
        checks[f"prompt_not:{text}"] = _needle(text) not in trace["prompt"]["context"]

    return {
        "id": case["id"],
        "status": case.get("status", "active"),
        "reason": case.get("reason"),
        "checks": checks,
        "failed_checks": [name for name, ok in checks.items() if not ok],
        "trace": trace,
    }


def run(include_pending: bool = False) -> dict:
    catalog = get_semantic_catalog()
    middleware = DataContextMiddleware(catalog, None)
    results = []
    for case in load_cases():
        result = evaluate(case, middleware)
        if result["status"] == "pending" and not include_pending:
            result["result"] = "pending"
        else:
            result["result"] = "passed" if not result["failed_checks"] else "failed"
        results.append(result)

    counts = {
        name: sum(item["result"] == name for item in results)
        for name in ("passed", "failed", "pending")
    }
    return {"cases": results, "summary": counts}


def _compact(report: dict) -> dict:
    """Keep the result file reviewable; traces can be regenerated with --full."""
    return {
        **report,
        "cases": [
            {key: value for key, value in item.items() if key != "trace"}
            for item in report["cases"]
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="write JSON report to this path")
    parser.add_argument("--pretty", action="store_true")
    parser.add_argument(
        "--full",
        action="store_true",
        help="include retrieval traces (large)",
    )
    parser.add_argument(
        "--include-pending",
        action="store_true",
        help="evaluate pending cases too instead of just recording them",
    )
    args = parser.parse_args()
    report = run(include_pending=args.include_pending)
    payload = report if args.full else _compact(report)
    text = json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None, default=str)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    failed = [item["id"] for item in report["cases"] if item["result"] == "failed"]
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
