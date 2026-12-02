# Engineering Design & Debugging Document: Local SQL & Business Glossary Analytics Agent

## 1. Upfront Verifiable Outcome & System Overview
> **Outcome:** Given a natural-language question about a local e-commerce analytics dataset and its business glossary, return the verified answer, the exact SQL query that produced it, and citations to the tables and glossary rules used.

The agent runs end-to-end across four local CSV tables (`customers`, `products`, `orders`, `support_tickets`) loaded into an isolated in-memory DuckDB instance alongside a Markdown business glossary (`data/glossary.md`). Every run follows four explicit stages—**Input $\rightarrow$ Plan $\rightarrow$ Retrieval & Reasoning $\rightarrow$ Output**—and emits both a human-readable trace (`logs/<run_id>.md`) and a structured trace (`logs/<run_id>.json`) recording the input, plan, every tool call (arguments, sanitized outputs, duration, parallel/sequential mode), final output, wall time, and token cost.

---

## 2. Privacy & Data Boundaries
Treat all retrieved data as customer data:
- **What never leaves the machine:** Raw CSV files, raw values of Restricted PII columns (`customers.full_name`, `customers.email`, `customers.phone`), unredacted customer support text containing inline contacts, and local credentials (`.env`). DuckDB runs with `SET enable_external_access = false` after loading `data/*.csv` at startup, blocking SQL file-access functions (`read_csv`, `COPY`, `ATTACH`).
- **What the model sees:** Table schemas (`get_table_schema` replaces Restricted PII samples with `[REDACTED_PII_COLUMN]`), compact column metadata, relevant glossary rules, and **aggregated or sanitized** SQL result rows (`max_rows <= 200`). `validate_sql` blocks queries referencing Restricted PII columns directly; `mask_pii_result_columns` masks PII columns if `SELECT *` is executed; `redact_pii` scrubs inline emails, phone numbers, and API keys (`gsk_*`, `Bearer ...`) from every string cell before returning tool outputs to GroqCloud.
- **What the logs keep:** `RunLogger` applies `sanitize_value` / `redact_pii` to inputs, plans, assistant messages, tool arguments/outputs, and final outputs before writing `.json`/`.md` files. *(Limitation observed in `Q19` (`TKT-5017`): regex redacts inline email/phone `[REDACTED_EMAIL], [REDACTED_PHONE]`, while unlabeled personal names inside free-text `notes` would require an additional local NER pass.)*

---

## 3. Concurrency Model
- **Runs in parallel (`ThreadPoolExecutor`):** Independent read-only retrieval calls—Stage 2 initial prefetching (`get_table_schema` + `search_glossary` from the plan) and any multi-tool reasoning turn consisting solely of read-only retrieval tools (`list_tables`, `get_table_schema`, `search_glossary`). Each worker thread acquires its own thread-safe DuckDB cursor (`self._conn.cursor()`) and closes it in `finally`.
- **Must NOT run in parallel:**
  1. **Multi-turn reasoning loop:** Turn $t$ depends on tool outputs from Turn $t-1$.
  2. **SQL validation $\rightarrow$ execution:** `validate_sql` (read-only + PII + `EXPLAIN`) must succeed strictly before SQL execution.
  3. **Shared `RunLogger` state mutation:** Protected by a `threading.Lock` so concurrent tool threads never interleave or corrupt token/latency totals.
  4. **Batch evaluation under Groq free-tier TPM (`8,000` TPM):** Sequential pacing between runs (`--sleep 22`) prevents self-inflicted rate-limit storms.

---

## 4. Phase 2: Debugging from 24 Varied Runs

### 4.1 Real Bug Exposed by Logs
- **Symptom:** Running the tagged `phase-1` agent (`openai/gpt-oss-20b`) across 24 varied inputs (`eval/questions.py`) produced **4 immediate Stage 1 crashes** out of the 20 non-quota-limited runs (`Q02`, `Q04`, `Q20`, `Q23` — 20% crash rate): `plan: null`, `tokens: 0`, `status: error` with `BadRequestError`.
- **Hypotheses & Log Trail:**
  - *Hypothesis 1 (Question formatting / SQL complexity broke JSON syntax):* **Killed** by exact error payloads in `logs/phase1_eval/20261202_171155_3f8f36.md` (`Q02`, line 58) and `20261202_170445_c583fd.md` (`Q04`):
    > `'code': 'json_validate_failed', 'failed_generation': ''`
    > `'failed_generation': 'max completion tokens reached before generating a valid document'`
  - *Hypothesis 2 (Confirmed):* `gpt-oss-20b` (and `120b`) is a reasoning model whose internal reasoning tokens count against `max_tokens`. In `phase-1`, `_create_plan` set `max_tokens=400` with strict `response_format={"type": "json_object"}`. Multi-table (`Q02`, `Q04`), out-of-scope (`Q20`), and synonym (`Q23`) queries exhausted 400 reasoning tokens before emitting JSON, causing Groq's strict JSON validator to reject the response with HTTP 400.
  - *(Secondary observation in `Q05`, `20261202_170708_45bddd.md`):* Even when successful, `Q05` used an `INNER JOIN` on `orders`, silently omitting the zero-revenue `Governance` category.
- **Fixes Considered & Rejected:**
  1. *Switch default model to `qwen/qwen3.8-27b`:* Tested in `logs/smoke_varied/` — **rejected** because `qwen/qwen3.8-27b` crashed on 4/4 varied inputs with `400 tool_use_failed` (hallucinating `'execute_q'`, `'execute_search'`, `'list tables'`).
  2. *Remove Stage 1 planning:* **Rejected** because run logs require an explicit plan and Stage 1 drives Stage 2 parallel retrieval.
  3. *Increase `max_tokens` alone while keeping `response_format={"type": "json_object"}`:* **Rejected** because any occasional reasoning overflow would still trigger an unrecoverable HTTP 400 crash.
- **Chosen Fix:** Set `reasoning_effort="low"` strictly during Stage 1 planning (`_create_plan`), raise planning `max_tokens` from `400` to `1200`, drop strict server-side `json_object` rejection in favor of `_extract_json_object` with a deterministic fallback plan, add an execution invariant rejecting any unexecuted `sql_query` if `execute_sql` has not succeeded, and clarify `LEFT JOIN` preservation in the reasoning prompt.

### 4.2 Log-Evidenced Feature: Token-Budgeted Retrieval Compression & Single-Pass SQL Execution
- **Log Evidence (`eval/analyze_logs.py` on `logs/phase1_eval`):**
  1. **Reasoning dominated cost:** The `reason` stage consumed **93.4% of all tokens** (`200,454 / 214,562`, averaging **13,270 tokens** and **68.3s** per successful run, peaking at **34,724 tokens / 203s** in `Q16`).
  2. **Quota exhaustion:** Every SQL-executing Phase 1 run breached Groq's `8,000 TPM` limit mid-run (triggering 25–50s 429 retries) and the 24-question sweep hit Groq's `200,000 TPD` ceiling on `Q19`, `Q21`, `Q22`, and `Q24`.
  3. **Root causes in logs:**
     - **100% redundant validation round-trip (`15/15` SQL runs):** Every SQL run called `validate_sql` on Turn 2 and then `execute_sql` on Turn 3 with the identical query, even though `execute_sql` already calls `validate_sql`.
     - **Bloated, duplicated prefetch context:** Indented JSON schemas (`~1,200` tokens/table) and un-deduplicated `search_glossary` matches repeated the exact same rule 2–3× per prompt (`Q04`, `Q05`, `Q14`, `Q16`) and pulled noise (`"Zero"` in `"Zero-Copy Governance Pack"` matched `"zero revenue"` in `Q16`).
- **Implemented Feature:**
  1. `format_schema_compact` replaces verbose schema JSON with single-line DDL + low-cardinality enum values (cutting schema context ~70–85%).
  2. Stopword/synonym scoring (`_GLOSSARY_STOPWORDS`, `_GLOSSARY_SYNONYMS`) + cross-query title deduplication removes duplicate/noisy glossary snippets.
  3. Removed redundant `validate_sql` from exposed `TOOLS` (keeping `validate_sql` enforced inside `execute_sql`) + added an in-run read-only `tool_cache` (hit in `Q16` and `Q20`) + smart `try again in X.Xs` TPM retry parsing.

### 4.3 Before / After Verification (`eval/compare_phases.py`)
| Metric (24 Varied Inputs) | Phase 1 (`logs/phase1_eval`) | Phase 2 (`logs/phase2_eval`) | Delta |
|---|---:|---:|---:|
| Completion Rate (`status == ok`) | **16 / 24** (66.7%) | **24 / 24** (100.0%) | **+33.3 pp** |
| Avg Tokens / Successful Run | **13,270.0** | **4,749.7** | **-64.2%** |
| Avg Latency / Successful Run | **68,316.0 ms** (68.3s) | **8,526.5 ms** (8.5s) | **-87.5% (8.0× faster)** |
| Total Sweep Wall Time (24 runs) | **1,160.6 s** | **204.6 s** | **-82.4%** |
| `Q05` `Governance` `LEFT JOIN` | Dropped (`INNER JOIN`) | Included (`NULL`, `NULLIF`-safe) | Fixed |

---

## 5. Engineering Choices (Chosen, Rejected, Why)

| Area | Chosen | Rejected | Why |
|---|---|---|---|
| **Model** | `openai/gpt-oss-120b` / `20b` on GroqCloud | `qwen/qwen3.8-27b`, `llama-3.3-70b-versatile` | Llama 3.3 70B is retired from Groq's free tier; `qwen3.8-27b` failed 4/4 smoke tool calls (`execute_q`, `list tables`). `gpt-oss` supports `reasoning_effort`, fast inference, and reliable tool calling once Stage 1 `max_tokens` is fixed. |
| **Tools** | 4 tools (`list_tables`, `get_table_schema`, `search_glossary`, `execute_sql` w/ internal `validate_sql`) | Exposing `validate_sql` separately; Python/bash execution tool | Separate `validate_sql` caused a redundant 3.5k-token LLM turn on 15/15 SQL runs; arbitrary Python/shell tools widen security risk unnecessarily. |
| **Retrieval Design** | In-memory DuckDB (`enable_external_access=false`) + keyword/synonym Markdown glossary search | Vector DB / embeddings RAG, SQLite | Exact SQL over structured CSVs avoids embedding chunk hallucination; DuckDB supports modern analytical SQL (`EXTRACT`, `NULLIF`) and thread-safe cursors. Small glossary (`~60` lines) needs no vector index. |
| **Error Handling** | DuckDB `EXPLAIN` error feedback to LLM (`Q21`, `Q24` self-corrected), TPM-aware backoff, Stage 1 fallback plan, unexecuted-SQL guard | Failing on first SQL error, blind long retries on TPD exhaustion, trusting unexecuted numbers | Feeding binder errors back lets the agent self-heal in 1 turn; blocking fabricated SQL without `execute_sql` preserves verifiability. |
| **Tests** | 12 unit/integration tests (`pytest`: privacy, SQL guards, DuckDB concurrency, mocked invariants) + 24-input live eval + log analyzer | Manual ad-hoc spot checks only | Fast deterministic unit tests catch privacy/SQL regressions in ~1.3s without API calls; 24 live inputs uncover real LLM/API failure modes. |

---

## 6. AI Coding Assistant Disclosure
An AI coding assistant was used to scaffold modules, write unit tests, and iterate on Phase 2 refactors. Two concrete mistakes it introduced that we caught and fixed:
1. **Executing tools on malformed JSON arguments:** In the initial Phase 1 `src/agent.py`, when `json.loads(tc.function.arguments)` failed, the loop recorded `parse_errors[idx]` yet still passed `args = {}` into `_execute_tool_batch`, running an invalid call before discarding the output. Fixed by skipping indices in `parse_errors` prior to dispatch.
2. **Trusting `reasoning_effort="low"` and unverified JSON in Stage 3:** In our first Phase 2 prototype (`logs/phase2_smoke`), applying `reasoning_effort="low"` in Stage 3 caused `gpt-oss-120b` to skip calling `execute_sql` on `Q01` (fabricating `$1,842,315.27` instead of `$606,660.44`) and omit the `orders` join on `Q04`. Auditing outputs against ground truth caught both immediately; we restricted `reasoning_effort="low"` to Stage 1 only and added the `sql_executed_count` verification guard.
