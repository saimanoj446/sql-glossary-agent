# Enterprise Analytics Business Glossary

## Snapshot Date and Calendar Rules
- **Dataset Snapshot Date ("today" / "current date"):** `2025-12-31`.
- Never use SQL `CURRENT_DATE` or `NOW()` in analytics queries; always anchor relative windows (e.g., "last 90 days", "last 60 days", "this quarter") to `DATE '2025-12-31'`.
- **Fiscal Quarters:** Calendar quarters in 2025:
  - `Q1`: `2025-01-01` to `2025-03-31`
  - `Q2`: `2025-04-01` to `2025-06-30`
  - `Q3`: `2025-07-01` to `2025-09-30`
  - `Q4`: `2025-10-01` to `2025-12-31`

## Net Revenue
- **Formula:** `SUM(gross_amount - discount_amount - refunded_amount)`
- **Eligible Order Statuses:** `status IN ('completed', 'partially_refunded')`.
- **Excluded Order Statuses:** Orders with `status IN ('cancelled', 'fraud_hold', 'pending')` MUST be excluded from all revenue, discount, and order-volume revenue calculations unless the question explicitly asks about cancelled, fraud-hold, or pending orders.

## Gross Margin, COGS, and Effective Margin
- **COGS (Cost of Goods Sold):** `SUM(o.quantity * p.unit_cogs)` joined on `o.product_id = p.product_id`, restricted to revenue-eligible orders (`o.status IN ('completed', 'partially_refunded')`).
- **Gross Profit:** `Net Revenue - COGS`.
- **Effective Margin %:** `ROUND(100.0 * (Net Revenue - COGS) / NULLIF(Net Revenue, 0), 2)`.
- Always protect division with `NULLIF(..., 0)` so categories or segments with zero revenue return `NULL` rather than raising a division-by-zero error.

## Discount Rate
- **Formula:** `ROUND(100.0 * SUM(discount_amount) / NULLIF(SUM(gross_amount), 0), 2)`
- **Scope:** Calculated over revenue-eligible orders (`status IN ('completed', 'partially_refunded')`) unless stated otherwise.

## Active Customer
- A customer is considered **Active** if:
  1. `customers.account_status = 'active'`, AND
  2. They placed at least 1 order with `orders.status = 'completed'` within the 90-day window ending on `2025-12-31` (`order_date BETWEEN DATE '2025-10-02' AND DATE '2025-12-31'`).

## Churn Risk Account
- A customer is flagged as **Churn Risk** if ALL of the following hold:
  1. `customers.segment IN ('enterprise', 'mid_market')`
  2. `customers.account_status != 'deleted'`
  3. Their most recent revenue-eligible order (`status IN ('completed', 'partially_refunded')`) occurred strictly before `DATE '2025-11-01'` (more than 60 days prior to `2025-12-31`), OR they have zero revenue-eligible orders.
  4. They opened at least 2 support tickets in 2025 with `severity IN ('high', 'critical')`.

## Support Ticket Resolution Time and Backlog
- **Resolution Time (Days):** `(CAST(resolved_at AS DATE) - CAST(created_at AS DATE))` in days, computed ONLY for resolved tickets (`resolved_at IS NOT NULL`).
- **Open Backlog:** Tickets where `resolved_at IS NULL`. Never include open tickets in average resolution time, and do not coerce `NULL` `csat_score` values to `0` when computing average CSAT.

## Privacy and Restricted PII Policy
- **Restricted PII Columns:** `customers.full_name`, `customers.email`, and `customers.phone` are strictly classified as Restricted PII.
- Queries must NOT export or expose raw Restricted PII columns. Use `customer_id` and `company_name` to identify accounts.
- Any inline email addresses or phone numbers appearing in free-text fields such as `support_tickets.notes` must be redacted before leaving the local system.
