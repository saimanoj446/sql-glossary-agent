"""Unit tests for PII redaction and SQL privacy boundaries."""

from src.privacy import (
    find_restricted_pii_columns,
    mask_pii_result_columns,
    redact_pii,
    sanitize_value,
)


def test_redact_pii_scrubs_emails_phones_and_keys() -> None:
    text = (
        "Contact alice.patel@acme.example.com or +1-555-234-5678; "
        "key gsk_1234567890abcdef123456."
    )
    cleaned = redact_pii(text)
    assert "alice.patel@acme.example.com" not in cleaned
    assert "555-234-5678" not in cleaned
    assert "gsk_1234567890abcdef123456" not in cleaned
    assert "[REDACTED_EMAIL]" in cleaned
    assert "[REDACTED_PHONE]" in cleaned
    assert "[REDACTED_API_KEY]" in cleaned


def test_find_restricted_pii_columns_ignores_literals() -> None:
    safe_sql = "SELECT customer_id, company_name FROM customers WHERE segment = 'email'"
    assert find_restricted_pii_columns(safe_sql) == []

    unsafe_sql = "SELECT customer_id, email, phone FROM customers"
    assert find_restricted_pii_columns(unsafe_sql) == ["email", "phone"]


def test_mask_pii_result_columns_masks_and_scrubs() -> None:
    cols = ["customer_id", "email", "notes"]
    rows = [["CUST-0001", "a@b.com", "Call +1-555-123-4567"]]
    masked, flagged = mask_pii_result_columns(cols, rows)
    assert flagged == ["email"]
    assert masked == [["CUST-0001", "[REDACTED_PII_COLUMN]", "Call [REDACTED_PHONE]"]]


def test_sanitize_value_recursive() -> None:
    obj = {"nested": [{"msg": "mail bob@foo.org"}]}
    assert sanitize_value(obj) == {"nested": [{"msg": "mail [REDACTED_EMAIL]"}]}
