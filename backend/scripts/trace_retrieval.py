"""Print a full retrieval trace for one data question.

This is a retrieval-only trace: it does not call the SQL model.  The ``sql``
field is null by design; end-to-end SQL tests are a separate layer.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

# Allow running from the backend directory or the repository root.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from erpflow.data import get_data_retriever, get_semantic_catalog  # noqa: E402
from erpflow.data.middleware import DataContextMiddleware  # noqa: E402
from erpflow.prompts import get_prompt  # noqa: E402


def _send_logs_to_stderr() -> None:
    """Keep stdout machine-readable JSON."""
    from erpflow.log_utils import JSONFormatter

    for name in ("agent", "mcp", "sandbox", "web", "middleware"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JSONFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)


def main() -> None:
    _send_logs_to_stderr()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="用户原始问题")
    parser.add_argument("--out", help="输出 JSON 路径；默认打印到 stdout")
    parser.add_argument(
        "--no-vector",
        action="store_true",
        help="只用关键词召回；不加载 Qdrant/embedding",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="JSON 缩进输出（默认紧凑）",
    )
    parser.add_argument(
        "--wait-vector",
        action="store_true",
        help="等待 embedding 预热完成；否则 loading 期间回退关键词",
    )
    args = parser.parse_args()

    catalog = get_semantic_catalog()
    retriever = None if args.no_vector else get_data_retriever()
    if retriever is not None and args.wait_vector:
        deadline = time.monotonic() + 240
        while getattr(retriever, "_warm_state", "ready") == "loading":
            if time.monotonic() >= deadline:
                print("warning: embedding warmup timed out; using keyword fallback", file=sys.stderr)
                break
            time.sleep(2)
        if getattr(retriever, "_warm_state", "ready") == "failed":
            print("warning: embedding warmup failed; using keyword fallback", file=sys.stderr)
    middleware = DataContextMiddleware(catalog, retriever)
    trace = middleware.build_trace(
        args.query,
        system_prompt=get_prompt("subagents/sql-analyst"),
    )
    text = json.dumps(
        trace,
        ensure_ascii=False,
        indent=2 if args.pretty else None,
        default=str,
    )
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
