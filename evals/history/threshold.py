"""Measure the current conversation-window threshold.

This is an experiment, not a pass/fail test.  It answers one question:

    At which window size does the first turn's entity disappear from the
    description that the data subagent receives?

Run after the context-management agent has landed its interface; the numbers
below are only a baseline for the current implementation.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from erpflow.data import get_semantic_catalog  # noqa: E402
from erpflow.data.query import build_query_context  # noqa: E402
from erpflow.middlewares import delegation_context  # noqa: E402


def _message(role: str, text: str) -> SimpleNamespace:
    return SimpleNamespace(type="human" if role == "user" else "ai", content=text)


def _conversation(n_messages: int, *, long_assistant: bool = False):
    first = "P-0104 用于哪些车型"
    messages = [_message("user", first)]
    turns = [("user", first)]
    index = 0
    while len(messages) < n_messages - 1:
        index += 1
        if index % 2:
            text = f"第{index}轮追问：那采购金额呢？"
            role = "user"
        else:
            text = f"第{index}轮回答：已查询并返回结果。"
            role = "assistant"
            if long_assistant:
                text = ("补充说明：" + "很长的历史说明" * 80 + " P-0104")[:900]
        messages.append(_message(role, text))
        turns.append((role, text))
    current = "那库存呢？"
    messages.append(_message("user", current))
    turns.append(("user", current))
    return {"messages": messages}, turns, current


def probe(
    n_messages: int,
    *,
    window: int | None = None,
    long_assistant: bool = False,
) -> dict:
    state, turns, current = _conversation(
        n_messages, long_assistant=long_assistant
    )
    previous = delegation_context._MAX_TURNS
    effective_window = window or previous
    try:
        delegation_context._MAX_TURNS = effective_window
        block = delegation_context._conversation_block(state)
    finally:
        delegation_context._MAX_TURNS = previous

    task = current + ("\n\n" + block if block else "")
    context = build_query_context(task, get_semantic_catalog())
    return {
        "history_messages": len(turns),
        "window": effective_window,
        "block_messages": block.count("\n用户:") + block.count("\n助手:"),
        "has_first_entity_in_block": "P-0104" in block,
        "has_first_entity_in_standalone": "P-0104" in context.standalone_query,
        "standalone_query": context.standalone_query,
        "block_chars": len(block),
        "long_assistant": long_assistant,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="write JSON report")
    parser.add_argument("--pretty", action="store_true")
    args = parser.parse_args()
    report = {
        "current_settings": {
            "MAX_TURNS": delegation_context._MAX_TURNS,
            "MAX_TURN_CHARS": delegation_context._MAX_TURN_CHARS,
        },
        "history_lengths_at_window_6": [
            probe(n) for n in (6, 7, 8, 10, 12)
        ],
        "window_sizes_at_history_12": [
            probe(12, window=n) for n in (6, 8, 10, 12)
        ],
        "long_assistant_at_window_6": probe(8, long_assistant=True),
        "note": (
            "这是当前实现的行为快照，不是阈值应该多少的建议。"
            "上下文管理接口稳定后，用同一脚本重跑并比较。"
        ),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
