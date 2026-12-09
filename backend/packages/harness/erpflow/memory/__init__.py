"""Minimal cross-session memory: facts + episodes, no profile, no review queue."""

from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .injection import MEMORY_SLOT, build_block
from .preferences import PREFERENCES_SLOT, build_preferences_block, resolve_preference
from .repository import MemoryRepository, get_memory_repository, reset_memory_repository
from .tools import manage_memory, manage_preference, read_memory, remember, set_preference
from .worker import MemoryWorker

__all__ = [
    "DEFAULT_MEMORY_CONFIG",
    "MemoryConfig",
    "MEMORY_SLOT",
    "PREFERENCES_SLOT",
    "MemoryRepository",
    "MemoryWorker",
    "build_block",
    "build_preferences_block",
    "get_memory_repository",
    "reset_memory_repository",
    "resolve_preference",
    "manage_memory",
    "manage_preference",
    "read_memory",
    "remember",
    "set_preference",
]