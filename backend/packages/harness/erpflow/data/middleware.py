"""把语义层上下文预加载到 sql-analyst 的系统提示词。

如果在子 Agent 里先让 LLM 调 ``list_tables`` / ``describe_table``，每条查询
会多出 2-3 次模型往返。这里在第一次模型调用前，根据用户问题检索相关
表/字段/指标/示例，直接注入 system prompt；工具仍然保留给复杂查询兜底。
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallResult,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import BaseMessage, SystemMessage

from .query import build_query_context, parse_recent_turns, strip_context_blocks
from .rerank import rerank
from .semantic import SemanticCatalog

_MARKER = "<!-- SQL_CONTEXT -->"


def _last_human_text(messages: list[BaseMessage] | None) -> str:
    for message in reversed(messages or []):
        if str(getattr(message, "type", "") or "") != "human":
            continue
        content = getattr(message, "content", "")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for block in content:
                if isinstance(block, str):
                    parts.append(block)
                elif isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
            return " ".join(parts)
    return ""


def _append_system_text(message: SystemMessage | None, text: str) -> SystemMessage:
    if message is None:
        return SystemMessage(content=text)

    content = message.content
    if isinstance(content, str):
        return SystemMessage(content=f"{content}\n\n{text}")
    if isinstance(content, list):
        return SystemMessage(
            content=[*content, {"type": "text", "text": f"\n\n{text}"}]
        )
    return SystemMessage(content=f"{content}\n\n{text}")


class SqlContextMiddleware(AgentMiddleware):
    """按问题注入语义层；同一轮只算一次。

    注释里原本写“同一 system prompt 只注入一次”，但 ``request.override`` 不写回
    state，子 Agent 的每次模型调用都会重新跑 Qdrant 检索。这里按人类消息做
    turn 级缓存，避免同一任务的多轮工具循环重复检索。
    """

    def __init__(
        self, catalog: SemanticCatalog, retriever=None, max_chars: int = 9000
    ) -> None:
        self._catalog = catalog
        self._retriever = retriever
        self._max_chars = max_chars
        self._cache: tuple[tuple[Any, ...], str] | None = None

    @property
    def name(self) -> str:
        return "SqlContextMiddleware"

    @staticmethod
    def _turn_key(messages: list[BaseMessage] | None) -> tuple[Any, ...]:
        humans = [
            m for m in (messages or [])
            if str(getattr(m, "type", "") or "") == "human"
        ]
        last = humans[-1] if humans else None
        text = getattr(last, "content", "") if last is not None else ""
        if not isinstance(text, str):
            text = str(text)
        return (len(humans), hash(text))

    def _retrieve_cards_with_trace(
        self, context
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        queries = [context.canonical_query, *context.expanded_queries]
        merged: dict[str, dict[str, Any]] = {}
        recall: dict[str, Any] = {
            "queries": queries,
            "qdrant": [],
            "keyword": [],
            "merged_count": 0,
        }

        def add(card: dict[str, Any], source: str, query: str) -> None:
            key = str(card.get("text") or "")
            if not key:
                return
            item = dict(card)
            item["_source"] = source
            item["_query"] = query
            existing = merged.get(key)
            if existing is None:
                merged[key] = item
                return
            existing_score = float(existing.get("_vector_score") or 0.0)
            new_score = float(item.get("_vector_score") or 0.0)
            if new_score > existing_score:
                merged[key] = {**existing, **item}

        if self._retriever is not None:
            try:
                for q in queries:
                    for card in self._retriever.search_cards(q, top_k=20):
                        recall["qdrant"].append(card)
                        add(card, "qdrant", q)
            except Exception:
                # Qdrant 是可选增强；失败时回退到本地语义层。
                pass

        for q in queries:
            for card in self._catalog.search(q, top_k=20):
                recall["keyword"].append(card)
                add(card, "keyword", q)

        for card in context.glossary:
            add(card, "glossary", context.canonical_query)

        recall["merged_count"] = len(merged)
        return list(merged.values()), recall

    def _retrieve_cards(self, context) -> list[dict[str, Any]]:
        return self._retrieve_cards_with_trace(context)[0]

    def _retrieve_examples(self, context) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        queries = [context.canonical_query, *context.expanded_queries]
        if self._retriever is not None:
            try:
                for q in queries:
                    for item in self._retriever.search_examples(q, top_k=3):
                        merged[str(item.get("question") or item.get("text") or "")] = item
            except Exception:
                pass
        for q in queries:
            for item in self._catalog.search_examples(q, top_k=3):
                merged[str(item.get("question") or "")] = item
        return [item for key, item in merged.items() if key][:2]

    def build_trace(
        self,
        task_text: str,
        *,
        system_prompt: str | None = None,
    ) -> dict[str, Any]:
        """Build the full retrieval trace used by tests/CLI.

        This intentionally does not call an LLM.  ``sql`` is null for retrieval
        traces; end-to-end tests can attach the generated SQL later.
        """
        if not hasattr(self._catalog, "search"):
            block = self._catalog.render(task_text, max_chars=self._max_chars)
            return {
                "backend": {
                    "vector": "none",
                    "vector_enabled": False,
                },
                "input": {
                    "raw_query": task_text,
                    "recent_turns": [],
                },
                "rewrite": {
                    "standalone_query": task_text,
                    "canonical_query": task_text,
                    "time_range": None,
                    "glossary": [],
                    "expanded_queries": [],
                },
                "recall": {},
                "rerank": {},
                "schema": {},
                "prompt": {
                    "context": block,
                    "context_chars": len(block),
                    "task_description": task_text,
                    "system_prompt": system_prompt,
                },
                "sql": None,
            }

        context = build_query_context(task_text, self._catalog, self._retriever)
        cards, recall = self._retrieve_cards_with_trace(context)
        examples = self._retrieve_examples(context)
        diagnostics: dict[str, Any] = {}
        ranked = rerank(
            self._catalog,
            context.canonical_query,
            cards,
            target_tables=5,
            diagnostics=diagnostics,
        )
        if context.glossary:
            ranked["glossary"] = context.glossary
        block = self._catalog.render_selected(
            context.canonical_query,
            tables=ranked["tables"],
            columns=ranked["columns"],
            metrics=ranked["metrics"],
            joins=ranked["joins"],
            glossary=ranked["glossary"],
            examples=examples,
            query_notes=context.notes(),
            max_chars=self._max_chars,
        )
        time_range = None
        if context.time_range:
            time_range = [
                context.time_range[0].isoformat(),
                context.time_range[1].isoformat(),
            ]
        full_system = system_prompt
        if system_prompt is not None:
            full_system = system_prompt.rstrip() + "\n\n" + block
        return {
            "backend": {
                "vector": type(self._retriever).__name__ if self._retriever else "none",
                "vector_enabled": self._retriever is not None,
                "state": getattr(self._retriever, "_warm_state", "n/a")
                if self._retriever is not None
                else "none",
            },
            "input": {
                "raw_query": strip_context_blocks(task_text) or task_text,
                "task_description": task_text,
                "recent_turns": [
                    {"role": role, "text": text}
                    for role, text in parse_recent_turns(task_text)
                ],
            },
            "rewrite": {
                "standalone_query": context.standalone_query,
                "canonical_query": context.canonical_query,
                "time_range": time_range,
                "glossary": context.glossary,
                "expanded_queries": context.expanded_queries,
            },
            "recall": recall,
            "rerank": {
                **diagnostics,
                "selected_tables": ranked["tables"],
                "selected_columns": [
                    f"{card.get('table')}.{card.get('column')}"
                    for card in ranked["columns"]
                    if card.get("table") and card.get("column")
                ],
                "metrics": [card.get("text", "") for card in ranked["metrics"]],
                "glossary": [card.get("term", "") for card in ranked["glossary"]],
                "examples": examples,
            },
            "schema": {
                "tables": ranked["tables"],
                "columns": ranked["columns"],
                "metrics": ranked["metrics"],
                "joins": ranked["joins"],
                "glossary": ranked["glossary"],
                "enums": ranked["enums"],
            },
            "prompt": {
                "context": block,
                "context_chars": len(block),
                "task_description": task_text,
                "system_prompt": full_system,
                "system_prompt_chars": len(full_system) if full_system else 0,
            },
            "sql": None,
        }

    def _render_context(self, query: str) -> str:
        # Unit tests and lightweight callers may pass a render-only catalog.
        # Keep that old contract instead of forcing the full semantic layer.
        return self.build_trace(query)["prompt"]["context"]

    def _inject(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        message = request.system_message
        existing = ""
        if message is not None:
            content = message.content
            if isinstance(content, str):
                existing = content
            elif isinstance(content, list):
                existing = " ".join(
                    str(block.get("text", ""))
                    for block in content
                    if isinstance(block, dict)
                )
        if _MARKER in existing:
            return request

        query = _last_human_text(request.messages)
        key = self._turn_key(request.messages)
        if self._cache is not None and self._cache[0] == key:
            context = self._cache[1]
        else:
            context = self._render_context(query)
            self._cache = (key, context)
        if not context:
            return request
        return request.override(
            system_message=_append_system_text(message, context)
        )

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelCallResult[Any]:
        return handler(self._inject(request))

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelCallResult[Any]:
        # fastembed / sentence-transformers 首次加载模型是阻塞操作，不能占事件循环。
        refreshed = await asyncio.to_thread(self._inject, request)
        return await handler(refreshed)


# The middleware now owns query understanding + retrieval + rerank, not just
# schema rendering. Keep the old class name for compatibility; the alias
# reflects its actual responsibility.
DataContextMiddleware = SqlContextMiddleware

__all__ = ["DataContextMiddleware", "SqlContextMiddleware"]