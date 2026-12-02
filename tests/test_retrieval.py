"""Unit tests for DuckDB retrieval, SQL safety validation, and glossary search."""

from concurrent.futures import ThreadPoolExecutor

from src.retrieval import AnalyticsStore, format_schema_compact


def test_list_tables_and_schema_redacts_pii() -> None:
    store = AnalyticsStore()
    try:
        tables = store.list_tables()
        assert tables["ok"] is True
        names = {t["table_name"] for t in tables["tables"]}
        assert names == {"customers", "products", "orders", "support_tickets"}

        schema = store.get_table_schema("customers")
        assert schema["ok"] is True
        col_map = {c["name"]: c for c in schema["columns"]}
        assert col_map["email"]["pii_restricted"] is True
        assert col_map["email"]["sample_values"] == ["[REDACTED_PII_COLUMN]"]
        assert col_map["segment"]["pii_restricted"] is False
    finally:
        store.close()


def test_validate_sql_blocks_mutations_and_pii() -> None:
    store = AnalyticsStore()
    try:
        assert store.validate_sql("DROP TABLE orders")["ok"] is False
        assert store.validate_sql("SELECT 1; SELECT 2")["ok"] is False
        assert store.validate_sql("SELECT * FROM read_csv_auto('data/orders.csv')")["ok"] is False
        assert store.validate_sql("SELECT email FROM customers")["ok"] is False
        assert store.validate_sql("SELECT COUNT(*) AS cnt FROM orders")["ok"] is True
    finally:
        store.close()


def test_execute_sql_masks_select_star_pii_and_inline_ticket_pii() -> None:
    store = AnalyticsStore()
    try:
        cust_res = store.execute_sql("SELECT * FROM customers LIMIT 3")
        assert cust_res["ok"] is True
        assert "privacy_notice" in cust_res
        email_idx = cust_res["columns"].index("email")
        assert all(row[email_idx] == "[REDACTED_PII_COLUMN]" for row in cust_res["rows"])

        tkt_res = store.execute_sql(
            "SELECT ticket_id, notes FROM support_tickets WHERE ticket_id = 'TKT-5017'"
        )
        assert tkt_res["ok"] is True
        note_text = tkt_res["rows"][0][1]
        assert "@" not in note_text
        assert "[REDACTED_EMAIL]" in note_text
    finally:
        store.close()


def test_concurrent_read_only_retrieval_thread_safety() -> None:
    store = AnalyticsStore()
    try:
        tasks = [
            ("schema", "customers"),
            ("schema", "orders"),
            ("schema", "products"),
            ("glossary", "net revenue"),
            ("glossary", "churn risk"),
        ]

        def run_task(item: tuple[str, str]) -> dict:
            kind, arg = item
            if kind == "schema":
                return store.get_table_schema(arg)
            return store.search_glossary(arg)

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(run_task, tasks))

        assert all(r["ok"] is True for r in results)
    finally:
        store.close()


def test_glossary_stopword_filtering_and_compact_schema() -> None:
    store = AnalyticsStore()
    try:
        noise = store.search_glossary("Zero-Copy Governance Pack")
        assert noise["matches"] == []

        synonym = store.search_glossary("profitability margin")
        assert synonym["matches"][0]["title"] == "Gross Margin, COGS, and Effective Margin"

        compact = format_schema_compact(store.get_table_schema("customers"))
        assert "email VARCHAR [PII_RESTRICTED]" in compact
        assert "vals=" in compact
        assert "alice" not in compact.lower()
    finally:
        store.close()
