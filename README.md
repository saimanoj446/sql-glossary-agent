# Local SQL & Business Glossary Analytics Agent

**Upfront Verifiable Outcome:**
> Given a natural-language question about a local e-commerce analytics dataset and its business glossary, return the verified answer, the exact SQL query that produced it, and citations to the tables and glossary rules used.

## Quickstart (3 Commands)

```bash
git clone https://github.com/saimanoj446/sql-glossary-agent.git && cd sql-glossary-agent
pip install -r requirements.txt
GROQ_API_KEY=your_groq_api_key python main.py "What was total net revenue in Q3 2025?"
```

*(On Windows PowerShell: copy `.env.example` to `.env`, add `GROQ_API_KEY=...`, then run `.venv\Scripts\python.exe main.py "What was total net revenue in Q3 2025?"`.)*

## Repository Structure

- `main.py` — CLI entry point printing answer, SQL, citations, token/latency cost, and log paths.
- `src/agent.py` — Planning, parallel retrieval, reasoning loop, execution verification, and retry logic.
- `src/retrieval.py` — Isolated in-memory DuckDB store (`enable_external_access=false`), SQL validator (`EXPLAIN` + read-only + PII checks), compact schema formatter, and glossary search.
- `src/privacy.py` — Restricted PII column blocking/masking (`full_name`, `email`, `phone`) and regex scrubbing of emails, phone numbers, and API credentials.
- `src/logger.py` — Writes per-run `logs/<run_id>.md` and `logs/<run_id>.json` traces (input, plan, tool inputs/outputs, final output, latency, and token cost).
- `data/` — Deterministic CSV tables (`customers.csv`, `products.csv`, `orders.csv`, `support_tickets.csv`) and `glossary.md`.
- `eval/` — 24-question varied benchmark (`questions.py`, `run_eval.py`, `analyze_logs.py`, `compare_phases.py`, `audit_runs.py`).
- `logs/phase1_eval/` & `logs/phase2_eval/` — Full Phase 1 and Phase 2 evaluation logs.
- `docs/engineering_doc.md` — <=4-page engineering design & debugging document.
- `docs/demo_script.md` — ~3-minute screen+voice video walkthrough script.

## Running Tests & Comparisons

```bash
pytest -v
python eval/compare_phases.py
```
