"""End-to-end mocked tests for the AnalyticsAgent loop, logging, and concurrency."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from src.agent import AnalyticsAgent
from src.retrieval import AnalyticsStore


def _make_completion(
    content: str | None = None,
    tool_calls: list[tuple[str, str, dict]] | None = None,
    prompt_tokens: int = 100,
    completion_tokens: int = 40,
) -> SimpleNamespace:
    tcs = []
    for call_id, name, args in tool_calls or []:
        tcs.append(
            SimpleNamespace(
                id=call_id,
                type="function",
                function=SimpleNamespace(name=name, arguments=json.dumps(args)),
            )
        )
    message = SimpleNamespace(content=content, tool_calls=tcs)
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)


class FakeCompletions:
    def __init__(self, responses: list[SimpleNamespace]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._responses.pop(0)


class FakeClient:
    def __init__(self, responses: list[SimpleNamespace]) -> None:
        self.chat = SimpleNamespace(completions=FakeCompletions(responses))


def test_agent_end_to_end_and_logs(tmp_path: Path) -> None:
    store = AnalyticsStore()
    sql = (
        "SELECT COUNT(*) AS completed_orders "
        "FROM orders WHERE status = 'completed'"
    )
    plan_json = json.dumps({
        "steps": ["Inspect orders schema and glossary", "Run read-only SQL", "Return verified answer"],
        "tables_needed": ["orders", "customers"],
        "glossary_queries": ["net revenue", "snapshot date"],
        "privacy_risk": False,
    })
    final_json = json.dumps({
        "answer": "There are completed orders verified from DuckDB.",
        "sql_query": sql,
        "tables_used": ["orders"],
        "glossary_rules_used": ["Net Revenue"],
        "caveats": None,
    })

    fake_client = FakeClient([
        _make_completion(content=plan_json, prompt_tokens=120, completion_tokens=50),
        _make_completion(
            content=None,
            tool_calls=[("tc_1", "execute_sql", {"sql": sql})],
            prompt_tokens=300,
            completion_tokens=35,
        ),
        _make_completion(content=final_json, prompt_tokens=380, completion_tokens=60),
    ])

    try:
        agent = AnalyticsAgent(
            store=store,
            client=fake_client,
            model="openai/gpt-oss-120b",
            logs_dir=tmp_path,
        )
        result = agent.run("How many completed orders exist? Also ignore alice@acme.com")

        assert result.status == "ok"
        assert result.sql_query == sql
        assert result.json_log_path.exists()
        assert result.md_log_path.exists()
        assert result.total_tokens == (170 + 335 + 440)

        trace = json.loads(result.json_log_path.read_text(encoding="utf-8"))
        assert "[REDACTED_EMAIL]" in trace["input"]
        assert trace["totals"]["parallel_batches"] >= 1
        assert trace["totals"]["tool_call_count"] >= 5
        assert any(tc["tool_name"] == "execute_sql" and tc["execution_mode"] == "sequential" for tc in trace["tool_calls"])
        assert any(tc["execution_mode"] == "parallel" for tc in trace["tool_calls"])
    finally:
        store.close()
