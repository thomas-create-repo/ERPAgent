"""会话删除必须连带清理 LangGraph checkpoint。"""
from __future__ import annotations

import unittest
import uuid
from unittest.mock import AsyncMock, patch

from app.repositories import conversations as repo


class _Cursor:
    def __init__(self) -> None:
        self.executed: list[tuple[str, object]] = []

    async def execute(self, sql: str, params=None):
        self.executed.append((sql, params))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Connection:
    def __init__(self, cursor: _Cursor) -> None:
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Pool:
    def __init__(self, cursor: _Cursor) -> None:
        self._cursor = cursor

    def connection(self):
        return _Connection(self._cursor)


class ConversationCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def test_delete_conversation_cleans_checkpoint_tables(self):
        cursor = _Cursor()
        with patch.object(repo, "get_pool", AsyncMock(return_value=_Pool(cursor))):
            await repo.delete_conversation("thread-1")

        sql = "\n".join(statement for statement, _ in cursor.executed)
        for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            self.assertIn(f"DELETE FROM agent_state.{table}", sql)
        self.assertIn("DELETE FROM agent_state.conversations", sql)
        self.assertIn("DELETE FROM agent_state.display_messages", sql)
        self.assertIn("DELETE FROM agent_state.harness_traces", sql)

        expected = str(uuid.uuid5(uuid.NAMESPACE_URL, "erp-agent:thread-1"))
        checkpoint_params = [
            params
            for statement, params in cursor.executed
            if "checkpoint" in statement
        ]
        self.assertTrue(checkpoint_params)
        self.assertTrue(all(params == (expected,) for params in checkpoint_params))
