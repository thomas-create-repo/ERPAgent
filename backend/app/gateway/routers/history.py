"""历史会话管理：会话列表 / 消息查询 / 会话删除。

只有 HTTP 语义；读写都在 ``app.repositories.conversations``。
"""
import asyncio

from fastapi import APIRouter, HTTPException, Query

from app.repositories import conversations as repo
from erpflow.backends.artifact_service import artifact_service

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("")
async def list_conversations(user_id: str = Query(default="default_user")):
    """获取会话列表"""
    return {"conversations": await repo.get_conversations(user_id)}


@router.get("/{thread_id}/messages")
async def get_messages(thread_id: str):
    """获取指定会话的消息列表"""
    return {"thread_id": thread_id, "messages": await repo.get_display_messages(thread_id)}


@router.delete("/{thread_id}")
async def delete_conversation(thread_id: str):
    """删除会话（硬删除，含消息、追踪与该会话的 RustFS 产物）。"""
    if artifact_service.enabled:
        try:
            await asyncio.to_thread(artifact_service.delete_by_thread, thread_id)
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=f"删除会话产物失败: {exc}",
            ) from exc
    await repo.delete_conversation(thread_id)
    return {"success": True, "message": f"会话 {thread_id} 已删除"}
