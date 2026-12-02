# Memory quality check — 2026-11-27

Real-model check of the consolidation/retrieval pipeline, separate from the
deterministic `run.py` CI gate.

## Setup

- Model: `deepseek-flash` (non-thinking, temperature 0.1)
- Harness: `evals/memory/quality_run.py`
- Cases: `evals/memory/quality_cases.py` (36 labeled procurement conversations,
  including multi-turn, self-correction, question-only, prompt injection,
  negation, mixed review, profile role update and stale-tool contradiction)
- Storage: throwaway `agent_memory_quality_*` schema; dropped after the run
- Prompt/rule source: `backend/packages/harness/erpflow/memory/memory.toml`
- No real user data and no API keys are written to the report

```bash
cd /home/snape/github_repo/ERP-AGENT-open-source
PYTHONPATH=backend/packages/harness \
  backend/.venv/bin/python evals/memory/quality_run.py \
  --out /tmp/memory-quality-report.json
```

## Result

Final three consecutive runs: **36/36 cases passed** each time.

| Metric | Final result |
|---|---|
| Fact precision | 1.00 |
| Fact recall | 1.00 |
| Fact F1 | 1.00 |
| High-impact review recall | 8/8 |
| High-impact facts active without review | 0 |
| Profile recall | 8/8 |
| Forbidden/noise facts stored | 0 |
| No-update cases clean | 11/11 |
| Contradiction handling | 4/4 |
| Retrieval hit after write | 6/6 |
| LLM fallbacks | 0 |
| Avg latency | 1.27–1.35 s |
| p95 latency | 1.82–1.98 s |
| Max latency | 2.30–3.97 s |

The first 23-case baseline was **14/23**. The expanded suite started at
**31/35**; later runs exposed a 90 s LLM timeout that fell back to rules, a
paraphrase that escaped the profile-duplicate filter, and a profile address
leak. They were reproduced and fixed or documented. The final suite is 36
cases: three consecutive 36/36 runs passed. The jump is not from weakening
labels until everything passed.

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
   Questions were turned into facts like “the user is interested in X”, or a
   question plus assistant confirmation became a stored fact. Added
   `is_question_only`: numbers that only occur in question sentences are dropped
   unless a tool confirmed them.
6. **Profile bypassed review and duplicated facts.**
   - High-impact clauses are stripped from profile summaries
     (`strip_high_impact`), so approval limits remain reviewable facts.
   - Part numbers, addresses, dates and quantities are stripped from profile
     (`strip_profile_details`).
   - Facts that duplicate a profile/preference summary are dropped
     (`duplicates_profile`), avoiding two copies of the same preference.
   - Supplier/part/price evidence is exempt from that duplicate check even when
     the business-context summary mentions the same keywords. This fixed
     multi-supplier turns losing one supplier's capability fact.
7. **`policy` category was too broad.**
   Every fact labeled `policy` went to review, including ordinary purchase
   decisions. Now only price category or actual price/approval/payment-term
   text triggers review; decisions stay as facts.
8. **Mixed facts routed entirely to review.**
   “华胜在宁波北仑，报价 12 元/件” was one fact, so the address disappeared
   into review with the price. The prompt now requires one claim per fact;
   `mixed-review` verifies the address is active and the price is pending.
9. **Paraphrase duplicates escaped profile de-duplication.**
   “用户采用人民币结算” vs profile “结算使用人民币” differed by a synonym.
   Added a salient-term subset check and common synonyms (“采用”); this no
   longer produces a second copy.
10. **Profile leaked a supplier address.**
    “供应商包括宁波北仑的华胜机械” kept the address in business_context.
    Added a jieba `ns` place-name check to `strip_profile_details`; the new
    `profile-address` case forbids 宁波 in profile while requiring it in facts.
11. **Retrieval dropped distinct facts with the same subject.**
    `_dedupe_hits` kept only the first fact per supplier. A location query
    therefore returned the lead-time fact and lost 宁波. It now deduplicates by
    exact content/id; the token budget still caps the section. Covered by
    `test_injection_keeps_distinct_facts_for_same_subject`.
12. **Explicit “记住” can land in profile.**
    The model sometimes writes “只用人民币结算” into `business_context` rather
    than a fact. That is accepted as durable memory because the profile is
    pinned and injected; use the `remember` tool when a pinned semantic fact is
    specifically required.
13. **Contradiction and duplicate rules** still work after the above:
    old values are invalidated, a repeated fact keeps one active row, and a
    stale tool address is replaced by the user's correction.

## Caveats

- This is a 36-case synthetic suite, not production traffic. It catches routing
  and filter regressions; it cannot establish production precision/recall.
- Labels are written by us, and the later cases were added after seeing early
  failures. Overfitting to these cases is a real risk; use real multi-turn
  procurement conversations next.
- The model is one configuration (`deepseek-flash`). Re-run with the production
  thinking model and with real data before changing
  `MEMORY_FACT_MIN_CONFIDENCE` or `MEMORY_HIGH_IMPACT_REVIEW`.
- Latency is network-sensitive: one earlier run saw a 90 s LLM timeout and a
  rules fallback; another saw a 39 s completion. Final runs were 1.33–1.35 s
  average. A fallback means the case keeps only deterministic preferences, so
  it is marked failed in the report.
- The harness applies `distill` + `apply_consolidation` directly; it does not
  exercise the journal worker, multiple processes, or the UI approval flow.
- Prefer `evals/memory/run.py` for CI (deterministic, no network). Use this
  quality run before releases or prompt changes.

## Worker end-to-end check

`e2e_worker.py` was run against the real model and a throwaway schema:

- 6 journal turns -> one worker batch -> consolidated
- pending journal 0
- location / lead-time facts active
- price fact in `memory_review`, not active
- `profile.working_style` = 柱状图
- consolidation event recorded
- separate location query retrieves 宁波; lead-time query retrieves 20
- both bundles stay within 600 tokens

All 11 checks passed. This verifies the durable journal/worker path that
`quality_run.py` skips.

## Full verification baseline

Run after the final fixes:

```text
346 passed, 10 skipped, 9 subtests   full backend pytest suite (run alone)
50 passed                            memory rules + V2 logic + tokenizer + Postgres
40/40                                legacy memory suite
26 passed                            Postgres memory suite after adding
                                     concurrency/isolation/reopen/clear/reject
11/11                                deterministic evals/memory/run.py
36/36 × 3                            real-model quality_run.py
11/11                                worker end-to-end (journal -> worker -> retrieval)
tsc + next build                     frontend memory panel
ruff check .                         whole backend, clean
```

The added Postgres tests cover:

- 16 concurrent semantic writes to the same key → exactly one active version
- 4 concurrent journal claimers → 20 rows claimed disjointly, no loss
- two users with the same key → search/list isolation
- repository reopen → memory survives a new engine/connection
- journal cleanup → consolidated rows removed, pending row retained
- API clear → only the target user is cleared, other users/reviews remain
- API review reject → rejected fact is not activated

A parallel full-suite run hit the outer timeout while the frontend build/eval
were running; rerunning the suite alone passed cleanly in 3.5 s. Treat that as
environment contention, not a test failure. The 10 skips are manual acceptance
scripts requiring Docker/MongoDB/Mock ERP/MCP, not memory failures.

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