"""Unit tests for the minimal memory (no database required)."""
from __future__ import annotations

from datetime import date

from erpflow.memory import consolidation, injection
from erpflow.memory.config import MemoryConfig
from erpflow.memory.gate import should_retrieve
from erpflow.memory.tokenize import search_terms, terms, tsquery


def test_tokenizer_keeps_chinese_bigrams_and_latin_words():
    result = terms("华胜机械 lead time 20天")
    assert "华" in result
    assert "华胜" in result
    assert "机械" in result
    assert "lead" in result
    assert "20" in result
    assert search_terms("华胜机械") .startswith("华")
    assert " | " in tsquery("华胜机械")


def test_gate_modes_without_llm():
    config = MemoryConfig(gate_mode="off")
    assert should_retrieve("上次华胜怎么样", config, llm=object()) == (False, "", "gate disabled")

    config = MemoryConfig(gate_mode="always")
    ok, query, reason = should_retrieve("上次华胜怎么样", config, llm=object())
    assert ok is True and query == "上次华胜怎么样" and reason == "always"


class _JsonLLM:
    def __init__(self, text: str):
        self.text = text

    def invoke(self, _prompt):
        return self.text


def test_gate_parses_model_json():
    config = MemoryConfig(gate_mode="llm")
    llm = _JsonLLM('{"retrieve": true, "query": "华胜 交期", "reason": "history"}')
    ok, query, reason = should_retrieve("之前那家交期呢", config, llm=llm)
    assert ok is True and query == "华胜 交期" and reason == "history"

    llm = _JsonLLM('{"retrieve": false, "query": "", "reason": "smalltalk"}')
    assert should_retrieve("你好", config, llm=llm)[0] is False


def test_gate_fails_open_on_bad_reply():
    config = MemoryConfig(gate_mode="llm")
    ok, query, reason = should_retrieve("上次那家", config, llm=_JsonLLM("not json"))
    assert ok is True and query == "上次那家" and "failing open" in reason


class _FakeRepo:
    def __init__(self):
        self.facts = []
        self.episodes = []
        self.rows = [
            {"id": 1, "thread_id": "t", "turn_index": 1,
             "user_text": "华胜在宁波北仑", "assistant_text": "收到", "tool_notes": ""}
        ]
        self.marked = []
        self.preferences = []

    def list_facts(self, user_id, limit=20):
        return self.facts[-limit:]

    def search_facts(self, user_id, query, limit=5):
        return self.facts[:limit]

    def search_episodes(self, user_id, query, limit=2):
        return self.episodes[:limit]

    def add_fact(self, user_id, subject, content, *, source="consolidation"):
        self.facts.append({"subject": subject, "content": content})
        return len(self.facts)

    def add_episode(self, user_id, summary, *, happened_at=None):
        self.episodes.append({"summary": summary, "happened_at": date(2026, 12, 7)})
        return len(self.episodes)

    def list_preferences(self, user_id, scope=None, limit=50):
        rows = self.preferences
        if scope:
            rows = [row for row in rows if row["scope"] == scope]
        return rows[:limit]

    def claim_turns(self, user_id, worker_id, limit):
        return self.rows

    def mark_consolidated(self, ids):
        self.marked.extend(ids)


def test_injection_formats_facts_and_episodes():
    repo = _FakeRepo()
    repo.facts = [{"id": 1, "subject": "华胜机械", "content": "位于宁波北仑"}]
    repo.episodes = [{"id": 1, "happened_at": date(2026, 12, 7), "summary": "对比了交期"}]
    config = MemoryConfig(gate_mode="always", injection_chars=500)
    block = injection.build_block(repo, "u1", "华胜在哪", config)
    assert "仅供参考" in block
    assert "[华胜机械] 位于宁波北仑" in block
    assert "(2026-12-07) 对比了交期" in block


def test_consolidation_stores_and_marks(monkeypatch):
    repo = _FakeRepo()
    monkeypatch.setattr(
        consolidation,
        "distill",
        lambda rows, repo, user_id, config=None: {
            "facts": [{"subject": "华胜机械", "content": "位于宁波北仑"}],
            "episode": "2026-12-07 确认了华胜的位置。",
        },
    )
    kept = consolidation.consolidate_user(repo, "u1", MemoryConfig())
    assert kept == 1
    assert repo.facts == [{"subject": "华胜机械", "content": "位于宁波北仑"}]
    assert repo.episodes[0]["summary"].startswith("2026-12-07")
    assert repo.marked == [1]


def test_distill_parses_json_and_limits_facts():
    llm = _JsonLLM(
        'thinking... {"facts": [{"subject": "华胜", "content": "位于宁波北仑"}], '
        '"episode": "2026-12-07 确认位置"}'
    )
    payload = consolidation.distill(
        [{"user_text": "华胜在哪", "assistant_text": "宁波", "tool_notes": ""}],
        _FakeRepo(),
        "u1",
        llm=llm,
        config=MemoryConfig(),
    )
    assert payload is not None
    assert payload["facts"] == [{"subject": "华胜", "content": "位于宁波北仑"}]
    assert payload["episode"] == "2026-12-07 确认位置"

def test_retrieval_middleware_replaces_slot():
    from langchain_core.messages import HumanMessage, SystemMessage

    from erpflow.middlewares.memory_retrieval import MemoryRetrievalMiddleware

    repo = _FakeRepo()
    repo.facts = [{"id": 1, "subject": "华胜机械", "content": "位于宁波北仑"}]
    repo.preferences = [
        {"id": 1, "scope": "report", "key": "output_format", "value": "html"}
    ]
    middleware = MemoryRetrievalMiddleware(repo, "u1", MemoryConfig(gate_mode="always"))

    request = type("Req", (), {})()
    request.messages = [HumanMessage(content="华胜在哪")]
    request.system_message = SystemMessage(
        content="前文\n<!-- LIVE_PREFERENCES -->\n中间\n<!-- LIVE_MEMORY -->\n后文"
    )
    request.override = lambda **kw: type("Out", (), kw)()
    out = middleware._refresh(request)
    text = "".join(b.get("text", "") for b in out.system_message.content_blocks)
    assert "华胜机械" in text
    assert "output_format = html" in text
    assert "<!-- LIVE_MEMORY -->" not in text
    assert "<!-- LIVE_PREFERENCES -->" not in text


def test_journal_middleware_appends_turn(monkeypatch):
    from langchain_core.messages import AIMessage, HumanMessage

    import erpflow.middlewares.memory_journal as journal

    seen = {}

    class Repo:
        def append_turn(self, *args):
            seen["args"] = args

    monkeypatch.setattr(journal, "current_thread_id", lambda runtime=None: "thread-1")
    monkeypatch.setattr(journal.MemoryWorker, "ensure_started", lambda *a, **k: None)

    middleware = journal.MemoryJournalMiddleware(
        Repo(), "u1", MemoryConfig(auto_consolidate=True)
    )
    middleware.after_agent(
        {"messages": [HumanMessage(content="华胜在哪"), AIMessage(content="在宁波")]},
        None,
    )
    assert seen["args"][0] == "u1"
    assert seen["args"][1] == "thread-1"
    assert seen["args"][3] == "华胜在哪"
    assert seen["args"][4] == "在宁波"


def test_preferences_block_is_scoped():
    from erpflow.memory.preferences import build_preferences_block

    repo = _FakeRepo()
    repo.preferences = [
        {"id": 1, "scope": "report", "key": "output_format", "value": "html"},
        {"id": 2, "scope": "chart", "key": "data_labels", "value": "inline"},
    ]
    report = build_preferences_block(repo, "u1", scopes=("report",))
    assert "output_format = html" in report
    assert "data_labels" not in report

    all_prefs = build_preferences_block(repo, "u1")
    assert "output_format = html" in all_prefs
    assert "data_labels = inline" in all_prefs


def test_journal_disabled_by_default_does_not_write():
    from langchain_core.messages import AIMessage, HumanMessage

    import erpflow.middlewares.memory_journal as journal

    class Repo:
        def append_turn(self, *args):
            raise AssertionError("auto_consolidate off must not write turns")

    middleware = journal.MemoryJournalMiddleware(Repo(), "u1", MemoryConfig())
    assert middleware.after_agent(
        {"messages": [HumanMessage(content="hi"), AIMessage(content="ok")]},
        None,
    ) is None


def test_worker_not_started_when_auto_consolidate_off():
    from erpflow.memory.worker import MemoryWorker

    assert MemoryWorker.ensure_started(object(), MemoryConfig()) is None
