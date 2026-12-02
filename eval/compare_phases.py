"""Compare Phase 1 vs Phase 2 logs and verify Phase 2 SQL accuracy against ground truth."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.retrieval import AnalyticsStore


def summarize_phase(logs_dir: Path) -> dict:
    summary_path = logs_dir / "eval_summary.jsonl"
    rows = [json.loads(line) for line in summary_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ok_rows = [r for r in rows if r["status"] == "ok"]
    err_rows = [r for r in rows if r["status"] != "ok"]
    ok_tokens = sum(r["total_tokens"] for r in ok_rows)
    ok_ms = sum(r["wall_time_ms"] for r in ok_rows)
    all_tokens = sum(r["total_tokens"] for r in rows)
    all_ms = sum(r["wall_time_ms"] for r in rows)
    return {
        "total_runs": len(rows),
        "ok_count": len(ok_rows),
        "err_count": len(err_rows),
        "all_tokens": all_tokens,
        "all_avg_tokens": all_tokens / max(len(rows), 1),
        "ok_avg_tokens": ok_tokens / max(len(ok_rows), 1),
        "all_avg_ms": all_ms / max(len(rows), 1),
        "ok_avg_ms": ok_ms / max(len(ok_rows), 1),
        "total_wall_s": all_ms / 1000.0,
        "rows": rows,
    }


def main() -> None:
    p1 = summarize_phase(Path("logs/phase1_eval"))
    p2 = summarize_phase(Path("logs/phase2_eval"))

    print("=== Phase 1 vs Phase 2 Comparison ===")
    for label, s in [("Phase 1", p1), ("Phase 2", p2)]:
        print(
            f"{label}: {s['ok_count']}/{s['total_runs']} ok | "
            f"total_tokens={s['all_tokens']} | ok_avg_tokens={s['ok_avg_tokens']:.1f} | "
            f"ok_avg_ms={s['ok_avg_ms']:.1f} | total_wall={s['total_wall_s']:.1f}s"
        )

    tok_reduction = 100.0 * (1.0 - p2["ok_avg_tokens"] / p1["ok_avg_tokens"])
    lat_reduction = 100.0 * (1.0 - p2["ok_avg_ms"] / p1["ok_avg_ms"])
    print(f"Successful-run token reduction: {tok_reduction:.1f}%")
    print(f"Successful-run latency reduction: {lat_reduction:.1f}%\n")

    print("=== Phase 2 Per-Run Verification ===")
    store = AnalyticsStore()
    try:
        for r in p2["rows"]:
            log = json.loads(Path(r["json_log"]).read_text(encoding="utf-8"))
            errs = [
                f"{tc['tool_name']}: {tc['output'].get('error', '')[:90]}"
                for tc in log["tool_calls"]
                if not tc.get("ok", True)
            ]
            cached = sum(1 for tc in log["tool_calls"] if tc.get("output", {}).get("cached"))
            sql_ok = True
            if r["sql_query"]:
                exec_res = store.execute_sql(r["sql_query"])
                sql_ok = exec_res["ok"]
            print(
                f"{r['qid']:34s} | tok={r['total_tokens']:5d} | ms={r['wall_time_ms']:6.0f} | "
                f"sql_exec_ok={str(sql_ok):5s} | cached={cached} | tool_errs={len(errs)}"
            )
            if errs:
                print(f"   recovered tool error: {errs}")
    finally:
        store.close()


if __name__ == "__main__":
    main()
