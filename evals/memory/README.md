# Memory V2 eval

Offline, deterministic regression suite for the memory pipeline.

```bash
cd /path/to/ERP-AGENT-open-source
PYTHONPATH=backend/packages/harness \
backend/.venv/bin/python evals/memory/run.py
```

- Uses `MEMORY_TEST_DB_URL`, then `ERP_DB_URL`, then the local compose default.
- Creates a throwaway `agent_memory_eval_*` schema and drops it afterwards.
- No real LLM call: consolidation/gate cases supply the model's JSON response;
  this tests filters, budget, review queue and contradiction handling, not model
  quality.
- Exit code is non-zero if any case fails.

Covered:

| Case | What it proves |
|---|---|
| `retrieval-profile` | pinned profile/preferences are injected without retrieval |
| `retrieval-supplier-fact` | jieba + FTS recalls a Chinese supplier fact |
| `retrieval-empty-query` | unsearchable query does not fall back to recent facts |
| `gate-skip` / `gate-retrieve` | retrieval gate decisions |
| `consolidation-kept` | profile + fact + episode are written |
| `consolidation-ops-state` | tool errors / assistant state are dropped |
| `consolidation-restates` | memory just read is not stored again |
| `consolidation-high-impact` | price/policy facts go to the review queue |
| `contradiction` | old value is invalidated, new value is active |
| `duplicate` | same fact stored twice keeps one active version |

Add a case in `dataset.py` and a branch in `run.py` when you add a new rule.