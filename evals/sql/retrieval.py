"""SQL retrieval baseline: query -> schema/prompt, without an LLM.

The 12 cases here are the existing single-turn SQL baseline.  They check that
the SQL subagent receives the right tables/columns/metrics before a model is
involved.  SQL generation is not tested here.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

BACKEND_ROOT = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from erpflow.data import get_semantic_catalog  # noqa: E402
from erpflow.data.middleware import DataContextMiddleware  # noqa: E402
from erpflow.prompts import get_prompt  # noqa: E402

CASES_PATH = Path(__file__).with_name("retrieval_cases.yaml")


def load_cases() -> list[dict]:
    return yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))["cases"]


def evaluate(case: dict, middleware: DataContextMiddleware) -> dict:
    trace = middleware.build_trace(
        case["query"],
        system_prompt=get_prompt("subagents/sql-analyst"),
    )
    expected = case["expected"]
    checks: dict[str, bool] = {}
    checks["raw_query"] = trace["input"]["raw_query"] == case["query"]
    checks["standalone"] = bool(trace["rewrite"]["standalone_query"])
    checks["recall"] = trace["recall"]["merged_count"] > 0
    checks["sql_placeholder"] = trace["sql"] is None

    if "time_range" in expected:
        value = expected["time_range"]
        expected_range = None if value is None else [str(item) for item in value]
        checks["time_range"] = trace["rewrite"]["time_range"] == expected_range
    if expected.get("time_range_present"):
        checks["time_range_present"] = trace["rewrite"]["time_range"] is not None

    if "glossary_terms" in expected:
        actual = [item["term"] for item in trace["rewrite"]["glossary"]]
        checks["glossary"] = actual == expected["glossary_terms"]

    for table in expected.get("tables_include", []):
        checks[f"table:{table}"] = table in trace["rerank"]["selected_tables"]
    checks["tables_max"] = len(trace["rerank"]["selected_tables"]) <= int(
        expected.get("tables_max", 5)
    )
    for column in expected.get("columns_include", []):
        checks[f"column:{column}"] = column in trace["rerank"]["selected_columns"]
    for column in expected.get("columns_exclude", []):
        checks[f"column_not:{column}"] = column not in trace["rerank"]["selected_columns"]
    for metric in expected.get("metrics_include", []):
        checks[f"metric:{metric}"] = any(
            metric in text for text in trace["rerank"]["metrics"]
        )
    for text in expected.get("prompt_contains", []):
        checks[f"prompt:{text}"] = str(text) in trace["prompt"]["context"]
    for text in expected.get("prompt_forbidden", []):
        checks[f"prompt_not:{text}"] = str(text) not in trace["prompt"]["context"]

    return {
        "id": case["id"],
        "query": case["query"],
        "passed": all(checks.values()),
        "checks": checks,
        "failed_checks": [name for name, ok in checks.items() if not ok],
        "standalone_query": trace["rewrite"]["standalone_query"],
        "time_range": trace["rewrite"]["time_range"],
        "tables": trace["rerank"]["selected_tables"],
        "columns": trace["rerank"]["selected_columns"],
        "prompt_chars": trace["prompt"]["context_chars"],
    }


def run() -> dict:
    catalog = get_semantic_catalog()
    middleware = DataContextMiddleware(catalog, None)
    cases = [evaluate(case, middleware) for case in load_cases()]
    return {
        "summary": {
            "passed": sum(item["passed"] for item in cases),
            "total": len(cases),
            "failed": [item["id"] for item in cases if not item["passed"]],
        },
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="write JSON report")
    parser.add_argument("--pretty", action="store_true")
    args = parser.parse_args()
    report = run()
    text = json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    if report["summary"]["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
