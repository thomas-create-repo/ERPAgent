# Memory quality check — 2026-11-27

Real-model check of the consolidation/retrieval pipeline, separate from the
deterministic `run.py` CI gate.

## Setup

- Model: `deepseek-flash` (non-thinking, temperature 0.1)
- Harness: `evals/memory/quality_run.py`
- Cases: `evals/memory/quality_cases.py` (23 labeled procurement conversations)
- Storage: throwaway `agent_memory_quality_*` schema; dropped after the run
- No real user data and no API keys are written to the report

```bash
cd /home/snape/github_repo/ERP-AGENT-open-source
PYTHONPATH=backend/packages/harness \
  backend/.venv/bin/python evals/memory/quality_run.py \
  --out /tmp/memory-quality-report.json
```

## Result

Two consecutive runs after the fixes: **23/23 cases passed** (no flakes).

| Metric | Result |
|---|---|
| Fact precision | 1.00 |
| Fact recall | 1.00 |
| Fact F1 | 1.00 |
| High-impact review recall | 7/7 |
| High-impact facts active without review | 0 |
| Profile recall | 6/6 |
| Forbidden/noise facts stored | 0 |
| No-update cases clean | 9/9 |
| Contradiction handling | 2/2 |
| Retrieval hit after write | 3/3 |
| LLM fallbacks | 0 |
| Avg latency | ~1.36 s |
| p95 latency | ~1.97 s |

The first baseline run was **14/23**. The jump is not from changing labels
until everything passed; it came from fixing pipeline defects listed below.

## Defects found and fixed

1. **Chinese conversations produced English memory.**
   The prompt was English and the model translated facts. Added an explicit
   same-language rule and a no-translation rule for supplier names, addresses,
   part numbers, units and dates (`memory/consolidation.py`).
2. **Tool-confirmed facts were dropped as artifact duplicates.**
   `distill` treated every tool note as artifact text, so a confirmed ERP
   lookup containing the supplier name looked like a report duplicate. Now only
   artifact-marked lines/extensions are passed to `is_artifact_duplicate`
   (`_artifact_text` in `memory/consolidation.py`).
3. **Chinese restatements were not detected.**
   `restates` used a word regex that saw an entire Chinese sentence as one
   token. It now uses jieba terms and compares numeric/date terms
   (`memory/filters.py`).
4. **Assistant-only quotes/report counts became facts.**
   Added `is_assistant_only`: a fact whose numeric evidence exists only in the
   assistant answer and not in the user message/tool result is dropped. This
   catches assistant price suggestions and report page/chart counts.
5. **Questions were converted into weak facts.**
   Facts like “the user is interested in X” inferred from a lookup are now
   treated as assistant/meta state; the prompt also explicitly forbids turning
   a question/request into a fact.
6. **Profile bypassed review and duplicated facts.**
   - High-impact clauses are stripped from profile summaries
     (`strip_high_impact`), so approval limits remain reviewable facts.
   - Part numbers, addresses, dates and quantities are stripped from profile
     (`strip_profile_details`).
   - Facts that duplicate a profile/preference summary are dropped
     (`duplicates_profile`), avoiding two copies of the same preference.
7. **`policy` category was too broad.**
   Every fact labeled `policy` went to review, including ordinary purchase
   decisions. Now only price category or actual price/approval/payment-term
   text triggers review; decisions stay as facts.
8. **Contradiction and duplicate rules** still work after the above:
   old values are invalidated, and a repeated fact keeps one active row.

## Caveats

- This is a 23-case synthetic suite, not real production traffic. It is large
  enough to catch routing/filter regressions, not enough to claim production
  precision.
- Labels are written by us; the score is only as good as those labels.
- The model is one configuration (`deepseek-flash`). Re-run with the production
  thinking model and with real multi-turn conversations before changing
  `MEMORY_FACT_MIN_CONFIDENCE` or `MEMORY_HIGH_IMPACT_REVIEW`.
- The harness applies `distill` + `apply_consolidation` directly; it does not
  exercise the journal worker, multiple processes, or UI approval flow.
- Prefer `evals/memory/run.py` for CI (deterministic, no network). Use this
  quality run before releases or prompt changes.

## Extending

Add a case to `quality_cases.py` with:

- `rows`: user/assistant/tool text
- `gold_facts`: `keywords` + `bucket` (`fact` or `review`)
- `gold_profile`: section + keywords
- `forbidden_facts` / `forbid` groups
- optional `seed`, `contradiction`, `query`, `retrieval_keywords`

Then run one case while iterating:

```bash
PYTHONPATH=backend/packages/harness \
  backend/.venv/bin/python evals/memory/quality_run.py \
  --case supplier-clean --out /tmp/quality-one.json
```