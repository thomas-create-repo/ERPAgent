# Prompt tree

All model instructions and deterministic Chinese rules live here, one TOML
domain per file. Python modules load them through `erpflow.prompts.loader`.

```
prompts/
├── agent/
│   ├── AGENTS.md              # deepagents memory/operating manual
│   ├── main.toml              # main system prompt
│   └── memory_usage.toml      # memory instructions appended to main
├── memory/
│   ├── gate.toml              # retrieval gate
│   ├── consolidation.toml     # batch consolidation + artifact pattern
│   ├── llm_extract.toml       # optional LLM preference extraction
│   ├── filters.toml           # ops/memory/transient/high-impact/question/profile patterns
│   └── extractor.toml         # deterministic keyword tables + supplier patterns
├── middleware/
│   └── order_intake.toml      # order-intent classifier
└── subagents/
    ├── sql-analyst.toml       # NL2SQL 子 Agent（只查询，不画图）
    ├── procurement-order.toml
    ├── output_contract.toml   # output-contract fragments
    └── delegation.toml        # delegation-context fragments
```

## Loading

```python
from erpflow.prompts import get_patterns, get_prompt, load_config

GATE_PROMPT = get_prompt("memory/gate")
FILTERS = get_patterns("memory/filters")
KEYS = load_config("memory/extractor")["extractor"]
```

Patterns are TOML literal strings. The caller decides whether to compile with
`re.IGNORECASE`; this keeps file content plain and reviewable.

## Overrides

Set `ERPFLOW_PROMPTS_DIR` before importing `erpflow` to use a different tree:

```bash
ERPFLOW_PROMPTS_DIR=/path/to/prompts python ...
```

The loader caches parsed files per process; restart after editing.