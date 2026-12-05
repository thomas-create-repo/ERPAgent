"""Flush sandbox outputs to RustFS at the end of each Agent run.

The sandbox is long-lived, so an explicit export is not the only way files can
be created. This middleware sweeps ``/mnt/user-data/outputs`` after every run
so charts/documents that the model forgot to export are still persisted.
"""
from __future__ import annotations

import asyncio
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState, Runtime

from ..backends.artifact_service import artifact_service
from ..backends.user_data import outputs_dir
from ..log_utils import middleware_logger
from ..memory.run_config import current_thread_id


class ArtifactFlushMiddleware(AgentMiddleware[AgentState[Any], None, Any]):
    def __init__(self, user_id: str) -> None:
        self._user_id = user_id
        self.tools = []

    @property
    def name(self) -> str:
        return "ArtifactFlushMiddleware"

    def after_agent(
        self, state: AgentState[Any], runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        self._flush(current_thread_id(runtime) or None)
        return None

    async def aafter_agent(
        self, state: AgentState[Any], runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        thread_id = current_thread_id(runtime) or None
        await asyncio.to_thread(self._flush, thread_id)
        return None

    def _flush(self, thread_id: str | None) -> None:
        if not artifact_service.enabled:
            return
        try:
            count = artifact_service.flush_outputs(
                self._user_id,
                outputs_dir(self._user_id),
                thread_id=thread_id,
            )
            if count:
                middleware_logger.info(
                    f"Flushed {count} artifact(s) for {self._user_id}"
                )
        except Exception as exc:
            middleware_logger.warning(
                f"Artifact flush failed for {self._user_id}: {exc}"
            )


__all__ = ["ArtifactFlushMiddleware"]
