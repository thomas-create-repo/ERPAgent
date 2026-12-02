"""Load prompt files from the project prompt tree.

Every prompt/rule domain is a separate TOML file under ``erpflow/prompts``.
Set ``ERPFLOW_PROMPTS_DIR`` to an alternate tree for local overrides.
"""
from __future__ import annotations

import os
import tomllib
from functools import cache
from pathlib import Path
from typing import Any

DEFAULT_PROMPTS_DIR = Path(__file__).resolve().parent


def prompts_dir() -> Path:
    return Path(os.getenv("ERPFLOW_PROMPTS_DIR") or DEFAULT_PROMPTS_DIR)


def load_config_file(path: str | os.PathLike[str]) -> dict[str, Any]:
    with Path(path).open("rb") as handle:
        return tomllib.load(handle)


@cache
def load_config(name: str) -> dict[str, Any]:
    """Load ``prompts/<name>.toml`` (name is slash-separated, no suffix)."""
    path = prompts_dir() / f"{name}.toml"
    return load_config_file(path)


def get_prompt(name: str, key: str = "prompt") -> str:
    return str(load_config(name)[key]).strip("\n")


def get_patterns(name: str) -> dict[str, str]:
    return {
        pattern_name: str(pattern).strip("\n")
        for pattern_name, pattern in load_config(name)["patterns"].items()
    }