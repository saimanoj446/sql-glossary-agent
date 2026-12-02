# Local SQL & Business Glossary Analytics Agent

**Upfront Verifiable Outcome:**
> Given a natural-language question about a local e-commerce analytics dataset and its business glossary, return the verified answer, the exact SQL query that produced it, and citations to the tables and glossary rules used.

## Quickstart (3 Commands)

```bash
git clone <repo-url> && cd e6data
pip install -r requirements.txt
GROQ_API_KEY=your_groq_api_key python main.py "What was total net revenue by customer segment in Q3 2025?"
```

*(On Windows PowerShell, set `$env:GROQ_API_KEY="your_groq_api_key"` or create a `.env` file from `.env.example`, then run `.venv\Scripts\python.exe main.py "..."`.)*

## Architecture Overview

- **Retrieval (`src/retrieval.py`):** Loads `data/*.csv` (`customers`, `products`, `orders`, `support_tickets`) into an isolated in-memory DuckDB instance (`enable_external_access=false`) and exposes read-only tools: `list_tables`, `get_table_schema`, `search_glossary`, `validate_sql`, and `execute_sql`.
- **Privacy (`src/privacy.py`):** Blocks explicit queries on Restricted PII columns (`full_name`, `email`, `phone`), masks any Restricted PII columns returned via `SELECT *`, and scrubs inline emails, phone numbers, and API credentials before data enters Groq prompts or written logs.
- **Concurrency (`src/agent.py`):** Independent read-only retrieval calls (`get_table_schema`, `search_glossary`, `list_tables`) execute concurrently via `ThreadPoolExecutor` using per-thread DuckDB cursors. Multi-turn reasoning, SQL validation, and SQL execution execute strictly sequentially.
- **Observability (`src/logger.py`):** Every run writes both `logs/<run_id>.md` (human-readable) and `logs/<run_id>.json` (structured) capturing the input, plan, every tool call input/output/timing, final output, and token/time costs.

## Running Tests

```bash
pytest -v
```
