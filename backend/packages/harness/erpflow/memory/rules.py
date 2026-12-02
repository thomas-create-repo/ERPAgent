"""Load memory prompts and domain rules from TOML.

Prompts and extraction/filter patterns are user-editable configuration; the
Python modules only compile and apply them. Override the file with
``MEMORY_RULES_FILE=/path/to/memory.toml``.
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

DEFAULT_RULES_PATH = Path(__file__).with_name("memory.toml")


def load_rules(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    rules_path = Path(path or os.getenv("MEMORY_RULES_FILE") or DEFAULT_RULES_PATH)
    with rules_path.open("rb") as handle:
        return tomllib.load(handle)


MEMORY_RULES = load_rules()
PROFILE_NOISE_WORDS = frozenset(
    str(value) for value in MEMORY_RULES["profile"]["noise_words"]
)
EXTRACTOR_RULES = MEMORY_RULES["extractor"]


def prompt(name: str) -> str:
    return str(MEMORY_RULES["prompts"][name]).strip("\n")


def pattern(name: str) -> str:
    return str(MEMORY_RULES["patterns"][name]).strip("\n")