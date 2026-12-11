"""用户偏好 API（跨会话只保留作用域配置）。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from erpflow.memory.config import DEFAULT_MEMORY_CONFIG
from erpflow.memory.repository import get_memory_repository
from erpflow.memory.tools import SCOPES

router = APIRouter(prefix="/api/memory", tags=["memory"])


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


def _repo():
    repo = get_memory_repository(DEFAULT_MEMORY_CONFIG)
    if repo is None:
        raise HTTPException(status_code=503, detail="偏好存储不可用")
    return repo


def _stamp(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value or "")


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


@router.get("/stats")
def memory_stats(user_id: str = Query(default="default_user")):
    return _repo().stats(user_id)


@router.get("/preferences", response_model=list[PreferenceOut])
def list_preferences(
    user_id: str = Query(default="default_user"),
    scope: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    return [_preference(row) for row in _repo().list_preferences(user_id, scope, limit)]


@router.post("/preferences", response_model=PreferenceOut)
def set_preference(body: PreferenceIn):
    if body.scope.strip().lower() not in SCOPES:
        raise HTTPException(status_code=400, detail="scope 只支持 report/chart/quote/general")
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
    if body.scope is not None and body.scope.strip().lower() not in SCOPES:
        raise HTTPException(status_code=400, detail="scope 只支持 report/chart/quote/general")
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