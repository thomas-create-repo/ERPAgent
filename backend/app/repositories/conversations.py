"""会话相关的 PostgreSQL 读写。

三张表同属「一次会话」这个聚合：
    conversations     会话元数据（归属、标题、时间）
    display_messages  前端展示消息（用户可见的对话记录）
    harness_traces    阶段流转记录（可观测/审计）

删除会话时还必须清理 LangGraph checkpoint 三张表，否则服务端 thread
会留下孤立的 checkpoint，持续占用空间并在统计里表现为重复会话。

这里只做数据访问，不含任何 Agent 生命周期或 HTTP 语义。
"""

from __future__ import annotations

import json
from datetime import datetime

from psycopg.types.json import Jsonb

from app.repositories.postgres import get_pool
from app.services.langgraph_client import server_thread_id
from erpflow.config import AGENT_DB_SCHEMA


def _table(name: str) -> str:
    return f"{AGENT_DB_SCHEMA}.{name}"


def _iso(value) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value or "")


async def save_conversation(thread_id: str, user_id: str, title: str = "新对话") -> None:
    """写入/更新会话元数据（upsert，created_at 只在首次插入时写）。"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"""
                INSERT INTO {_table("conversations")}
                    (thread_id, user_id, title, created_at, updated_at)
                VALUES (%s, %s, %s, now(), now())
                ON CONFLICT (thread_id) DO UPDATE SET
                    user_id = EXCLUDED.user_id,
                    title = EXCLUDED.title,
                    updated_at = now()
                """,
                (thread_id, user_id, title),
            )


async def get_conversations(user_id: str) -> list:
    """按最近更新时间倒序列出用户的会话。"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"""
                SELECT thread_id, user_id, title, created_at, updated_at
                  FROM {_table("conversations")}
                 WHERE user_id = %s
                 ORDER BY updated_at DESC
                """,
                (user_id,),
            )
            rows = await cur.fetchall()
    return [
        {
            "thread_id": row["thread_id"],
            "user_id": row["user_id"],
            "title": row["title"],
            "created_at": _iso(row["created_at"]),
            "updated_at": _iso(row["updated_at"]),
        }
        for row in rows
    ]


async def get_conversation_user_id(thread_id: str) -> str | None:
    """查询会话归属，供 resume/state 选择正确的用户 Agent。"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"SELECT user_id FROM {_table('conversations')} WHERE thread_id = %s",
                (thread_id,),
            )
            row = await cur.fetchone()
    return row["user_id"] if row else None


async def delete_conversation(thread_id: str) -> None:
    """硬删除会话及其消息、追踪和 LangGraph checkpoint（不可恢复）。"""
    pool = await get_pool()
    # LangGraph checkpoint 用 client thread id 的 UUID5，不是原始字符串。
    checkpoint_thread_id = server_thread_id(thread_id)
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # 先清 checkpoint 子表，避免留下无法从 UI 访问、却持续占空间的 thread。
            for table in (
                "checkpoint_writes",
                "checkpoint_blobs",
                "checkpoints",
            ):
                await cur.execute(
                    f"DELETE FROM {_table(table)} WHERE thread_id = %s",
                    (checkpoint_thread_id,),
                )
            await cur.execute(
                f"DELETE FROM {_table('conversations')} WHERE thread_id = %s",
                (thread_id,),
            )
            await cur.execute(
                f"DELETE FROM {_table('display_messages')} WHERE thread_id = %s",
                (thread_id,),
            )
            await cur.execute(
                f"DELETE FROM {_table('harness_traces')} WHERE thread_id = %s",
                (thread_id,),
            )


async def save_display_messages(thread_id: str, messages: list) -> None:
    """整体覆盖保存前端展示消息（流式过程中会被节流调用）。"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"""
                INSERT INTO {_table("display_messages")}
                    (thread_id, messages, updated_at)
                VALUES (%s, %s, now())
                ON CONFLICT (thread_id) DO UPDATE SET
                    messages = EXCLUDED.messages,
                    updated_at = now()
                """,
                (thread_id, Jsonb(messages)),
            )


async def get_display_messages(thread_id: str) -> list:
    """读取前端展示消息；没有记录时返回空列表。"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"SELECT messages FROM {_table('display_messages')} WHERE thread_id = %s",
                (thread_id,),
            )
            row = await cur.fetchone()
    if not row:
        return []
    messages = row["messages"]
    if isinstance(messages, str):
        try:
            return json.loads(messages)
        except ValueError:
            return []
    return messages or []


async def save_harness_trace(thread_id: str, trace: list) -> None:
    """保存 Harness 阶段流转 trace。

    记录 Planning → Executing → Result 的时间线，支持事后审计「哪一步卡住了」。
    """
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"""
                INSERT INTO {_table("harness_traces")}
                    (thread_id, trace, updated_at)
                VALUES (%s, %s, now())
                ON CONFLICT (thread_id) DO UPDATE SET
                    trace = EXCLUDED.trace,
                    updated_at = now()
                """,
                (thread_id, Jsonb(trace)),
            )
