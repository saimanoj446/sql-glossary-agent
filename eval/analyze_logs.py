"""Aggregate and analyze structured JSON run logs for Phase 2 evidence."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def analyze(logs_dir: Path) -> None:
    files = sorted(p for p in logs_dir.glob("*.json"))
    if not files:
        print(f"No JSON logs found in {logs_dir}")
        return

    runs = [json.loads(p.read_text(encoding="utf-8")) for p in files]
    print(f"=== Log Analysis for {logs_dir} ({len(runs)} runs) ===\n")

    status_counts = Counter()
    total_tokens = 0
    total_prompt = 0
    total_completion = 0
    total_wall_ms = 0.0
    stage_tokens = Counter()
    stage_latency = defaultdict(float)
    tool_counts = Counter()
    tool_failures = Counter()
    duplicate_tool_calls = 0
    runs_with_duplicates = 0
    sql_error_runs = 0
    parallel_batches = 0

    for run in runs:
        status = (run.get("final_output") or {}).get("status", "unknown")
        status_counts[status] += 1
        totals = run.get("totals", {})
        total_tokens += totals.get("total_tokens", 0)
        total_prompt += totals.get("prompt_tokens", 0)
        total_completion += totals.get("completion_tokens", 0)
        total_wall_ms += totals.get("wall_time_ms", 0.0)
        parallel_batches += totals.get("parallel_batches", 0)

        for lc in run.get("llm_calls", []):
            st = lc.get("stage", "unknown")
            stage_tokens[st] += lc.get("total_tokens", 0)
            stage_latency[st] += lc.get("latency_ms", 0.0)

        seen_calls = set()
        run_had_dup = False
        run_had_sql_err = False
        for tc in run.get("tool_calls", []):
            name = tc.get("tool_name", "")
            tool_counts[name] += 1
            if not tc.get("ok", True):
                tool_failures[name] += 1
                if name in {"validate_sql", "execute_sql"}:
                    run_had_sql_err = True
            sig = (name, json.dumps(tc.get("arguments", {}), sort_keys=True))
            if sig in seen_calls:
                duplicate_tool_calls += 1
                run_had_dup = True
            seen_calls.add(sig)

        if run_had_dup:
            runs_with_duplicates += 1
        if run_had_sql_err:
            sql_error_runs += 1

    n = len(runs)
    print(f"Statuses: {dict(status_counts)}")
    print(f"Total tokens: {total_tokens} (avg {total_tokens / n:.1f}/run)")
    print(f"  Prompt tokens: {total_prompt} | Completion tokens: {total_completion}")
    print(f"Total wall time: {total_wall_ms / 1000:.2f}s (avg {total_wall_ms / n:.1f}ms/run)")
    print(f"Parallel batches across runs: {parallel_batches}")
    print(f"Duplicate identical tool calls: {duplicate_tool_calls} across {runs_with_duplicates}/{n} runs")
    print(f"Runs with SQL validation/execution error: {sql_error_runs}/{n}\n")

    print("LLM cost by stage:")
    for st, tok in stage_tokens.most_common():
        print(f"  - {st}: {tok} tokens ({100.0 * tok / max(total_tokens, 1):.1f}%), {stage_latency[st]:.1f}ms total")

    print("\nTool call counts & failures:")
    for name, cnt in tool_counts.most_common():
        fails = tool_failures[name]
        print(f"  - {name}: {cnt} calls, {fails} failures")

    # Show top 5 most expensive runs
    by_tokens = sorted(runs, key=lambda r: r.get("totals", {}).get("total_tokens", 0), reverse=True)
    print("\nTop 5 highest-token runs:")
    for r in by_tokens[:5]:
        t = r.get("totals", {})
        print(
            f"  - {r['run_id']}: {t.get('total_tokens')} tokens | "
            f"{t.get('llm_call_count')} LLM calls | {t.get('tool_call_count')} tool calls | "
            f"Q: {r['input'][:70]}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze run logs in a directory.")
    parser.add_argument("logs_dir", help="Path to directory with run JSON files.")
    args = parser.parse_args()
    analyze(Path(args.logs_dir))


if __name__ == "__main__":
    main()
