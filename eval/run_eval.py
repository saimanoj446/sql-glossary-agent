"""Batch runner for the 24 varied evaluation questions."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.questions import EVAL_QUESTIONS
from src.agent import AnalyticsAgent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run 24 varied eval inputs and log everything.")
    parser.add_argument("--logs-dir", default="logs/phase1_eval", help="Output directory for run logs.")
    parser.add_argument("--version", default="phase-1", help="Version tag recorded in logs.")
    parser.add_argument("--model", default=None, help="Override Groq model ID.")
    parser.add_argument("--sleep", type=float, default=20.0, help="Seconds to pause after token-using runs for TPM headroom.")
    parser.add_argument("--limit", type=int, default=0, help="Optional cap on number of pending questions (0 = all).")
    parser.add_argument("--skip-existing", action="store_true", help="Skip question IDs already recorded in eval_summary.jsonl.")
    args = parser.parse_args(argv)

    logs_dir = Path(args.logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    summary_path = logs_dir / "eval_summary.jsonl"

    done_qids: set[str] = set()
    if args.skip_existing and summary_path.exists():
        for line in summary_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done_qids.add(json.loads(line)["qid"])

    questions = [q for q in EVAL_QUESTIONS if q["id"] not in done_qids]
    if args.limit > 0:
        questions = questions[: args.limit]
    agent = AnalyticsAgent(model=args.model, logs_dir=logs_dir, version=args.version)

    try:
        for idx, item in enumerate(questions, start=1):
            print(f"[{idx}/{len(questions)}] {item['id']}: {item['question']}", flush=True)
            res = agent.run(item["question"])
            record = {
                "qid": item["id"],
                "category": item["category"],
                "run_id": res.run_id,
                "status": res.status,
                "total_tokens": res.total_tokens,
                "wall_time_ms": res.wall_time_ms,
                "sql_query": res.sql_query,
                "answer_preview": res.answer[:220],
                "json_log": str(res.json_log_path),
            }
            with open(summary_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            print(
                f"   -> status={res.status} | tokens={res.total_tokens} | "
                f"time={res.wall_time_ms:.0f}ms | log={res.json_log_path.name}",
                flush=True,
            )
            if idx < len(questions) and args.sleep > 0:
                time.sleep(args.sleep if res.total_tokens > 0 else 2.0)
    finally:
        agent.store.close()

    print(f"\nCompleted {len(questions)} runs. Summary written to {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
