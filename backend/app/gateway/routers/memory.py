"""Memory management API (minimal facts + episodes)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from erpflow.memory.config import DEFAULT_MEMORY_CONFIG
from erpflow.memory.repository import get_memory_repository

router = APIRouter(prefix="/api/memory", tags=["memory"])


class FactIn(BaseModel):
    user_id: str = "default_user"
    subject: str = ""
    content: str


class FactUpdateIn(BaseModel):
    user_id: str = "default_user"
    subject: str | None = None
    content: str | None = None


class MemoryOut(BaseModel):
    id: int
    kind: Literal["fact", "episode"]
    subject: str = ""
    content: str = ""
    happened_at: str | None = None
    source: str = ""
    created_at: str = ""


def _repo():
    repo = get_memory_repository(DEFAULT_MEMORY_CONFIG)
    if repo is None:
        raise HTTPException(status_code=503, detail="记忆存储不可用")
    return repo


def _stamp(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value or "")


def _fact(row: dict) -> MemoryOut:
    return MemoryOut(
        id=int(row["id"]),
        kind="fact",
        subject=str(row.get("subject") or ""),
        content=str(row.get("content") or ""),
        source=str(row.get("source") or ""),
        created_at=_stamp(row.get("created_at")),
    )


def _episode(row: dict) -> MemoryOut:
    return MemoryOut(
        id=int(row["id"]),
        kind="episode",
        content=str(row.get("summary") or ""),
        happened_at=_stamp(row.get("happened_at")),
        created_at=_stamp(row.get("created_at")),
    )


@router.get("", response_model=list[MemoryOut])
def list_memory(
    user_id: str = Query(default="default_user"),
    kind: Literal["fact", "episode"] = Query(default="fact"),
    limit: int = Query(default=100, ge=1, le=500),
):
    repo = _repo()
    if kind == "episode":
        return [_episode(row) for row in repo.list_episodes(user_id, limit)]
    return [_fact(row) for row in repo.list_facts(user_id, limit)]


@router.get("/search", response_model=list[MemoryOut])
def search_memory(
    q: str = Query(default=""),
    user_id: str = Query(default="default_user"),
    kind: Literal["fact", "episode"] = Query(default="fact"),
    limit: int = Query(default=8, ge=1, le=50),
):
    repo = _repo()
    if not q.strip():
        return []
    if kind == "episode":
        return [_episode(row) for row in repo.search_episodes(user_id, q, limit)]
    return [_fact(row) for row in repo.search_facts(user_id, q, limit)]


@router.get("/stats")
def memory_stats(user_id: str = Query(default="default_user")):
    return _repo().stats(user_id)


@router.post("/facts", response_model=MemoryOut)
def add_fact(body: FactIn):
    repo = _repo()
    fact_id = repo.add_fact(body.user_id, body.subject, body.content, source="user")
    if fact_id is None:
        raise HTTPException(status_code=400, detail="事实不能为空或写入失败")
    rows = [row for row in repo.list_facts(body.user_id, 500) if int(row["id"]) == fact_id]
    if not rows:
        raise HTTPException(status_code=500, detail="写入后读取失败")
    return _fact(rows[0])


@router.patch("/facts/{fact_id}", response_model=MemoryOut)
def update_fact(fact_id: int, body: FactUpdateIn):
    repo = _repo()
    if not repo.update_fact(
        body.user_id, fact_id, subject=body.subject, content=body.content
    ):
        raise HTTPException(status_code=404, detail="事实不存在或无字段可更新")
    rows = [row for row in repo.list_facts(body.user_id, 500) if int(row["id"]) == fact_id]
    if not rows:
        raise HTTPException(status_code=404, detail="事实不存在")
    return _fact(rows[0])


@router.delete("/facts/{fact_id}")
def delete_fact(fact_id: int, user_id: str = Query(default="default_user")):
    if not _repo().delete_fact(user_id, fact_id):
        raise HTTPException(status_code=404, detail="事实不存在")
    return {"success": True}


@router.delete("/episodes/{episode_id}")
def delete_episode(episode_id: int, user_id: str = Query(default="default_user")):
    if not _repo().delete_episode(user_id, episode_id):
        raise HTTPException(status_code=404, detail="经历不存在")
    return {"success": True}

class PreferenceIn(BaseModel):
    user_id: str = "default_user"
    scope: str = "general"
    key: str
    value: str


class PreferenceUpdateIn(BaseModel):
    user_id: str = "default_user"
    scope: str | None = None
    key: str | None = None
    value: str | None = None


class PreferenceOut(BaseModel):
    id: int
    scope: str
    key: str
    value: str
    source: str = ""
    created_at: str = ""
    updated_at: str = ""


def _preference(row: dict) -> PreferenceOut:
    return PreferenceOut(
        id=int(row["id"]),
        scope=str(row.get("scope") or "general"),
        key=str(row.get("key") or ""),
        value=str(row.get("value") or ""),
        source=str(row.get("source") or ""),
        created_at=_stamp(row.get("created_at")),
        updated_at=_stamp(row.get("updated_at")),
    )


@router.get("/preferences", response_model=list[PreferenceOut])
def list_preferences(
    user_id: str = Query(default="default_user"),
    scope: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    return [_preference(row) for row in _repo().list_preferences(user_id, scope, limit)]


@router.post("/preferences", response_model=PreferenceOut)
def set_preference(body: PreferenceIn):
    repo = _repo()
    preference_id = repo.set_preference(
        body.user_id, body.scope, body.key, body.value, source="user"
    )
    if preference_id is None:
        raise HTTPException(status_code=400, detail="偏好需要 scope/key/value")
    rows = [
        row for row in repo.list_preferences(body.user_id, limit=500)
        if int(row["id"]) == preference_id
    ]
    if not rows:
        raise HTTPException(status_code=500, detail="写入后读取失败")
    return _preference(rows[0])


@router.patch("/preferences/{preference_id}", response_model=PreferenceOut)
def update_preference(preference_id: int, body: PreferenceUpdateIn):
    repo = _repo()
    if not repo.update_preference(
        body.user_id,
        preference_id,
        scope=body.scope,
        key=body.key,
        value=body.value,
    ):
        raise HTTPException(status_code=404, detail="偏好不存在或无字段可更新")
    rows = [
        row for row in repo.list_preferences(body.user_id, limit=500)
        if int(row["id"]) == preference_id
    ]
    if not rows:
        raise HTTPException(status_code=404, detail="偏好不存在")
    return _preference(rows[0])


@router.delete("/preferences/{preference_id}")
def delete_preference(preference_id: int, user_id: str = Query(default="default_user")):
    if not _repo().delete_preference(user_id, preference_id):
        raise HTTPException(status_code=404, detail="偏好不存在")
    return {"success": True}
