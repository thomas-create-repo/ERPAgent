"""跨会话记忆配置（facts + episodes 极简版）。

刻意不包含：偏好抽取、profile / pinned 画像、人工确认队列。
所有参数都可用环境变量覆盖。
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class MemoryConfig:
    enabled: bool = True
    db_schema: str = "agent_memory"

    # 检索门控：off = 不自动检索（默认）；always = 总是检索；llm = 每轮小模型判断
    gate_mode: str = "off"
    gate_timeout_seconds: float = 1.5
    retrieval_k: int = 5
    episode_k: int = 2
    injection_chars: int = 1400

    # 写路径：默认关闭自动蒸馏。只有显式 remember / set_preference 才写。
    auto_consolidate: bool = False
    consolidate_every: int = 6
    consolidate_idle_seconds: int = 600
    worker_poll_seconds: float = 5.0
    llm_timeout_seconds: int = 30
    turn_ttl_days: int = 14

    # 容量上限（超出按最旧淘汰）
    max_facts: int = 300
    max_episodes: int = 200

    @classmethod
    def from_env(cls) -> MemoryConfig:
        return cls(
            enabled=_env_bool("MEMORY_ENABLED", True),
            db_schema=os.getenv("MEMORY_DB_SCHEMA", "agent_memory"),
            gate_mode=(os.getenv("MEMORY_GATE_MODE", "off") or "off").strip().lower(),
            gate_timeout_seconds=_env_float("MEMORY_GATE_TIMEOUT_SECONDS", 1.5),
            retrieval_k=_env_int("MEMORY_RETRIEVAL_K", 5),
            episode_k=_env_int("MEMORY_EPISODE_K", 2),
            injection_chars=_env_int("MEMORY_INJECTION_CHARS", 1400),
            auto_consolidate=_env_bool("MEMORY_AUTO_CONSOLIDATE", False),
            consolidate_every=_env_int("MEMORY_CONSOLIDATE_EVERY", 6),
            consolidate_idle_seconds=_env_int("MEMORY_CONSOLIDATE_IDLE_SECONDS", 600),
            worker_poll_seconds=_env_float("MEMORY_WORKER_POLL_SECONDS", 5.0),
            llm_timeout_seconds=_env_int("MEMORY_LLM_TIMEOUT_SECONDS", 30),
            turn_ttl_days=_env_int("MEMORY_TURN_TTL_DAYS", 14),
            max_facts=_env_int("MEMORY_MAX_FACTS", 300),
            max_episodes=_env_int("MEMORY_MAX_EPISODES", 200),
        )


DEFAULT_MEMORY_CONFIG = MemoryConfig.from_env()