"""CLI entry point for the local SQL & business glossary analytics agent."""

from __future__ import annotations

import argparse
import sys

from src.agent import OUTCOME_STATEMENT, AnalyticsAgent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the local DuckDB + GroqCloud SQL analytics agent."
    )
    parser.add_argument("question", help="Natural-language analytics question to answer.")
    parser.add_argument(
        "--model",
        default=None,
        help="Override GroqCloud model ID (defaults to GROQ_MODEL or openai/gpt-oss-120b).",
    )
    parser.add_argument(
        "--logs-dir",
        default=None,
        help="Directory to write per-run JSON and Markdown logs.",
    )
    args = parser.parse_args(argv)

    agent = AnalyticsAgent(model=args.model, logs_dir=args.logs_dir)
    try:
        result = agent.run(args.question)
    finally:
        agent.store.close()

    print(f"Outcome Goal: {OUTCOME_STATEMENT}")
    print(f"Run ID:       {result.run_id} ({result.status})")
    print(f"Answer:\n{result.answer}\n")
    if result.sql_query:
        print(f"SQL Query:\n{result.sql_query}\n")
    print(f"Tables Used:         {', '.join(result.tables_used) or 'None'}")
    print(f"Glossary Rules Used: {', '.join(result.glossary_rules_used) or 'None'}")
    if result.caveats:
        print(f"Caveats:             {result.caveats}")
    print(
        f"Cost & Latency:      {result.total_tokens} tokens | {result.wall_time_ms:.1f} ms"
    )
    print(f"Logs Written:        {result.md_log_path} | {result.json_log_path}")
    return 0 if result.status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
