"""查询结果 Store 持久化 + 进程内后端装配的测试。

需要一个可连的 PostgreSQL（docker compose 里的 ERP_pg）；连不上就跳过。
"""
from __future__ import annotations

import pytest

from app.services.langgraph_adapter import split_event
from erpflow.data.results import TTL_MINUTES, QueryResultStore
from erpflow.data.types import QueryResult
from erpflow.runtime_context import bind_runtime, get_current_store, reset_runtime
from erpflow.store import close_store, get_store

USER = "test-query-result-store"
THREAD = "thread-query-result-store"


@pytest.fixture(scope="module")
def store():
    candidate = get_store()
    if type(candidate).__name__ != "PostgresStore":
        pytest.skip("Postgres store unavailable")
    yield candidate
    close_store()


def _result() -> QueryResult:
    return QueryResult(
        sql="SELECT id FROM parts LIMIT 2",
        columns=["id"],
        rows=[[1], [2]],
        row_count=2,
    )


def test_ttl_is_in_minutes():
    # LangGraph Store 的 ttl 单位是分钟，24 小时 = 1440。
    assert TTL_MINUTES == 24 * 60


def test_put_persists_into_store(store):
    tokens = bind_runtime(USER, store)
    try:
        qs = QueryResultStore(thread_id=THREAD)
        result_id = qs.put(_result(), question="零件")
        saved = store.get(qs.namespace, result_id)
        assert saved is not None
        assert saved.value["row_count"] == 2
        assert saved.value["rows"] == [[1], [2]]
        assert saved.value["question"] == "零件"
    finally:
        reset_runtime(tokens)


def test_get_reads_back_with_paging(store):
    tokens = bind_runtime(USER, store)
    try:
        qs = QueryResultStore(thread_id=THREAD)
        result_id = qs.put(_result())
        page = qs.get(result_id, offset=1, limit=1)
        assert page is not None
        assert page["rows"] == [[2]]
    finally:
        reset_runtime(tokens)


def test_without_store_falls_back_and_logs():
    tokens = bind_runtime(USER, None)
    try:
        assert get_current_store() is None
        qs = QueryResultStore(thread_id=THREAD + "-fallback")
        result_id = qs.put(_result())
        # 进程内兜底仍然能读回
        assert qs.get(result_id) is not None
    finally:
        reset_runtime(tokens)


def test_runtime_binding_prefers_own_store(store):
    """框架注入的 runtime.store 不能覆盖构建图时传入的 Postgres store。"""
    from langgraph.store.memory import InMemoryStore

    from erpflow.middlewares.runtime_binding import RuntimeBindingMiddleware

    middleware = RuntimeBindingMiddleware(user_id=USER, store=store)
    request = type(
        "Req",
        (),
        {"runtime": type("Runtime", (), {"store": InMemoryStore()})()},
    )()
    runtime_tokens, _ = middleware._bind(request)
    try:
        assert get_current_store() is store
    finally:
        from erpflow.backends.sandbox_holder import reset_sandbox

        reset_sandbox(_)
        reset_runtime(runtime_tokens)


class _FakeStream:
    def __init__(self, items):
        self._items = list(items)

    async def __aiter__(self):
        for item in self._items:
            yield item


async def _collect(stream):
    return [item async for item in stream]


def test_inprocess_stream_is_adapted():
    import asyncio

    from app.services.chat_stream import _adapt_inprocess_stream

    stream = _FakeStream(
        [
            ((), "values", {"phase": "planning"}),
            (("analyst:1",), "values", {"phase": "executing"}),
            (("analyst:1",), "messages", ("chunk", {"langgraph_node": "agent"})),
        ]
    )
    adapted = asyncio.run(_collect(_adapt_inprocess_stream(stream)))
    assert adapted[0][1] == "values"
    assert adapted[0][0] == []
    assert adapted[1][0] == ["analyst:1"]
    # messages 统一成 [message, metadata]
    assert adapted[2][2][0] == "chunk"


def test_inprocess_event_names_match_server_shape():
    assert split_event("values|analyst:1") == ("values", ["analyst:1"])
    assert split_event("messages") == ("messages", [])


def test_gateway_defaults_to_local_backend():
    from app.gateway.config import DEFAULT_AGENT_BACKEND

    assert DEFAULT_AGENT_BACKEND == "local"