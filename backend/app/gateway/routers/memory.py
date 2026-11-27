"""Memory management API (V2).

The gateway has no login yet, so ``user_id`` is still passed by the caller,
matching ``/api/history``. Production should derive it from auth instead.
"""
from __future__ import annotations

import hashlib
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from erpflow.memory.config import DEFAULT_MEMORY_CONFIG
from erpflow.memory.keeper import MemoryKeeper
from erpflow.memory.repository import get_memory_store

router = APIRouter(prefix="/api/memory", tags=["memory"])


class MemoryItemOut(BaseModel):
    id: str
    type: str
    key: str = ""
    subject: str = ""
    category: str = ""
    content: str
    summary: str = ""
    tags: list[str] = Field(default_factory=list)
    source: dict = Field(default_factory=dict)
    confidence: float = 0.6
    pinned: bool = False
    evidence: str = ""
    valid_from: str = ""
    invalidated_at: str | None = None
    created_at: str = ""
    updated_at: str = ""
    ttl_days: int | None = None
    access_count: int = 0
    last_accessed_at: str = ""


class MemoryListOut(BaseModel):
    items: list[MemoryItemOut]
    stats: dict
    total: int


class MemoryUpdateIn(BaseModel):
    user_id: str = "default_user"
    content: str | None = None
    summary: str | None = None
    subject: str | None = None
    category: str | None = None
    confidence: float | None = None
    pinned: bool | None = None


class ReviewOut(BaseModel):
    id: int
    item_id: str
    kind: str
    payload: dict
    status: str
    created_at: str
    reviewed_at: str | None = None
    reviewer: str | None = None


class ReviewActionIn(BaseModel):
    user_id: str = "default_user"
    action: Literal["approve", "reject"]
    reviewer: str = "user"


class ClearIn(BaseModel):
    user_id: str = "default_user"
    scope: str = "all"


class MemoryEventOut(BaseModel):
    id: int
    kind: str
    payload: dict
    created_at: str


def _store():
    store = get_memory_store()
    if store is None:
        raise HTTPException(status_code=503, detail="记忆存储不可用")
    return store


def _item_out(data: dict) -> MemoryItemOut:
    item = MemoryItemOut(**data)
    return item


@router.get("", response_model=MemoryListOut)
def list_memory(
    user_id: str = Query(default="default_user"),
    type: str | None = Query(default=None),
    category: str | None = Query(default=None),
    include_invalid: bool = Query(default=False),
    include_expired: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    store = _store()
    keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
    lister = getattr(store, "list_items", None)
    if callable(lister):
        rows = lister(
            user_id,
            memory_type=type,
            category=category,
            include_invalid=include_invalid,
            include_expired=include_expired,
            limit=limit,
            offset=offset,
        )
    else:
        rows = []
        for item in keeper.all_items():
            if type and item.type != type:
                continue
            if category and item.category != category:
                continue
            if item.invalidated_at and not include_invalid:
                continue
            if item.is_expired() and not include_expired:
                continue
            rows.append(item.to_dict())
        rows = rows[offset: offset + limit]

    stats = {}
    stats_fn = getattr(store, "stats", None)
    if callable(stats_fn):
        try:
            stats = stats_fn(user_id)
        except Exception:
            stats = {}
    if not stats:
        counts: dict[str, int] = {}
        for item in keeper.all_items():
            counts[item.type] = counts.get(item.type, 0) + 1
        stats = {"by_type": counts, "total": sum(counts.values())}

    return MemoryListOut(
        items=[_item_out(row) for row in rows],
        stats=stats,
        total=len(rows),
    )


@router.get("/search", response_model=MemoryListOut)
def search_memory(
    q: str = Query(default=""),
    user_id: str = Query(default="default_user"),
    type: str | None = Query(default=None),
    k: int = Query(default=8, ge=1, le=50),
):
    store = _store()
    keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
    types = [type] if type else None
    hits = keeper.search(q, k=k, types=types) if q.strip() else []
    items = [item.to_dict() for item, _ in hits]
    stats = {}
    stats_fn = getattr(store, "stats", None)
    if callable(stats_fn):
        try:
            stats = stats_fn(user_id)
        except Exception:
            stats = {}
    return MemoryListOut(
        items=[_item_out(row) for row in items],
        stats=stats,
        total=len(items),
    )


@router.patch("/{item_id}", response_model=MemoryItemOut)
def update_memory(item_id: str, body: MemoryUpdateIn):
    store = _store()
    keeper = MemoryKeeper(store, body.user_id, DEFAULT_MEMORY_CONFIG)
    fields = body.model_dump(exclude={"user_id"}, exclude_none=True)
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    item = keeper.update_item(item_id, **fields)
    if item is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return _item_out(item.to_dict())


@router.delete("/{item_id}")
def delete_memory(
    item_id: str,
    user_id: str = Query(default="default_user"),
):
    store = _store()
    keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
    if not keeper.delete_item(item_id):
        raise HTTPException(status_code=404, detail="记忆不存在")
    return {"success": True, "id": item_id}


@router.get("/events", response_model=list[MemoryEventOut])
def list_events(
    user_id: str = Query(default="default_user"),
    limit: int = Query(default=30, ge=1, le=200),
):
    store = _store()
    fn = getattr(store, "list_events", None)
    if not callable(fn):
        return []
    return [MemoryEventOut(**row) for row in fn(user_id, limit=limit)]


@router.get("/review", response_model=list[ReviewOut])
def list_reviews(
    user_id: str = Query(default="default_user"),
    status: str = Query(default="pending"),
):
    store = _store()
    fn = getattr(store, "list_reviews", None)
    if not callable(fn):
        raise HTTPException(status_code=501, detail="当前记忆后端不支持审核队列")
    return [ReviewOut(**row) for row in fn(user_id, status=status)]


@router.post("/review/{review_id}")
def decide_review(review_id: int, body: ReviewActionIn):
    store = _store()
    list_fn = getattr(store, "list_reviews", None)
    mark_fn = getattr(store, "mark_review", None)
    if not callable(list_fn) or not callable(mark_fn):
        raise HTTPException(status_code=501, detail="当前记忆后端不支持审核队列")

    pending = list_fn(body.user_id, status="pending")
    row = next((r for r in pending if int(r["id"]) == review_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="待审核记忆不存在或已处理")

    if body.action == "reject":
        mark_fn(body.user_id, review_id, "rejected", body.reviewer)
        return {"success": True, "status": "rejected"}

    fact = row.get("payload") or {}
    content = str(fact.get("content") or "").strip()
    if not content:
        mark_fn(body.user_id, review_id, "rejected", body.reviewer)
        raise HTTPException(status_code=400, detail="待审核内容为空，已拒绝")

    keeper = MemoryKeeper(store, body.user_id, DEFAULT_MEMORY_CONFIG)
    digest = hashlib.sha1(
        " ".join(content.lower().split()).encode("utf-8")
    ).hexdigest()[:16]
    keeper.upsert_semantic(
        f"fact:{digest}",
        content,
        subject=str(fact.get("subject") or ""),
        category=str(fact.get("category") or "knowledge"),
        confidence=float(fact.get("confidence") or 0.8),
        source={"review_id": review_id, "approved": True},
    )
    mark_fn(body.user_id, review_id, "approved", body.reviewer)
    return {"success": True, "status": "approved"}


@router.post("/clear")
def clear_memory(body: ClearIn):
    store = _store()
    fn = getattr(store, "clear_user", None)
    if not callable(fn):
        raise HTTPException(status_code=501, detail="当前记忆后端不支持批量清理")
    deleted = fn(body.user_id, body.scope)
    return {"success": True, "deleted": deleted}