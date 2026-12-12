"""网关进程内后端（AGENT_BACKEND=local）的单测：不连 Docker / 模型。"""
import json
import unittest
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessageChunk

from app.services import chat_stream, chat_turn

THREAD_ID = "thread-local"
USER_ID = "user-local"
USERNAME = "小明"


async def _fake_stream(**_kwargs):
    """与 local_agent.stream_agent 同形状：``(namespace, mode, chunk)``。"""
    yield (), "values", {"phase": "planning"}
    yield (), "messages", (AIMessageChunk(content="你好"), {"langgraph_node": "model"})
    yield ("analyst:1",), "messages", (AIMessageChunk(content="子 Agent 输出"), {})
    yield (), "values", {"phase": "result"}


class ChatLocalBackendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.patches = ExitStack()
        self.patches.enter_context(
            patch.object(chat_stream, "_use_server_backend", return_value=False)
        )
        self.patches.enter_context(
            patch("app.services.local_agent.stream_agent", _fake_stream)
        )
        for step in (
            patch.object(chat_turn, "save_display_messages", AsyncMock()),
            patch.object(chat_turn, "save_harness_trace", AsyncMock()),
            patch.object(chat_turn, "save_conversation", AsyncMock()),
            patch.object(chat_stream, "save_display_messages", AsyncMock()),
            patch.object(chat_stream, "get_display_messages", AsyncMock(return_value=[])),
        ):
            self.patches.enter_context(step)

    def tearDown(self):
        self.patches.close()

    async def _collect(self):
        chunks = [
            chunk
            async for chunk in chat_stream.stream_chat_response(
                "查一下库存", THREAD_ID, USER_ID, USERNAME
            )
        ]
        events = []
        for item in chunks:
            if not item.startswith("event:"):
                continue
            lines = item.split("\n")
            events.append((lines[0][7:], json.loads(lines[1][6:])))
        return events

    async def test_local_stream_does_not_use_sdk_client(self):
        with patch.object(chat_stream, "get_client") as get_client:
            await self._collect()
        get_client.assert_not_called()

    async def test_local_stream_emits_phase_and_done(self):
        events = await self._collect()
        names = [name for name, _ in events]
        self.assertIn("phase", names)
        self.assertEqual(names[-1], "done")
        self.assertFalse(events[-1][1]["interrupted"])

    async def test_local_resume_passes_payload_to_stream_agent(self):
        seen = {}

        async def _capture(**kwargs):
            seen.update(kwargs)
            yield (), "values", {"phase": "executing"}

        with patch("app.services.local_agent.stream_agent", _capture):
            chunks = [
                chunk
                async for chunk in chat_stream.stream_chat_response(
                    "", THREAD_ID, USER_ID, USERNAME, {"decisions": [{"type": "approve"}]}
                )
            ]
        self.assertEqual(seen["thread_id"], chat_stream.server_thread_id(THREAD_ID))
        self.assertEqual(seen["resume_payload"]["resume"]["decisions"], [{"type": "approve"}])
        self.assertTrue(any(chunk.startswith("event: done") for chunk in chunks))
