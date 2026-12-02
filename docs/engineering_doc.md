# Engineering Design & Debugging Doc: Local SQL & Glossary Agent

**Repository:** [https://github.com/saimanoj446/sql-glossary-agent](https://github.com/saimanoj446/sql-glossary-agent)

## 1. Verifiable Outcome & Architecture
**Outcome:** Given a natural-language question about a local e-commerce analytics dataset and its business glossary, return the verified answer, the exact SQL query that produced it, and citations to the tables and glossary rules used.

The agent loads four local CSVs (`customers`, `products`, `orders`, `support_tickets`) into an isolated in-memory DuckDB instance alongside `data/glossary.md`. Every run executes **Input → Plan → Retrieval & Reasoning → Output** and writes both a human-readable trace (`logs/<run_id>.md`) and structured JSON (`logs/<run_id>.json`) capturing input, plan, tool calls (inputs, sanitized outputs, parallel/sequential mode, duration), final output, wall time, and token cost.

## 2. Privacy & Data Boundaries
- **Never leaves the machine:** Raw CSVs, Restricted PII columns (`customers.full_name`, `customers.email`, `customers.phone`), unredacted support text with inline contacts, and `.env` keys. After startup CSV load, DuckDB executes `SET enable_external_access = false`, blocking `read_csv`, `COPY`, and `ATTACH`.
- **What the model sees:** Table schemas (`get_table_schema` replaces Restricted PII samples with `[REDACTED_PII_COLUMN]`), compact column metadata, relevant glossary rules, and aggregated/sanitized query rows (`max_rows <= 200`). `validate_sql` blocks queries referencing Restricted PII columns; `mask_pii_result_columns` masks PII columns on `SELECT *`; `redact_pii` scrubs emails, phone numbers, and API keys (`gsk_*`, `Bearer ...`) from tool outputs before calling GroqCloud.
- **What the logs keep:** `RunLogger` passes inputs, plans, messages, tool arguments/outputs, and final outputs through `sanitize_value` / `redact_pii` before writing disk logs. *(Documented limitation observed in `Q19` / `TKT-5017`: regex scrubs inline emails/phones to `[REDACTED_EMAIL]` and `[REDACTED_PHONE]`, while unlabeled personal names in free-text `notes` would require an additional local NER pass.)*

## 3. Concurrency Model
- **Runs in parallel (`ThreadPoolExecutor`):** Independent read-only retrieval calls—Stage 2 initial prefetch (`get_table_schema` + `search_glossary` from the plan) and multi-tool reasoning turns containing only read-only retrieval tools (`list_tables`, `get_table_schema`, `search_glossary`). Each worker opens and closes its own thread-safe DuckDB cursor (`self._conn.cursor()`).
- **Must NOT run in parallel:** (1) Sequential reasoning turns (Turn t depends on Turn t-1 outputs); (2) SQL validation → execution (`validate_sql` must succeed before DuckDB execution); (3) Shared `RunLogger` mutations (protected by `threading.Lock`); (4) Eval sweeps under Groq's `8,000` TPM cap (`--sleep 22` pacing).

## 4. Phase 2: Debugging & Log-Driven Improvement

### 4.1 Real Bug Exposed by 24 Varied Phase 1 Runs
- **Symptom:** Running tagged `phase-1` (`openai/gpt-oss-20b`) across 24 varied inputs (`eval/questions.py`) caused **4 immediate Stage 1 crashes** out of 20 non-quota runs (`Q02`, `Q04`, `Q20`, `Q23` — 20% crash rate): `plan: null`, `tokens: 0`, `status: error` (`BadRequestError`).
- **Hypotheses & Log Trail:**
  - *Hypothesis 1 (Question syntax broke JSON):* **Killed** by exact error lines in `logs/phase1_eval/20261202_171155_3f8f36.md` (`Q02`, line 58) and `20261202_170445_c583fd.md` (`Q04`): `'code': 'json_validate_failed', 'failed_generation': ''` and `'failed_generation': 'max completion tokens reached before generating a valid document'`.
  - *Hypothesis 2 (Confirmed):* `gpt-oss-20b`/`120b` is a reasoning model whose hidden reasoning counts against `max_tokens`. Phase 1 `_create_plan` set `max_tokens=400` with strict `response_format={"type": "json_object"}`. Multi-table (`Q02`, `Q04`), out-of-scope (`Q20`), and synonym (`Q23`) queries exhausted 400 reasoning tokens before emitting JSON, failing server-side JSON validation with HTTP 400. *(Secondary log finding in `Q05`, `20261202_170708_45bddd.md`: `INNER JOIN` silently dropped the zero-revenue `Governance` category.)*
- **Fixes Considered & Rejected:** (1) *Switch default to `qwen/qwen3.8-27b`* (`logs/smoke_varied/`) — **rejected** after 4/4 crashes on `400 tool_use_failed` (`execute_q`, `execute_search`, `list tables`). (2) *Drop Stage 1 plan* — **rejected** because logs require an explicit plan driving Stage 2 parallel retrieval. (3) *Raise `max_tokens` while keeping strict `json_object`* — **rejected** since any reasoning spike still triggers a fatal 400.
- **Chosen Fix:** Set `reasoning_effort="low"` strictly in Stage 1 (`_create_plan`), raise planning `max_tokens` to `1200`, drop strict server-side `json_object` in favor of `_extract_json_object` + deterministic fallback plan, add an `execute_sql` verification guard rejecting unexecuted `sql_query` answers, and clarify `LEFT JOIN` preservation in the reasoning prompt.

### 4.2 Log-Evidenced Feature: Retrieval Compression & Single-Pass SQL Execution
- **Log Evidence (`eval/analyze_logs.py` on `logs/phase1_eval`):** The `reason` stage consumed **93.4% of tokens** (`200,454 / 214,562`, averaging **13,270 tokens** and **68.3s** per successful run, peaking at **34,724 tokens / 203s** in `Q16`). Every SQL run breached Groq's `8,000 TPM` limit mid-run (25–50s retries) and hit the `200,000 TPD` cap on `Q19`, `Q21`, `Q22`, and `Q24`. Logs pinpointed two causes: (a) **15/15 SQL runs** wasted an extra LLM turn calling `validate_sql` right before `execute_sql` (which already runs `validate_sql`); (b) indented JSON schemas (`~1,200` tokens/table) and un-deduplicated `search_glossary` results repeated identical rules 2–3× per prompt (`Q04`, `Q05`, `Q14`, `Q16`) and injected noise (`"Zero"` matching `"zero revenue"`).
- **Feature Built:** `format_schema_compact` (single-line DDL + categorical enums), glossary stopword/synonym filtering + cross-query deduplication, single-pass `execute_sql` (removing redundant `validate_sql` from exposed `TOOLS`), in-run `tool_cache` (hit in `Q16`, `Q20`), and TPM-aware `try again in X.Xs` backoff.

### 4.3 Before / After Results (`eval/compare_phases.py`)
| Metric (24 Varied Inputs) | Phase 1 | Phase 2 | Delta |
|---|---|---|---|
| Completion Rate | 16 / 24 (66.7%) | 24 / 24 (100.0%) | +33.3 pp |
| Avg Tokens / Successful Run | 13,270.0 | 4,749.7 | -64.2% |
| Avg Latency / Successful Run | 68,316.0 ms (68.3s) | 8,526.5 ms (8.5s) | -87.5% (8.0× faster) |
| Total Sweep Wall Time | 1,160.6 s | 204.6 s | -82.4% |
| `Q05` `Governance` `LEFT JOIN` | Dropped (`INNER JOIN`) | Included (`NULL`, `NULLIF`-safe) | Fixed |

## 5. Engineering Choices (Chosen, Rejected, Why)
| Area | Chosen | Rejected | Why |
|---|---|---|---|
| Model | `openai/gpt-oss-120b` / `20b` (Groq) | `qwen/qwen3.8-27b`, `llama-3.3-70b-versatile` | Llama 3.3 70B left free tier; `qwen3.8-27b` failed 4/4 tool calls (`execute_q`). `gpt-oss` is reliable once Stage 1 `max_tokens` is fixed. |
| Tools | 4 tools (`list_tables`, `get_table_schema`, `search_glossary`, `execute_sql`) | Separate `validate_sql`; Python/shell tool | Separate `validate_sql` burned 3.5k tokens/run on 15/15 SQL queries; shell/Python tools add needless risk. |
| Retrieval | In-memory DuckDB (`enable_external_access=false`) + keyword/synonym glossary | Vector embeddings RAG, SQLite | Exact DuckDB SQL prevents chunk hallucination and gives thread-safe cursors + `NULLIF`; small glossary needs no vector DB. |
| Error Handling | DuckDB `EXPLAIN` feedback (`Q21`, `Q24` self-healed), TPM backoff, plan fallback, unexecuted-SQL guard | Failing on first SQL error, blind long retries, trusting unexecuted numbers | Binder feedback enables 1-turn recovery; blocking unexecuted SQL prevents fabricated metrics. |
| Tests | 12 `pytest` tests (privacy, SQL guards, concurrency, invariants) + 24-input live eval | Ad-hoc manual checks | Unit tests catch regressions in ~1.3s offline; 24 live runs expose real LLM/API failure modes. |

## 6. AI Coding Assistant Disclosure
An AI coding assistant scaffolded modules, tests, and Phase 2 refactors. Two bugs it introduced that we caught and fixed:
- **Executing tools on malformed JSON arguments:** Initial Phase 1 `src/agent.py` recorded `parse_errors[idx]` when `json.loads` failed yet still dispatched `args = {}` into `_execute_tool_batch` before discarding output. Fixed by skipping failed indices prior to dispatch.
- **Skipping SQL execution under `reasoning_effort="low"`:** In our first Phase 2 prototype (`logs/phase2_smoke`), setting `reasoning_effort="low"` in Stage 3 caused `gpt-oss-120b` to skip `execute_sql` on `Q01` (fabricating `$1,842,315.27` instead of `$606,660.44`) and omit `orders` in `Q04`. Auditing outputs against ground truth caught both; we restricted `reasoning_effort="low"` to Stage 1 only and enforced `sql_executed_count`.
