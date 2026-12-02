# ~3-Minute Demo Video Script (Screen + Voice)

Target runtime: **~3:00–3:30** (strictly under 4 minutes).

## Setup Before Recording
1. Terminal open in `c:\Users\SAI MANOJ\Downloads\e6data` with `.venv` active (`GROQ_API_KEY` loaded from `.env`).
2. Have two terminal tabs or commands ready (or switch cleanly using `git checkout phase-1` -> `git checkout main`).
3. Keep `logs/phase1_eval/20261202_171155_3f8f36.md` (`Q02` crash) and `eval/compare_phases.py` output handy.

---

## 0:00 – 0:45 | Phase 1: Agent Reaching Its Outcome + Stranger-Readable Log
- **On screen:** Show `README.md` (1-sentence outcome + 3 commands), run Phase 1 on `Q01`:
  ```powershell
  git checkout phase-1
  .venv\Scripts\python.exe main.py "What was total net revenue in Q3 2025?" --model openai/gpt-oss-20b
  ```
  *(Note: if `gpt-oss-20b` TPD is tight, or better yet show the real saved Phase 1 `Q01` run `logs/phase1_eval/20261202_170418_1247d5.md` or run live with `openai/gpt-oss-20b`!)*
- **Voice:**
  > "My agent answers natural-language analytics questions over local DuckDB CSV tables and a Markdown business glossary, returning a verified answer, the exact SQL query, and citations. Every run writes a log a stranger can follow: input, plan, every tool call with parallel vs sequential markers, final output, and exact token/time cost. Notice in Phase 1 this simple Q3 revenue query took 11,195 tokens and 26 seconds."

## 0:45 – 1:55 | Phase 2 Bug: Before & After the Fix
- **On screen (Before):** Run `Q02` or `Q04` on `phase-1` (or show `logs/phase1_eval/20261202_171155_3f8f36.md`):
  ```powershell
  .venv\Scripts\python.exe main.py "Break down 2025 net revenue and eligible order count by customer segment and region." --model openai/gpt-oss-20b
  ```
- **Voice:**
  > "Running 24 varied inputs in Phase 1 exposed a real 20% crash rate—4 out of 20 non-quota-limited queries crashed right in Stage 1 planning with `plan: null` and `0` tokens. Checking the log showed `json_validate_failed: max completion tokens reached before generating a valid document`. Because `gpt-oss` is a reasoning model, its hidden reasoning ate our `max_tokens=400` cap before emitting JSON."
- **On screen (Fix & After):** Run `git checkout main`, show the diff in `src/agent.py` (`reasoning_effort="low"` in `_create_plan`, `max_tokens=1200`, graceful fallback, plus `sql_executed_count` guard), and run `Q02` live on Phase 2:
  ```powershell
  git checkout main
  .venv\Scripts\python.exe main.py "Break down 2025 net revenue and eligible order count by customer segment and region."
  ```
- **Voice:**
  > "In Phase 2, adding `reasoning_effort='low'` for planning, raising `max_tokens` to 1200, and removing brittle strict JSON rejection fixes the crash—`Q02` now completes cleanly in ~4 seconds with full segment/region breakdown."

## 1:55 – 3:10 | Phase 2 Feature: Log-Driven Token & Latency Optimization
- **On screen:** Run `eval/compare_phases.py` in terminal, then open `logs/phase2_eval/20261202_180510_89e326.md` (`Q05`) or run `Q05` live:
  ```powershell
  .venv\Scripts\python.exe eval\compare_phases.py
  .venv\Scripts\python.exe main.py "Compute net revenue, COGS, and effective margin percentage for every product category in products."
  ```
- **Voice:**
  > "Analyzing the Phase 1 logs showed the reasoning stage consumed 93.4% of all tokens—averaging 13,270 tokens and 68 seconds per run—breaching Groq's 8,000 TPM limit on every SQL query and exhausting the 200k daily limit. Two log findings caused this: 15 out of 15 SQL runs wasted an extra LLM turn calling `validate_sql` right before `execute_sql`, and un-deduplicated indented JSON schemas plus noisy glossary matches bloated prompts by ~3,500 tokens per turn."
  > "In Phase 2, we built compact DDL schema compression, glossary deduplication with stopword/synonym filtering, an in-run tool cache, and single-pass `execute_sql`. Across all 24 varied inputs, completion rose from 16/24 to 24/24, average tokens dropped 64.2% to 4,750, and latency dropped 87.5% from 68.3s to 8.5s—plus `Q05` now preserves zero-revenue `Governance` cleanly with `NULLIF`."
- **Closing (5s):** Mention `pytest -v` (12/12 passing) and thank the reviewers.
