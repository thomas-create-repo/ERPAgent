"""用户偏好存储：跨会话只保留作用域配置。

单次会话的对话上下文由 LangGraph checkpointer（``agent_state`` schema）负责，
本包不保存事实、经历或对话日志。
"""

from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .preferences import PREFERENCES_SLOT, build_preferences_block, resolve_preference
from .repository import MemoryRepository, get_memory_repository, reset_memory_repository
from .tools import manage_preference, set_preference

__all__ = [
    "DEFAULT_MEMORY_CONFIG",
    "MemoryConfig",
    "PREFERENCES_SLOT",
    "MemoryRepository",
    "build_preferences_block",
    "get_memory_repository",
    "reset_memory_repository",
    "resolve_preference",
    "manage_preference",
    "set_preference",
]