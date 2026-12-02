"""Main-agent system prompts, loaded from ``memory.toml``."""

from .rules import prompt

MAIN_SYSTEM_PROMPT = prompt("main_system")
MEMORY_USAGE_PROMPT = prompt("memory_usage")