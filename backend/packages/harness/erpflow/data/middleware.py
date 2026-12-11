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

from .query import build_query_context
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

    def _retrieve_cards(self, context) -> list[dict[str, Any]]:
        queries = [context.canonical_query, *context.expanded_queries]
        merged: dict[str, dict[str, Any]] = {}

        def add(card: dict[str, Any]) -> None:
            key = str(card.get("text") or "")
            if not key:
                return
            existing = merged.get(key)
            if existing is None:
                merged[key] = dict(card)
                return
            # Same text from Qdrant + keyword: keep the richer score, and
            # let the keyword card fill fields the vector payload lacks.
            existing_score = float(existing.get("_vector_score") or 0.0)
            new_score = float(card.get("_vector_score") or 0.0)
            if new_score > existing_score:
                merged[key] = {**existing, **card}

        if self._retriever is not None:
            try:
                for q in queries:
                    for card in self._retriever.search_cards(q, top_k=20):
                        add(card)
            except Exception:
                # Qdrant 是可选增强；失败时回退到本地语义层。
                pass

        for q in queries:
            for card in self._catalog.search(q, top_k=20):
                add(card)

        for card in context.glossary:
            add(card)
        return list(merged.values())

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

    def _render_context(self, query: str) -> str:
        # Unit tests and lightweight callers may pass a render-only catalog.
        # Keep that old contract instead of forcing the full semantic layer.
        if not hasattr(self._catalog, "search"):
            return self._catalog.render(query, max_chars=self._max_chars)
        context = build_query_context(query, self._catalog, self._retriever)
        cards = self._retrieve_cards(context)
        examples = self._retrieve_examples(context)
        ranked = rerank(
            self._catalog,
            context.canonical_query,
            cards,
            target_tables=5,
        )
        if context.glossary:
            ranked["glossary"] = context.glossary
        return self._catalog.render_selected(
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