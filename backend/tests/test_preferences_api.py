"""gateway /api/memory/preferences：CRUD 与 scope 校验（需要 PostgreSQL）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.gateway.app import create_app
from erpflow.memory.config import MemoryConfig
from erpflow.memory.repository import get_memory_repository

USER = "test-preferences-api"


@pytest.fixture(scope="module")
def client():
    repo = get_memory_repository(MemoryConfig())
    if repo is None:
        pytest.skip("preference store unavailable")
    try:
        repo.stats(USER)
    except Exception as exc:  # pragma: no cover - 环境相关
        pytest.skip(f"PostgreSQL unavailable: {exc}")
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def _clean():
    repo = get_memory_repository(MemoryConfig())
    for row in repo.list_preferences(USER, limit=500):
        repo.delete_preference(USER, int(row["id"]))
    yield


def test_create_list_update_delete(client):
    created = client.post(
        "/api/memory/preferences",
        json={"user_id": USER, "scope": "report", "key": "output_format", "value": "html"},
    )
    assert created.status_code == 200, created.text
    preference = created.json()
    assert preference["scope"] == "report"
    assert preference["value"] == "html"

    listed = client.get(f"/api/memory/preferences?user_id={USER}")
    assert [row["key"] for row in listed.json()] == ["output_format"]

    updated = client.patch(
        f"/api/memory/preferences/{preference['id']}",
        json={"user_id": USER, "value": "docx"},
    )
    assert updated.status_code == 200
    assert updated.json()["value"] == "docx"

    deleted = client.delete(f"/api/memory/preferences/{preference['id']}?user_id={USER}")
    assert deleted.status_code == 200
    assert client.get(f"/api/memory/preferences?user_id={USER}").json() == []


def test_create_is_idempotent_per_scope_and_key(client):
    for value in ("html", "docx"):
        response = client.post(
            "/api/memory/preferences",
            json={"user_id": USER, "scope": "report", "key": "output_format", "value": value},
        )
        assert response.status_code == 200

    rows = client.get(f"/api/memory/preferences?user_id={USER}").json()
    assert len(rows) == 1
    assert rows[0]["value"] == "docx"


def test_rejects_unknown_scope(client):
    response = client.post(
        "/api/memory/preferences",
        json={"user_id": USER, "scope": "invoice", "key": "x", "value": "y"},
    )
    assert response.status_code == 400
    assert client.get(f"/api/memory/preferences?user_id={USER}").json() == []


def test_rejects_empty_key(client):
    response = client.post(
        "/api/memory/preferences",
        json={"user_id": USER, "scope": "report", "key": "", "value": "html"},
    )
    assert response.status_code == 400


def test_scope_filter(client):
    client.post(
        "/api/memory/preferences",
        json={"user_id": USER, "scope": "report", "key": "output_format", "value": "html"},
    )
    client.post(
        "/api/memory/preferences",
        json={"user_id": USER, "scope": "chart", "key": "data_labels", "value": "inline"},
    )
    only_chart = client.get(f"/api/memory/preferences?user_id={USER}&scope=chart").json()
    assert [row["key"] for row in only_chart] == ["data_labels"]


def test_stats_counts_preferences(client):
    client.post(
        "/api/memory/preferences",
        json={"user_id": USER, "scope": "report", "key": "output_format", "value": "html"},
    )
    assert client.get(f"/api/memory/stats?user_id={USER}").json() == {"preferences": 1}


def test_removed_fact_endpoints_are_gone(client):
    assert client.get(f"/api/memory?user_id={USER}&kind=fact").status_code == 404
    assert client.get("/api/memory/search?q=x").status_code == 404