"""Project prompt tree.

Prompts and deterministic rule patterns live in TOML files under this package.
Import from ``erpflow.prompts.loader``; do not embed prompt text in Python.
"""

from .loader import (
    DEFAULT_PROMPTS_DIR,
    get_patterns,
    get_prompt,
    load_config,
    load_config_file,
    prompts_dir,
)

__all__ = [
    "DEFAULT_PROMPTS_DIR",
    "get_patterns",
    "get_prompt",
    "load_config",
    "load_config_file",
    "prompts_dir",
]