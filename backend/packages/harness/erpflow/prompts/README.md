# Prompt tree

All model instructions and deterministic Chinese rules live here, one TOML
domain per file. Python modules load them through `erpflow.prompts.loader`.

```
prompts/
├── agent/
│   ├── main.toml              # main system prompt
│   ├── tooling.toml           # tool + delegation guide (replaces AGENTS.md)
│   └── memory_usage.toml      # memory usage rules appended to main
├── memory/
│   ├── gate.toml              # retrieval gate
│   └── consolidation.toml     # turns -> facts + episode
├── middleware/
│   └── order_intake.toml      # order-intent classifier
└── subagents/
    ├── sql-analyst.toml       # NL2SQL 子 Agent（只查询，不画图）
    ├── report-writer.toml     # 多步调研 + 长文写作（只读，不画图）
    ├── procurement-order.toml
    ├── procurement-lifecycle.toml  # 请购 / RFQ / 收货 / 质检 / 退货
    ├── output_contract.toml   # output-contract fragments
    └── delegation.toml        # delegation-context fragments
```

## Assembled system prompt

主 Agent 的 system prompt 由三段拼成，**不再**通过 deepagents 的
`memory=[AGENTS.md]` 注入（那会额外带上 ~5.1k 字符的英文指南）：

```
get_prompt("agent/main")         # 角色 / 流程 / 能力 / 规范 / Markdown 格式
+ get_prompt("agent/tooling")    # 工具清单 + 委派要点 + 错误处理
+ get_prompt("agent/memory_usage")  # 记忆使用规范（记忆开启时）
+ delegation protocol（由 subagents/*.yaml 生成）
+ LIVE_SKILL_CATALOG 占位符
```

## Loading

```python
from erpflow.prompts import get_patterns, get_prompt, load_config

TOOLING = get_prompt("agent/tooling")
GATE = get_prompt("memory/gate")
CONFIG = load_config("middleware/order_intake")
```

Patterns are TOML literal strings. The caller decides whether to compile with
`re.IGNORECASE`; this keeps file content plain and reviewable.

## Overrides

Set `ERPFLOW_PROMPTS_DIR` before importing `erpflow` to use a different tree:

```bash
ERPFLOW_PROMPTS_DIR=/path/to/prompts python ...
```

The loader caches parsed files per process; restart after editing.
