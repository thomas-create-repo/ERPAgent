# Prompt tree

All model instructions and deterministic Chinese rules live here, one TOML
domain per file. Python modules load them through `erpflow.prompts.loader`.

```
prompts/
├── agent/
│   ├── main.toml              # main system prompt
│   ├── tooling.toml           # tool + delegation guide (replaces AGENTS.md)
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
    ├── report-writer.toml     # 多步调研 + 长文写作（只读，不画图）
    ├── procurement-order.toml
    ├── output_contract.toml   # output-contract fragments
    └── delegation.toml        # delegation-context fragments
```

## Assembled system prompt

主 Agent 的 system prompt 由三段拼成，**不再**通过 deepagents 的
`memory=[AGENTS.md]` 注入（那会额外带上 ~5.1k 字符的英文记忆指南，
并与项目自己的三层记忆争夺“怎么写记忆”的解释权）：

```
get_prompt("agent/main")         # 角色 / 流程 / 能力 / 规范 / Markdown 格式
+ get_prompt("agent/tooling")    # 工具清单 + 委派要点 + 错误处理
+ get_prompt("agent/memory_usage")  # 三层记忆使用规范（记忆工具开启时）
+ delegation protocol（由 subagents/*.yaml 生成）
+ LIVE_SKILL_CATALOG 占位符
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
