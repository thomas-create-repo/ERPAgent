"""偏好存储配置。

这里只放跨会话的用户偏好（配置）；单次会话的上下文由 LangGraph
checkpointer 负责，不在本包内。
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class MemoryConfig:
    enabled: bool = True
    db_schema: str = "agent_memory"

    @classmethod
    def from_env(cls) -> MemoryConfig:
        return cls(
            enabled=_env_bool("MEMORY_ENABLED", True),
            db_schema=os.getenv("MEMORY_DB_SCHEMA", "agent_memory"),
        )


DEFAULT_MEMORY_CONFIG = MemoryConfig.from_env()