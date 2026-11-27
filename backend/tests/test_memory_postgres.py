"""PostgreSQL integration tests for Memory V2.

Skipped automatically when no PostgreSQL is reachable. Point them at a test
database with ``MEMORY_TEST_DB_URL`` (or reuse ``ERP_DB_URL``):

    MEMORY_TEST_DB_URL=postgresql+psycopg2://postgres:postgres123@127.0.0.1:5432/erp_agent \
        pytest tests/test_memory_postgres.py -q

Each run uses a throwaway schema and drops it afterwards.
"""
from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from erpflow.memory import namespaces as ns
from erpflow.memory.keeper import MemoryKeeper
from erpflow.memory.repository import PostgresMemoryRepository
from erpflow.memory.types import SEMANTIC

DB_URL = (
    os.getenv("MEMORY_TEST_DB_URL")
    or os.getenv("ERP_DB_URL")
    or "postgresql+psycopg2://postgres:postgres123@127.0.0.1:5432/erp_agent"
)


def _pg_available() -> bool:
    try:
        engine = create_engine(DB_URL, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def repo():
    if not _pg_available():
        pytest.skip(f"PostgreSQL unavailable at {DB_URL}")
    schema = f"agent_memory_test_{uuid.uuid4().hex[:8]}"
    repository = PostgresMemoryRepository(url=DB_URL, schema=schema)
    yield repository
    try:
        with repository._engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    finally:
        repository.close()


def _user() -> str:
    return f"u_{uuid.uuid4().hex[:8]}"


def test_chinese_full_text_search(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.upsert_semantic(
        "fact:huasheng",
        "华胜机械的交期偏长，近两次都超过 20 天。",
        subject="华胜机械",
        category="supplier",
        confidence=0.8,
    )

    hits = keeper.search("华胜交期怎么样")
    assert [item.subject for item, _ in hits] == ["华胜机械"]
    assert hits[0][0].search_terms


def test_empty_query_returns_nothing_not_recent(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.upsert_semantic("fact:x", "华胜机械交期很长", subject="华胜机械")
    assert keeper.search("!!!") == []


def test_invalidated_version_is_not_retrieved(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.upsert_semantic("preferred_chart_type", "pie")
    keeper.upsert_semantic("preferred_chart_type", "bar")

    hits = keeper.search("图表偏好")
    contents = {item.content for item, _ in hits}
    assert "bar" in contents
    assert "pie" not in contents


def test_only_one_active_semantic_key_at_db_level(repo):
    user = _user()
    first = {
        "id": "sem_first",
        "type": SEMANTIC,
        "key": "same-key",
        "content": "版本一",
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    repo.put((ns.ROOT, user, SEMANTIC), "sem_first", first)

    second = dict(first, id="sem_second", content="版本二")
    with pytest.raises(IntegrityError):
        repo.put((ns.ROOT, user, SEMANTIC), "sem_second", second)


def test_revision_trigger_bumps_on_write(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    before = keeper.revision()
    keeper.upsert_semantic("preferred_currency", "CNY")
    after = keeper.revision()
    assert after == before + 1


def test_journal_claim_is_disjoint_and_durable(repo):
    user = _user()
    ids = [
        repo.append_journal(
            user_id=user,
            thread_id="t1",
            turn_index=i,
            user_text=f"第 {i} 轮",
            assistant_text="好的",
        )
        for i in range(3)
    ]
    assert repo.pending_count(user) == 3

    first = repo.claim_journal(user, "worker-a", limit=2)
    second = repo.claim_journal(user, "worker-b", limit=3)
    first_ids = {row["id"] for row in first}
    second_ids = {row["id"] for row in second}
    assert first_ids and second_ids
    assert first_ids.isdisjoint(second_ids)
    assert first_ids | second_ids == set(ids)

    repo.mark_consolidated(user, list(ids))
    assert repo.pending_count(user) == 0
    assert repo.claim_journal(user, "worker-c", limit=10) == []


def test_concurrent_semantic_upserts_keep_one_active(repo):
    user = _user()

    def write(index: int) -> None:
        repo.upsert_semantic_atomic(
            user,
            "concurrent-key",
            f"并发版本 {index}",
            new_id=f"sem_concurrent_{index}",
            subject="并发测试",
            category="knowledge",
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(16)))

    keeper = MemoryKeeper(repo, user)
    items = [
        item for item in keeper.list_items(SEMANTIC)
        if item.key == "concurrent-key"
    ]
    active = [item for item in items if item.is_valid()]
    assert len(items) == 16
    assert len(active) == 1
    assert sum(1 for item in items if item.invalidated_at) == 15


def test_concurrent_journal_claims_are_disjoint(repo):
    user = _user()
    ids = {
        repo.append_journal(
            user_id=user,
            thread_id="t-concurrent",
            turn_index=index,
            user_text=f"并发第 {index} 轮",
            assistant_text="好的",
        )
        for index in range(20)
    }

    def drain(worker_id: str) -> list[str]:
        claimed: list[str] = []
        while True:
            rows = repo.claim_journal(user, worker_id, limit=3)
            if not rows:
                return claimed
            claimed.extend(str(row["id"]) for row in rows)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(drain, [f"worker-{i}" for i in range(4)]))

    claimed_ids = [item for batch in results for item in batch]
    assert len(claimed_ids) == len(set(claimed_ids)) == 20
    assert set(claimed_ids) == ids
    repo.mark_consolidated(user, claimed_ids)
    assert repo.pending_count(user) == 0


def test_postgres_user_isolation(repo):
    user_a, user_b = _user(), _user()
    keeper_a = MemoryKeeper(repo, user_a)
    keeper_b = MemoryKeeper(repo, user_b)
    keeper_a.upsert_semantic(
        "same-key", "A 的机密交期是 20 天", subject="A 供应商",
        category="supplier", confidence=0.9,
    )
    keeper_b.upsert_semantic(
        "same-key", "B 的机密交期是 45 天", subject="B 供应商",
        category="supplier", confidence=0.9,
    )

    hits_a = keeper_a.search("机密交期")
    hits_b = keeper_b.search("机密交期")
    assert [item.content for item, _ in hits_a] == ["A 的机密交期是 20 天"]
    assert [item.content for item, _ in hits_b] == ["B 的机密交期是 45 天"]
    assert all(item.subject == "A 供应商" for item, _ in hits_a)
    assert all(item.subject == "B 供应商" for item, _ in hits_b)

    assert all(row["user_id"] == user_a for row in repo.list_items(user_a))
    assert all(row["user_id"] == user_b for row in repo.list_items(user_b))


def test_memory_survives_repository_reopen(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    item = keeper.upsert_semantic(
        "fact:reopen", "华胜机械位于宁波北仑", subject="华胜机械",
        category="supplier", confidence=0.9,
    )
    assert item is not None

    reopened = PostgresMemoryRepository(url=DB_URL, schema=repo._schema)
    try:
        reloaded = MemoryKeeper(reopened, user).get_any(item.id)
        assert reloaded is not None
        assert reloaded.content == "华胜机械位于宁波北仑"
        assert MemoryKeeper(reopened, user).search("华胜在哪")[0][0].id == item.id
    finally:
        reopened.close()


def test_journal_cleanup_removes_only_consolidated_rows(repo):
    user = _user()
    consolidated = repo.append_journal(
        user_id=user, thread_id="t-clean", turn_index=1,
        user_text="已整合", assistant_text="好的",
    )
    pending = repo.append_journal(
        user_id=user, thread_id="t-clean", turn_index=2,
        user_text="未整合", assistant_text="好的",
    )
    repo.mark_consolidated(user, [consolidated])
    with repo._engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE {repo._schema}.memory_journal "
                "SET consolidated_at = now() - interval '20 days' "
                "WHERE id = :id"
            ),
            {"id": consolidated},
        )
    assert repo.cleanup_journal(ttl_days=14) == 1
    with repo._engine.connect() as conn:
        remaining = {
            str(row[0])
            for row in conn.execute(
                text(
                    f"SELECT id FROM {repo._schema}.memory_journal "
                    "WHERE user_id = :uid"
                ),
                {"uid": user},
            )
        }
    assert remaining == {pending}


def test_ttl_expired_item_is_not_retrieved(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.upsert_semantic("fact:old", "华胜机械交期 20 天", subject="华胜机械")
    with repo._engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE {repo._schema}.memory_items "
                "SET ttl_days = 1, created_at = now() - interval '2 days' "
                "WHERE user_id = :uid"
            ),
            {"uid": user},
        )
    assert keeper.search("华胜交期") == []


def test_legacy_preferences_round_trip_via_kv(repo):
    user = _user()
    namespace = ("user-preferences", user)
    repo.put(namespace, "preferences", {"preferred_chart_type": "bar"})
    item = repo.get(namespace, "preferences")
    assert item is not None
    assert item.value["preferred_chart_type"] == "bar"


def test_pinned_block_contains_profile_and_preferences(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.upsert_semantic(
        "profile.role", "采购负责人，审批额度 10 万",
        subject="用户", category="profile", pinned=True,
    )
    keeper.upsert_semantic(
        "preferred_chart_type", "bar",
        subject="用户", category="preference", pinned=True,
    )
    keeper.upsert_semantic(
        "fact:noise", "这条不该进 pinned block",
        subject="其他", category="knowledge",
    )
    block = keeper.build_pinned_block()
    assert "审批额度" in block
    assert "bar" in block
    assert "这条不该进" not in block

# ============================================================
# V2 write/read pipeline
# ============================================================


def test_distill_filters_ops_restates_and_high_impact(repo):
    import json
    from types import SimpleNamespace

    from erpflow.memory.config import MemoryConfig
    from erpflow.memory.consolidation import distill

    user = _user()
    keeper = MemoryKeeper(repo, user)

    class FakeLLM:
        def invoke(self, prompt):
            return SimpleNamespace(content=json.dumps({
                "profile": {
                    "role": {"summary": "采购负责人", "shouldUpdate": True},
                },
                "facts": [
                    {"subject": "华胜机械", "content": "华胜机械位于宁波",
                     "category": "supplier", "confidence": 0.9},
                    {"subject": "系统", "content": "MCP call failed: timeout",
                     "category": "context", "confidence": 0.9},
                    {"subject": "华胜机械", "content": "华胜交期 20 天",
                     "category": "supplier", "confidence": 0.9},
                    {"subject": "用户", "content": "报价统一加价 10%",
                     "category": "price", "confidence": 0.9},
                    {"subject": "用户", "content": "可能喜欢蓝色",
                     "category": "preference", "confidence": 0.2},
                ],
                "episode": {"summary": "2026-11-26：对比了华胜的交期。",
                            "task_type": "analysis"},
                "noUpdate": False,
            }))

    rows = [{
        "thread_id": "t1",
        "user_text": "华胜交期 20 天，报价太高；以后用柱状图",
        "assistant_text": "好的",
        "tool_notes": "",
        "recalled_text": "华胜机械交期 20 天",
    }]
    payload = distill(
        rows, keeper,
        llm=FakeLLM(),
        config=MemoryConfig(fact_min_confidence=0.6, high_impact_review=True),
    )
    assert [f["content"] for f in payload["facts"]] == ["华胜机械位于宁波"]
    assert [f["content"] for f in payload["review_facts"]] == ["报价统一加价 10%"]
    assert payload["dropped"].get("ops_state") == 1
    assert payload["dropped"].get("restates") == 1
    assert payload["dropped"].get("low_confidence") == 1
    assert payload["profile"]["role"]["shouldUpdate"] is True
    assert payload["episode"]["summary"].startswith("2026-11-26")


def test_apply_consolidation_and_invalidate(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    payload = {
        "profile": {
            "role": {"summary": "采购负责人，审批额度 10 万", "shouldUpdate": True},
        },
        "facts": [
            {"subject": "华胜机械", "content": "华胜机械位于宁波",
             "category": "supplier", "confidence": 0.9},
        ],
        "episode": {"summary": "2026-11-26：比价。", "task_type": "analysis"},
        "factsToRemove": [],
        "review_facts": [],
        "dropped": {},
        "used_llm": True,
    }
    result = keeper.apply_consolidation(payload, thread_id="t1", batch_no=1)
    assert result["profile"] == 1
    assert result["facts"] == 1
    assert result["episode"] is not None

    role = keeper.active_semantic("profile.role")
    assert role is not None and role.pinned
    hits = keeper.search("华胜在哪")
    assert any("宁波" in item.content for item, _ in hits)
    assert any(item.id.startswith("ep_t1_1") for item in keeper.list_items("episodic"))

    fact = next(i for i in keeper.list_items("semantic") if i.subject == "华胜机械")
    assert keeper.invalidate_by_id(fact.id)
    assert keeper.search("华胜在哪") == [] or all(
        item.id != fact.id for item, _ in keeper.search("华胜在哪")
    )


def test_review_facts_are_queued(repo):
    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.apply_consolidation(
        {
            "profile": {},
            "facts": [],
            "episode": None,
            "factsToRemove": [],
            "review_facts": [
                {"subject": "用户", "content": "审批额度改成 50 万",
                 "category": "policy", "confidence": 0.9}
            ],
            "dropped": {},
        },
        thread_id="t1",
        batch_no=1,
    )
    with repo._engine.connect() as conn:
        count = conn.execute(
            text(f"SELECT count(*) FROM {repo._schema}.memory_review")
        ).scalar()
    assert count == 1


def test_injection_bundle_respects_budget_and_tracks_used_ids(repo):
    from erpflow.memory.injection import build_bundle

    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.upsert_semantic(
        "profile.role", "采购负责人，审批额度 10 万",
        subject="用户", category="profile", pinned=True,
    )
    keeper.upsert_semantic(
        "fact:huasheng", "华胜机械的交期偏长，近两次都超过 20 天",
        subject="华胜机械", category="supplier", confidence=0.9,
    )
    keeper.upsert_semantic(
        "rule:units", "比价前先统一计量单位",
        category="rule", confidence=0.9,
    )
    bundle = build_bundle(keeper, "华胜交期", budget_tokens=260)
    assert bundle.tokens <= 260
    assert "华胜" in bundle.text
    assert bundle.used_ids


def test_injection_keeps_distinct_facts_for_same_subject(repo):
    from erpflow.memory.injection import build_bundle

    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.upsert_semantic(
        "fact:hs-lead", "华胜机械常规交期为20天", subject="华胜机械",
        category="supplier", confidence=0.9,
    )
    keeper.upsert_semantic(
        "fact:hs-address", "华胜机械位于宁波北仑", subject="华胜机械",
        category="supplier", confidence=0.9,
    )

    location = build_bundle(keeper, "华胜在哪里", budget_tokens=600)
    lead_time = build_bundle(keeper, "华胜交期多久", budget_tokens=600)
    assert "宁波" in location.text
    assert "20" in lead_time.text
    assert len(location.used_ids) >= 1
    assert len(lead_time.used_ids) >= 1


def test_worker_consumes_journal(repo, monkeypatch):
    from erpflow.memory.config import MemoryConfig
    from erpflow.memory.worker import MemoryWorker

    user = _user()
    thread_id = f"t-{user}"
    for index in range(6):
        repo.append_journal(
            user_id=user,
            thread_id=thread_id,
            turn_index=index,
            user_text=f"用户第 {index} 轮",
            assistant_text="好的",
        )
    assert repo.pending_count(user) == 6

    payload = {
        "profile": {"role": {"summary": "采购负责人", "shouldUpdate": True}},
        "facts": [{"subject": "华胜机械", "content": "华胜机械位于宁波",
                   "category": "supplier", "confidence": 0.9}],
        "preferences": {},
        "episode": {"summary": "2026-11-26：比价。", "task_type": "analysis"},
        "factsToRemove": [],
        "review_facts": [],
        "dropped": {},
        "used_llm": True,
    }
    monkeypatch.setattr(
        "erpflow.memory.worker.distill",
        lambda rows, keeper, config=None: payload,
    )
    worker = MemoryWorker(repo, MemoryConfig(consolidate_every=6))
    # This module shares one schema; do not process journals left by other tests.
    monkeypatch.setattr(repo, "pending_users", lambda limit=50: [user])
    assert worker.process_once(due_only=False) == 1
    assert repo.pending_count(user) == 0

    keeper = MemoryKeeper(repo, user)
    assert keeper.active_semantic("profile.role") is not None
    assert any(i.subject == "华胜机械" for i in keeper.list_items("semantic"))
    assert any(i.id.startswith(f"ep_{thread_id}_") for i in keeper.list_items("episodic"))


def test_journal_middleware_appends_and_extracts_preferences(repo, monkeypatch):
    from types import SimpleNamespace

    from erpflow.middlewares.memory_journal import MemoryJournalMiddleware

    user = _user()
    monkeypatch.setattr(
        "erpflow.middlewares.memory_journal.current_thread_id",
        lambda runtime=None: "t-journal",
    )
    monkeypatch.setattr(
        "erpflow.middlewares.memory_journal.MemoryWorker.ensure_started",
        lambda *args, **kwargs: None,
    )
    messages = [
        SimpleNamespace(type="human", content="以后都用柱状图", tool_calls=[]),
        SimpleNamespace(type="ai", content="好的", tool_calls=[]),
    ]
    middleware = MemoryJournalMiddleware(store=repo, user_id=user)
    assert middleware.after_agent({"messages": messages}, None) is None
    assert repo.pending_count(user) == 1

    keeper = MemoryKeeper(repo, user)
    assert keeper.load_preferences().get("preferred_chart_type") == "bar"


def test_retrieval_middleware_injects_pinned_and_retrieved(repo, monkeypatch):
    from langchain.agents import create_agent
    from langchain.agents.middleware import AgentMiddleware
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from erpflow.middlewares.memory_retrieval import MemoryRetrievalMiddleware
    from erpflow.middlewares.warm_memory import WARM_MEMORY_SLOT

    class Capture(AgentMiddleware):
        def __init__(self):
            self.prompts = []

        def wrap_model_call(self, request, handler):
            self.prompts.append(str(request.system_message.content))
            return handler(request)

    user = _user()
    keeper = MemoryKeeper(repo, user)
    keeper.upsert_semantic(
        "profile.role", "采购负责人，审批额度 10 万",
        subject="用户", category="profile", pinned=True,
    )
    keeper.upsert_semantic(
        "fact:huasheng", "华胜机械的交期偏长，近两次都超过 20 天",
        subject="华胜机械", category="supplier", confidence=0.9,
    )
    monkeypatch.setattr(
        "erpflow.middlewares.memory_retrieval.should_retrieve",
        lambda message: (True, message, "test"),
    )
    capture = Capture()
    agent = create_agent(
        model=FakeListChatModel(responses=["done"]),
        system_prompt="Keep this instruction. " + WARM_MEMORY_SLOT,
        middleware=[MemoryRetrievalMiddleware(repo, user), capture],
    )
    agent.invoke(
        {"messages": [("user", "华胜交期怎么样")]},
        config={"configurable": {"thread_id": "t-retrieval"}},
    )
    prompt = capture.prompts[0]
    assert "Keep this instruction." in prompt
    assert WARM_MEMORY_SLOT not in prompt
    assert "审批额度" in prompt
    assert "华胜" in prompt


def test_manage_memory_tool_search_update_delete(repo):
    from erpflow.runtime_context import bind_runtime, reset_runtime
    from erpflow.tools.memory_tools import manage_memory

    user = _user()
    keeper = MemoryKeeper(repo, user)
    item = keeper.upsert_semantic(
        "fact:huasheng", "华胜机械位于宁波",
        subject="华胜机械", category="supplier", confidence=0.9,
    )
    assert item is not None

    tokens = bind_runtime(user, repo, repo)
    try:
        found = manage_memory.invoke(
            {"action": "search", "kind": "fact", "query": "华胜"}
        )
        assert item.id in found

        updated = manage_memory.invoke({
            "action": "update",
            "kind": "fact",
            "memory_id": item.id,
            "content": "华胜机械位于宁波北仑区",
            "subject": "华胜机械",
        })
        assert "已更新" in updated
        assert "北仑" in (keeper.get_any(item.id).content)

        deleted = manage_memory.invoke({
            "action": "delete",
            "kind": "fact",
            "memory_id": item.id,
        })
        assert "已删除" in deleted
        assert keeper.get_any(item.id) is None
    finally:
        reset_runtime(tokens)


def test_memory_api_crud_and_review(repo, monkeypatch):
    from fastapi.testclient import TestClient

    import app.gateway.routers.memory as memory_router
    from app.gateway.app import create_app

    monkeypatch.setattr(memory_router, "get_memory_store", lambda: repo)
    user = _user()
    keeper = MemoryKeeper(repo, user)
    item = keeper.upsert_semantic(
        "fact:api", "华胜机械位于宁波",
        subject="华胜机械", category="supplier", confidence=0.9,
    )
    assert item is not None

    with TestClient(create_app()) as client:
        listed = client.get("/api/memory", params={"user_id": user})
        assert listed.status_code == 200, listed.text
        assert any(row["id"] == item.id for row in listed.json()["items"])

        patched = client.patch(
            f"/api/memory/{item.id}",
            json={"user_id": user, "content": "华胜机械位于北仑"},
        )
        assert patched.status_code == 200, patched.text
        assert "北仑" in patched.json()["content"]

        # queue a high-impact fact for review
        repo.add_review(
            user, "review:1", "fact",
            {"subject": "用户", "content": "审批额度改成 50 万",
             "category": "policy", "confidence": 0.9},
        )
        reviews = client.get("/api/memory/review", params={"user_id": user})
        assert reviews.status_code == 200, reviews.text
        review_id = reviews.json()[0]["id"]
        approved = client.post(
            f"/api/memory/review/{review_id}",
            json={"user_id": user, "action": "approve"},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"
        assert any(
            "50 万" in i.content for i in keeper.list_items("semantic")
        )

        repo.record_event(user, "consolidation", {"result": {"facts": 1}, "dropped": {}})
        events = client.get("/api/memory/events", params={"user_id": user})
        assert events.status_code == 200, events.text
        assert events.json()[0]["kind"] == "consolidation"

        deleted = client.delete(f"/api/memory/{item.id}", params={"user_id": user})
        assert deleted.status_code == 200, deleted.text
        assert keeper.get_any(item.id) is None


def test_memory_api_clear_is_user_scoped(repo, monkeypatch):
    from fastapi.testclient import TestClient

    import app.gateway.routers.memory as memory_router
    from app.gateway.app import create_app

    monkeypatch.setattr(memory_router, "get_memory_store", lambda: repo)
    user_a, user_b = _user(), _user()
    keeper_a = MemoryKeeper(repo, user_a)
    keeper_b = MemoryKeeper(repo, user_b)
    item_a = keeper_a.upsert_semantic(
        "fact:clear-a", "A 的待清理记忆", subject="A", category="knowledge"
    )
    item_b = keeper_b.upsert_semantic(
        "fact:clear-b", "B 的保留记忆", subject="B", category="knowledge"
    )
    repo.add_review(
        user_a, "review:clear-a", "fact",
        {"subject": "A", "content": "A 的待审核", "category": "price"},
    )
    repo.add_review(
        user_b, "review:clear-b", "fact",
        {"subject": "B", "content": "B 的保留审核", "category": "price"},
    )

    with TestClient(create_app()) as client:
        before = client.get("/api/memory", params={"user_id": user_a})
        assert before.status_code == 200
        assert before.json()["stats"]["total"] >= 1

        cleared = client.post(
            "/api/memory/clear",
            json={"user_id": user_a, "scope": "all"},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["deleted"]["memory_items"] >= 1

        after_a = client.get("/api/memory", params={"user_id": user_a})
        after_b = client.get("/api/memory", params={"user_id": user_b})
        assert after_a.status_code == 200
        assert after_b.status_code == 200
        assert after_a.json()["items"] == []
        assert any(row["id"] == item_b.id for row in after_b.json()["items"])

        reviews_a = client.get("/api/memory/review", params={"user_id": user_a})
        reviews_b = client.get("/api/memory/review", params={"user_id": user_b})
        assert reviews_a.json() == []
        assert len(reviews_b.json()) == 1
        assert keeper_a.get_any(item_a.id) is None
        assert keeper_b.get_any(item_b.id) is not None


def test_memory_api_reject_review(repo, monkeypatch):
    from fastapi.testclient import TestClient

    import app.gateway.routers.memory as memory_router
    from app.gateway.app import create_app

    monkeypatch.setattr(memory_router, "get_memory_store", lambda: repo)
    user = _user()
    repo.add_review(
        user, "review:reject", "fact",
        {"subject": "用户", "content": "审批额度改成 99 万", "category": "policy"},
    )

    with TestClient(create_app()) as client:
        pending = client.get("/api/memory/review", params={"user_id": user})
        assert pending.status_code == 200
        review_id = pending.json()[0]["id"]
        rejected = client.post(
            f"/api/memory/review/{review_id}",
            json={"user_id": user, "action": "reject"},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "rejected"
        assert client.get("/api/memory/review", params={"user_id": user}).json() == []
        assert not any(
            "99 万" in item.content
            for item in MemoryKeeper(repo, user).list_items("semantic")
        )
        rejected_rows = repo.list_reviews(user, status="rejected")
        assert len(rejected_rows) == 1
