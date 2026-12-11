"""Execute fixed-SQL oracle cases against the seeded Mock ERP database.

This is the execution layer of the SQL eval: it does not call a model.  It
checks the data/schema facts that the generated SQL is expected to rely on,
plus the read-only guard.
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

from erpflow.config import (  # noqa: E402
    DATA_DB_SCHEMA,
    DATA_DB_URL,
    DATA_SQL_MAX_ROWS,
    DATA_SQL_TIMEOUT_SECONDS,
)
from erpflow.data.source import SqlAlchemySource  # noqa: E402
from erpflow.data.types import (  # noqa: E402
    SqlExecutionError,
    SqlValidationError,
)

CASES_PATH = Path(__file__).with_name("cases.yaml")
ERRORS = {
    "SqlValidationError": SqlValidationError,
    "SqlExecutionError": SqlExecutionError,
}


def load_cases() -> list[dict]:
    return yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))["cases"]


def evaluate(case: dict, source: SqlAlchemySource) -> dict:
    expected = case.get("expected") or {}
    expected_error = case.get("expected_error")
    checks: dict[str, bool] = {}
    error = None
    result = None
    try:
        result = source.query(case["sql"], max_rows=int(case.get("max_rows", 50)))
    except Exception as exc:  # noqa: BLE001 - classify below
        error = exc

    if expected_error:
        expected_type = ERRORS.get(expected_error)
        checks["expected_error"] = expected_type is not None and isinstance(
            error, expected_type
        )
    else:
        checks["no_error"] = error is None
        if result is not None:
            if "columns" in expected:
                checks["columns"] = result.columns == expected["columns"]
            if "rows" in expected:
                checks["rows"] = result.rows == expected["rows"]
            if "row_count" in expected:
                checks["row_count"] = result.row_count == expected["row_count"]
            checks["not_truncated"] = not result.truncated

    return {
        "id": case["id"],
        "passed": all(checks.values()),
        "checks": checks,
        "sql": case["sql"].strip(),
        "columns": result.columns if result is not None else None,
        "rows": result.rows if result is not None else None,
        "row_count": result.row_count if result is not None else None,
        "error": type(error).__name__ if error is not None else None,
        "error_message": str(error) if error is not None else None,
    }


def run(out: str | None = None) -> dict:
    source = SqlAlchemySource(
        DATA_DB_URL,
        schema=DATA_DB_SCHEMA,
        timeout_seconds=DATA_SQL_TIMEOUT_SECONDS,
        max_rows=DATA_SQL_MAX_ROWS,
    )
    try:
        cases = [evaluate(case, source) for case in load_cases()]
    finally:
        source.close()
    summary = {
        "passed": sum(item["passed"] for item in cases),
        "total": len(cases),
        "failed": [item["id"] for item in cases if not item["passed"]],
    }
    report = {
        "database": {"schema": DATA_DB_SCHEMA, "url_configured": bool(DATA_DB_URL)},
        "summary": summary,
        "cases": cases,
    }
    if out:
        Path(out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="write JSON report")
    parser.add_argument("--pretty", action="store_true")
    args = parser.parse_args()
    try:
        report = run(args.out)
    except Exception as exc:  # noqa: BLE001 - infrastructure failure
        print(f"SQL eval infrastructure error: {type(exc).__name__}: {exc}")
        raise SystemExit(2) from exc
    if args.out:
        print(f"wrote {args.out}")
    else:
        print(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2 if args.pretty else None,
            )
        )
    if report["summary"]["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
