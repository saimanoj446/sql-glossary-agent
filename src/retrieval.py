"""Read-only DuckDB + Business Glossary retrieval layer."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from src.privacy import (
    ALL_PII_COLUMN_NAMES,
    find_restricted_pii_columns,
    mask_pii_result_columns,
    redact_pii,
)

TABLE_DESCRIPTIONS: dict[str, str] = {
    "customers": "B2B customer accounts with segment, region, signup date, account status, and restricted PII fields.",
    "products": "Product catalog with SKU, product name, category, unit price, unit COGS, and active flag.",
    "orders": "2025 order transactions with gross amount, discount, refunded amount, status, and sales channel.",
    "support_tickets": "2025 customer support tickets with severity, category, resolution timestamps, CSAT score, and notes.",
}

_FORBIDDEN_SQL_KEYWORDS = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|MERGE|"
    r"ATTACH|DETACH|COPY|EXPORT|IMPORT|PRAGMA|CALL|LOAD|INSTALL|"
    r"VACUUM|GRANT|REVOKE|SET|USE|read_csv|read_csv_auto|read_parquet|"
    r"read_json|read_text|glob"
    r")\b",
    re.IGNORECASE,
)

_SQL_LINE_COMMENT = re.compile(r"--[^\n]*")
_SQL_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_SINGLE_QUOTED = re.compile(r"'(?:''|[^'])*'")


def _strip_comments_and_literals(sql: str) -> str:
    no_block = _SQL_BLOCK_COMMENT.sub(" ", sql)
    no_line = _SQL_LINE_COMMENT.sub(" ", no_block)
    return _SINGLE_QUOTED.sub("''", no_line)


def _json_safe(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


@dataclass
class GlossarySection:
    title: str
    content: str


_GLOSSARY_STOPWORDS: set[str] = {
    "the", "and", "for", "with", "from", "into", "that", "this", "what",
    "which", "how", "many", "all", "per", "each", "by", "of", "in", "on",
    "to", "is", "are", "sql", "query", "table", "data", "issue", "notes",
    "zero", "pack", "2025", "order", "orders", "customer", "customers",
    "product", "products", "ticket", "tickets", "amount", "copy",
}

_GLOSSARY_SYNONYMS: dict[str, list[str]] = {
    "profitability": ["margin", "cogs"],
    "profit": ["margin", "gross"],
    "backlog": ["open", "resolution"],
    "quarter": ["fiscal", "q1", "q2", "q3", "q4"],
    "quarterly": ["fiscal", "q1", "q2", "q3", "q4"],
    "today": ["snapshot", "2025-12-31"],
    "current": ["snapshot", "2025-12-31"],
    "pii": ["privacy", "restricted"],
    "email": ["privacy", "pii"],
    "phone": ["privacy", "pii"],
}


def format_schema_compact(schema: dict[str, Any]) -> str:
    """Format a get_table_schema payload as a token-efficient single-line summary."""
    if not schema.get("ok"):
        return f"ERROR: {schema.get('error', 'unknown schema error')}"
    cols_fmt: list[str] = []
    for col in schema.get("columns", []):
        name = col["name"]
        ctype = col["type"]
        if col.get("pii_restricted"):
            cols_fmt.append(f"{name} {ctype} [PII_RESTRICTED]")
            continue
        notes: list[str] = []
        if col.get("null_count", 0) > 0:
            notes.append(f"nulls={col['null_count']}")
        distinct = col.get("distinct_count", 0)
        samples = col.get("sample_values") or []
        if 0 < distinct <= 6 and samples:
            notes.append("vals=" + "|".join(samples))
        suffix = f" ({', '.join(notes)})" if notes else ""
        cols_fmt.append(f"{name} {ctype}{suffix}")
    return f"{schema['table_name']} ({schema['row_count']} rows): " + ", ".join(cols_fmt)


class AnalyticsStore:
    """Thread-safe read-only analytical store over local CSVs and glossary.md."""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        base = Path(data_dir) if data_dir else Path(__file__).resolve().parent.parent / "data"
        self.data_dir = base
        self.glossary_path = self.data_dir / "glossary.md"
        self._conn = duckdb.connect(":memory:")
        self._load_tables()
        self._conn.execute("SET enable_external_access = false;")
        self._glossary_sections = self._parse_glossary()

    def _load_tables(self) -> None:
        for table in TABLE_DESCRIPTIONS:
            csv_path = (self.data_dir / f"{table}.csv").resolve()
            if not csv_path.exists():
                raise FileNotFoundError(f"Expected dataset file missing: {csv_path}")
            escaped = str(csv_path).replace("'", "''")
            self._conn.execute(
                f"CREATE TABLE {table} AS SELECT * FROM read_csv_auto('{escaped}', header=true);"
            )

    def _parse_glossary(self) -> list[GlossarySection]:
        if not self.glossary_path.exists():
            return []
        text = self.glossary_path.read_text(encoding="utf-8")
        sections: list[GlossarySection] = []
        current_title = "Overview"
        current_lines: list[str] = []
        for line in text.splitlines():
            if line.startswith("## "):
                if current_lines:
                    sections.append(GlossarySection(current_title, "\n".join(current_lines).strip()))
                current_title = line[3:].strip()
                current_lines = []
            elif line.startswith("# "):
                continue
            else:
                current_lines.append(line)
        if current_lines:
            sections.append(GlossarySection(current_title, "\n".join(current_lines).strip()))
        return [s for s in sections if s.content]

    def close(self) -> None:
        self._conn.close()

    def list_tables(self) -> dict[str, Any]:
        cursor = self._conn.cursor()
        try:
            tables = []
            for table, desc in TABLE_DESCRIPTIONS.items():
                count = cursor.execute(f"SELECT COUNT(*) FROM {table};").fetchone()[0]
                tables.append({
                    "table_name": table,
                    "row_count": int(count),
                    "description": desc,
                })
            return {"ok": True, "tables": tables}
        finally:
            cursor.close()

    def get_table_schema(self, table_name: str) -> dict[str, Any]:
        normalized = table_name.strip().lower()
        if normalized not in TABLE_DESCRIPTIONS:
            return {
                "ok": False,
                "error": f"Unknown table '{table_name}'. Available tables: {list(TABLE_DESCRIPTIONS.keys())}",
            }

        cursor = self._conn.cursor()
        try:
            row_count = int(cursor.execute(f"SELECT COUNT(*) FROM {normalized};").fetchone()[0])
            col_rows = cursor.execute(f"DESCRIBE {normalized};").fetchall()
            columns = []
            for col_name, col_type, *_ in col_rows:
                is_pii = col_name.lower() in ALL_PII_COLUMN_NAMES
                null_cnt, distinct_cnt = cursor.execute(
                    f'SELECT COUNT(*) - COUNT("{col_name}"), COUNT(DISTINCT "{col_name}") FROM {normalized};'
                ).fetchone()
                if is_pii:
                    samples = ["[REDACTED_PII_COLUMN]"]
                else:
                    raw_samples = cursor.execute(
                        f'SELECT DISTINCT "{col_name}" FROM {normalized} '
                        f'WHERE "{col_name}" IS NOT NULL LIMIT 5;'
                    ).fetchall()
                    samples = [redact_pii(str(_json_safe(r[0]))) for r in raw_samples]
                columns.append({
                    "name": col_name,
                    "type": col_type,
                    "null_count": int(null_cnt),
                    "distinct_count": int(distinct_cnt),
                    "pii_restricted": is_pii,
                    "sample_values": samples,
                })
            return {
                "ok": True,
                "table_name": normalized,
                "description": TABLE_DESCRIPTIONS[normalized],
                "row_count": row_count,
                "columns": columns,
            }
        finally:
            cursor.close()

    def search_glossary(self, query: str, top_k: int = 2) -> dict[str, Any]:
        raw_tokens = [t for t in re.findall(r"[a-z0-9_]+", query.lower()) if len(t) >= 2]
        tokens: list[str] = []
        for tok in raw_tokens:
            if tok not in _GLOSSARY_STOPWORDS:
                tokens.append(tok)
                tokens.extend(_GLOSSARY_SYNONYMS.get(tok, []))

        if not tokens:
            return {
                "ok": True,
                "query": query,
                "matches": [],
                "note": "No specific glossary term matched. Available sections: "
                + ", ".join(s.title for s in self._glossary_sections),
            }

        scored: list[tuple[int, GlossarySection]] = []
        for sec in self._glossary_sections:
            title_lower = sec.title.lower()
            body_lower = sec.content.lower()
            score = 0
            title_hits = 0
            for tok in set(tokens):
                if tok in title_lower:
                    score += 5
                    title_hits += 1
                if tok in body_lower:
                    score += min(body_lower.count(tok), 3)
            if title_hits > 0 or score >= 3:
                scored.append((score, sec))

        scored.sort(key=lambda item: item[0], reverse=True)
        matches = [
            {"title": sec.title, "content": sec.content, "score": score}
            for score, sec in scored[:top_k]
        ]
        if not matches:
            return {
                "ok": True,
                "query": query,
                "matches": [],
                "note": "No direct glossary keyword match. Available sections: "
                + ", ".join(s.title for s in self._glossary_sections),
            }
        return {"ok": True, "query": query, "matches": matches}

    def validate_sql(self, sql: str) -> dict[str, Any]:
        if not sql or not sql.strip():
            return {"ok": False, "error": "SQL query is empty."}

        cleaned = sql.strip().rstrip(";").strip()
        stripped = _strip_comments_and_literals(cleaned)

        if ";" in stripped:
            return {"ok": False, "error": "Multiple SQL statements are not allowed."}

        upper_start = stripped.lstrip().upper()
        if not (upper_start.startswith("SELECT") or upper_start.startswith("WITH")):
            return {
                "ok": False,
                "error": "Only read-only SELECT or WITH queries are permitted.",
            }

        forbidden = _FORBIDDEN_SQL_KEYWORDS.search(stripped)
        if forbidden:
            return {
                "ok": False,
                "error": f"Forbidden keyword or function '{forbidden.group(1)}' in read-only SQL mode.",
            }

        pii_cols = find_restricted_pii_columns(cleaned)
        if pii_cols:
            return {
                "ok": False,
                "error": (
                    f"Query references Restricted PII column(s) {pii_cols}. "
                    "Use customer_id and company_name instead."
                ),
            }

        cursor = self._conn.cursor()
        try:
            cursor.execute(f"EXPLAIN {cleaned};")
            return {"ok": True, "normalized_sql": cleaned}
        except duckdb.Error as exc:
            return {"ok": False, "error": f"SQL syntax/binding error: {exc}"}
        finally:
            cursor.close()

    def execute_sql(self, sql: str, max_rows: int = 50) -> dict[str, Any]:
        validation = self.validate_sql(sql)
        if not validation["ok"]:
            return validation

        normalized_sql = validation["normalized_sql"]
        cursor = self._conn.cursor()
        try:
            rel = cursor.execute(normalized_sql)
            columns = [desc[0] for desc in (rel.description or [])]
            fetched = rel.fetchmany(max_rows + 1)
            truncated = len(fetched) > max_rows
            raw_rows = [
                [_json_safe(cell) for cell in row]
                for row in fetched[:max_rows]
            ]
            safe_rows, masked_cols = mask_pii_result_columns(columns, raw_rows)
            result: dict[str, Any] = {
                "ok": True,
                "columns": columns,
                "rows": safe_rows,
                "row_count": len(safe_rows),
                "truncated": truncated,
            }
            if masked_cols:
                result["privacy_notice"] = (
                    f"Restricted PII column(s) {masked_cols} were masked locally."
                )
            return result
        except duckdb.Error as exc:
            return {"ok": False, "error": f"SQL execution error: {exc}"}
        finally:
            cursor.close()
