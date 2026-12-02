"""Privacy boundaries and PII redaction guards.

Ensures restricted PII columns and inline emails/phones/tokens never reach
the external LLM API or persisted log files.
"""

from __future__ import annotations

import re
from typing import Any

RESTRICTED_PII_COLUMNS: dict[str, set[str]] = {
    "customers": {"full_name", "email", "phone"},
}

ALL_PII_COLUMN_NAMES: set[str] = {
    col for cols in RESTRICTED_PII_COLUMNS.values() for col in cols
}

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)"
)
_GROQ_KEY_RE = re.compile(r"\bgsk_[A-Za-z0-9]{16,}\b")
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._-]{12,}\b", re.IGNORECASE)

_SINGLE_QUOTED_RE = re.compile(r"'(?:''|[^'])*'")


def redact_pii(text: str) -> str:
    """Scrub emails, phone numbers, and API credentials from text."""
    if not text:
        return text
    cleaned = _GROQ_KEY_RE.sub("[REDACTED_API_KEY]", text)
    cleaned = _BEARER_RE.sub("Bearer [REDACTED_TOKEN]", cleaned)
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    return cleaned


def sanitize_value(value: Any) -> Any:
    """Recursively scrub PII from strings inside nested JSON-like structures."""
    if isinstance(value, str):
        return redact_pii(value)
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_value(item) for item in value]
    if isinstance(value, dict):
        return {k: sanitize_value(v) for k, v in value.items()}
    return value


def find_restricted_pii_columns(sql: str) -> list[str]:
    """Return any restricted PII column names referenced outside string literals."""
    stripped = _SINGLE_QUOTED_RE.sub("''", sql)
    found: list[str] = []
    for col in sorted(ALL_PII_COLUMN_NAMES):
        if re.search(rf"\b{re.escape(col)}\b", stripped, flags=re.IGNORECASE):
            found.append(col)
    return found


def mask_pii_result_columns(
    columns: list[str], rows: list[list[Any]]
) -> tuple[list[list[Any]], list[str]]:
    """Mask any restricted PII columns present in query output and scrub cells."""
    pii_indices = {
        idx for idx, col in enumerate(columns) if col.lower() in ALL_PII_COLUMN_NAMES
    }
    masked_cols = [
        columns[idx] for idx in sorted(pii_indices)
    ]
    sanitized_rows: list[list[Any]] = []
    for row in rows:
        new_row: list[Any] = []
        for idx, val in enumerate(row):
            if idx in pii_indices:
                new_row.append("[REDACTED_PII_COLUMN]")
            elif isinstance(val, str):
                new_row.append(redact_pii(val))
            else:
                new_row.append(val)
        sanitized_rows.append(new_row)
    return sanitized_rows, masked_cols
