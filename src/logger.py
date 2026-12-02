"""Structured, stranger-readable per-run execution logger."""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.privacy import redact_pii, sanitize_value


class RunLogger:
    """Collects full execution trace for a single agent run and writes JSON + Markdown logs."""

    def __init__(
        self,
        question: str,
        model: str,
        outcome_statement: str,
        logs_dir: Path | str | None = None,
        version: str = "phase-1",
    ) -> None:
        self.logs_dir = Path(logs_dir) if logs_dir else Path(__file__).resolve().parent.parent / "logs"
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        now = datetime.now(timezone.utc)
        short_id = uuid.uuid4().hex[:6]
        self.run_id = f"{now.strftime('%Y%m%d_%H%M%S')}_{short_id}"
        self._start_perf = time.perf_counter()
        self._lock = threading.Lock()

        self.record: dict[str, Any] = {
            "run_id": self.run_id,
            "version": version,
            "model": model,
            "outcome_statement": outcome_statement,
            "started_at": now.isoformat(),
            "finished_at": None,
            "input": redact_pii(question),
            "plan": None,
            "llm_calls": [],
            "tool_calls": [],
            "final_output": None,
            "totals": {
                "wall_time_ms": 0.0,
                "llm_time_ms": 0.0,
                "tool_time_ms": 0.0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "llm_call_count": 0,
                "tool_call_count": 0,
                "parallel_batches": 0,
            },
        }

    def set_plan(self, plan: dict[str, Any]) -> None:
        with self._lock:
            self.record["plan"] = sanitize_value(plan)

    def log_llm_call(
        self,
        *,
        turn: int,
        stage: str,
        latency_ms: float,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        assistant_content: str | None,
        tool_calls_requested: list[dict[str, Any]] | None = None,
    ) -> None:
        with self._lock:
            entry = {
                "turn": turn,
                "stage": stage,
                "offset_ms": round((time.perf_counter() - self._start_perf) * 1000, 2),
                "latency_ms": round(latency_ms, 2),
                "prompt_tokens": int(prompt_tokens),
                "completion_tokens": int(completion_tokens),
                "total_tokens": int(total_tokens),
                "assistant_content": redact_pii(assistant_content or ""),
                "tool_calls_requested": sanitize_value(tool_calls_requested or []),
            }
            self.record["llm_calls"].append(entry)
            totals = self.record["totals"]
            totals["llm_time_ms"] = round(totals["llm_time_ms"] + latency_ms, 2)
            totals["prompt_tokens"] += int(prompt_tokens)
            totals["completion_tokens"] += int(completion_tokens)
            totals["total_tokens"] += int(total_tokens)
            totals["llm_call_count"] += 1

    def log_tool_call(
        self,
        *,
        batch_id: int,
        execution_mode: str,
        tool_name: str,
        arguments: dict[str, Any],
        output: Any,
        duration_ms: float,
        started_offset_ms: float,
    ) -> None:
        with self._lock:
            idx = len(self.record["tool_calls"]) + 1
            safe_out = sanitize_value(output)
            ok = safe_out.get("ok", True) if isinstance(safe_out, dict) else True
            entry = {
                "call_index": idx,
                "batch_id": batch_id,
                "execution_mode": execution_mode,
                "started_offset_ms": round(started_offset_ms, 2),
                "duration_ms": round(duration_ms, 2),
                "tool_name": tool_name,
                "arguments": sanitize_value(arguments),
                "ok": bool(ok),
                "output": safe_out,
            }
            self.record["tool_calls"].append(entry)
            totals = self.record["totals"]
            totals["tool_time_ms"] = round(totals["tool_time_ms"] + duration_ms, 2)
            totals["tool_call_count"] += 1

    def increment_parallel_batch(self) -> None:
        with self._lock:
            self.record["totals"]["parallel_batches"] += 1

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._start_perf) * 1000

    def finalize(self, final_output: dict[str, Any]) -> tuple[Path, Path]:
        with self._lock:
            self.record["finished_at"] = datetime.now(timezone.utc).isoformat()
            self.record["final_output"] = sanitize_value(final_output)
            self.record["totals"]["wall_time_ms"] = round(
                (time.perf_counter() - self._start_perf) * 1000, 2
            )

            json_path = self.logs_dir / f"{self.run_id}.json"
            md_path = self.logs_dir / f"{self.run_id}.md"

            json_path.write_text(
                json.dumps(self.record, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            md_path.write_text(self._render_markdown(), encoding="utf-8")
            return json_path, md_path

    def _render_markdown(self) -> str:
        r = self.record
        t = r["totals"]
        lines: list[str] = [
            f"# Run Log: `{r['run_id']}`",
            "",
            f"- **Version:** `{r['version']}`",
            f"- **Model:** `{r['model']}`",
            f"- **Started:** `{r['started_at']}`",
            f"- **Finished:** `{r['finished_at']}`",
            f"- **Target Outcome:** {r['outcome_statement']}",
            "",
            "## 1. Input",
            f"> {r['input']}",
            "",
            "## 2. Plan",
            "```json",
            json.dumps(r["plan"], indent=2, ensure_ascii=False),
            "```",
            "",
            "## 3. Tool Calls (Chronological)",
        ]

        if not r["tool_calls"]:
            lines.append("_No tool calls executed._")
        else:
            for tc in r["tool_calls"]:
                lines.extend([
                    f"### Tool #{tc['call_index']}: `{tc['tool_name']}` "
                    f"(batch `{tc['batch_id']}`, `{tc['execution_mode']}`, "
                    f"t+{tc['started_offset_ms']}ms, {tc['duration_ms']}ms, ok={tc['ok']})",
                    "**Input:**",
                    "```json",
                    json.dumps(tc["arguments"], indent=2, ensure_ascii=False),
                    "```",
                    "**Output:**",
                    "```json",
                    json.dumps(tc["output"], indent=2, ensure_ascii=False),
                    "```",
                    "",
                ])

        lines.extend([
            "## 4. Reasoning Turns (LLM Calls)",
        ])
        for lc in r["llm_calls"]:
            lines.extend([
                f"- **Turn {lc['turn']} (`{lc['stage']}`):** "
                f"{lc['latency_ms']} ms | tokens: in={lc['prompt_tokens']}, "
                f"out={lc['completion_tokens']}, total={lc['total_tokens']}",
            ])
            if lc["tool_calls_requested"]:
                names = [c.get("name") for c in lc["tool_calls_requested"]]
                lines.append(f"  - Requested tools: `{names}`")
            if lc["assistant_content"]:
                preview = lc["assistant_content"].replace("\n", " ")
                if len(preview) > 240:
                    preview = preview[:240] + "..."
                lines.append(f"  - Content: {preview}")

        lines.extend([
            "",
            "## 5. Final Output",
            "```json",
            json.dumps(r["final_output"], indent=2, ensure_ascii=False),
            "```",
            "",
            "## 6. Time & Token Cost Summary",
            f"- **Wall Time:** {t['wall_time_ms']} ms",
            f"- **LLM Time (sum):** {t['llm_time_ms']} ms across {t['llm_call_count']} call(s)",
            f"- **Tool Time (sum):** {t['tool_time_ms']} ms across {t['tool_call_count']} call(s) "
            f"({t['parallel_batches']} parallel batch(es))",
            f"- **Tokens:** prompt={t['prompt_tokens']}, completion={t['completion_tokens']}, "
            f"total={t['total_tokens']}",
            "",
        ])
        return "\n".join(lines)
