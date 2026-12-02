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

## Real-model quality run

`quality_run.py` calls the configured non-thinking LLM through `distill`, writes
the result to a throwaway Postgres schema, and reports precision/recall, review
routing, false-memory rate, contradiction handling, retrieval hits and latency.

```bash
PYTHONPATH=backend/packages/harness \
  backend/.venv/bin/python evals/memory/quality_run.py \
  --out /tmp/memory-quality-report.json
```

This is a release/prompt-change check, not the CI gate. See
[`QUALITY.md`](QUALITY.md) for the latest result, findings and caveats.


## Worker end-to-end check

`e2e_worker.py` writes a journal, runs `MemoryWorker` with the real LLM, applies
the result in Postgres, and checks retrieval/review/event behavior.

```bash
PYTHONPATH=backend/packages/harness \
  backend/.venv/bin/python evals/memory/e2e_worker.py \
  --out /tmp/memory-worker-e2e.json
```

This is a manual integration check, not part of the deterministic CI gate.

## Prompt / rule source

The gate/consolidation prompts and deterministic Chinese patterns are not in
Python. They live in `backend/packages/harness/erpflow/memory/memory.toml` and
are loaded by `memory/rules.py`. Override locally with `MEMORY_RULES_FILE`.
