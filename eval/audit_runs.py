"""Audit Phase 1 / Phase 2 eval runs for accuracy, repeated calls, and failure modes."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.retrieval import AnalyticsStore


def main() -> None:
    summary_path = Path("logs/phase1_eval/eval_summary.jsonl")
    store = AnalyticsStore()
    try:
        print("=== Ground Truth Checks ===")
        print("Q05 (LEFT JOIN products):", store.execute_sql("""
            SELECT p.category,
                   ROUND(COALESCE(SUM(o.gross_amount - o.discount_amount - o.refunded_amount), 0), 2) AS net_revenue,
                   ROUND(COALESCE(SUM(o.quantity * p.unit_cogs), 0), 2) AS total_cogs,
                   ROUND(100.0 * (COALESCE(SUM(o.gross_amount - o.discount_amount - o.refunded_amount), 0)
                                  - COALESCE(SUM(o.quantity * p.unit_cogs), 0))
                         / NULLIF(COALESCE(SUM(o.gross_amount - o.discount_amount - o.refunded_amount), 0), 0), 2) AS margin_pct
            FROM products p
            LEFT JOIN orders o
              ON o.product_id = p.product_id
             AND o.status IN ('completed', 'partially_refunded')
            GROUP BY p.category
            ORDER BY p.category
        """))

        print("\nQ14 (Ground truth COALESCE in ORDER BY):", store.execute_sql("""
            WITH tc AS (
                SELECT customer_id, COUNT(*) AS cnt
                FROM support_tickets
                WHERE severity IN ('high', 'critical')
                GROUP BY customer_id
            ),
            rev AS (
                SELECT customer_id, SUM(gross_amount - discount_amount - refunded_amount) AS net_rev
                FROM orders
                WHERE status IN ('completed', 'partially_refunded')
                GROUP BY customer_id
            )
            SELECT c.customer_id, c.company_name,
                   COALESCE(tc.cnt, 0) AS hc_cnt,
                   ROUND(COALESCE(rev.net_rev, 0), 2) AS net_rev
            FROM customers c
            LEFT JOIN tc ON c.customer_id = tc.customer_id
            LEFT JOIN rev ON c.customer_id = rev.customer_id
            WHERE c.segment = 'enterprise'
            ORDER BY hc_cnt DESC, net_rev DESC
            LIMIT 5
        """))

        print("\n=== Eval Run Breakdown ===")
        for line in summary_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            log_data = json.loads(Path(rec["json_log"]).read_text(encoding="utf-8"))
            tools = [f"{t['tool_name']}({t['execution_mode'][0]})" for t in log_data.get("tool_calls", [])]
            print(
                f"{rec['qid']:34s} | {rec['status']:5s} | tok={rec['total_tokens']:5d} | "
                f"ms={rec['wall_time_ms']:8.0f} | tools={tools}"
            )
            if rec["status"] != "ok":
                print(f"   ERR: {log_data['final_output']['answer'][:180]}")
    finally:
        store.close()


if __name__ == "__main__":
    main()
