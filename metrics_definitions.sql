CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id            BIGSERIAL PRIMARY KEY,
    commit_sha        TEXT        NOT NULL,
    environment       TEXT        NOT NULL DEFAULT 'ubuntu-server-lts',
    trigger_source    TEXT        NOT NULL DEFAULT 'local', -- 'ci-deploy', 'manual', 'scheduled'
    status            TEXT        NOT NULL CHECK (status IN ('running', 'success', 'failed', 'rolled_back')),
    rollback_status   TEXT        NOT NULL DEFAULT 'none' CHECK (rollback_status IN ('none', 'triggered', 'succeeded', 'failed')),
    started_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at       TIMESTAMPTZ,
    duration_ms       INTEGER     CHECK (duration_ms IS NULL OR duration_ms >= 0),
    rows_ingested     INTEGER     CHECK (rows_ingested IS NULL OR rows_ingested >= 0),
    rows_clean        INTEGER     CHECK (rows_clean IS NULL OR rows_clean >= 0),
    rows_quarantined  INTEGER     CHECK (rows_quarantined IS NULL OR rows_quarantined >= 0), -- C% + invalid/non-positive
    error_message     TEXT
);

CREATE INDEX IF NOT EXISTS idx_pipeline_runs_started_at
    ON pipeline_runs (started_at DESC);






CREATE OR REPLACE VIEW kpi_overview AS
SELECT
    SUM(line_total) AS total_revenue,
    COUNT(DISTINCT invoice_no) AS total_orders,
    SUM(quantity) AS total_units_sold,
    ROUND(SUM(line_total) / NULLIF(COUNT(DISTINCT invoice_no), 0), 2) AS avg_order_value,
    SUM(CASE WHEN customer_id IS NOT NULL THEN line_total ELSE 0 END) AS known_customer_revenue,
    COUNT(DISTINCT CASE WHEN customer_id IS NOT NULL THEN invoice_no END) AS known_customer_orders,
    COUNT(DISTINCT customer_id) AS unique_customers
FROM clean_sales;

CREATE OR REPLACE VIEW kpi_monthly_revenue AS
SELECT
    DATE_TRUNC('month', invoice_timestamp) AS month_start,
    SUM(line_total) AS monthly_revenue,
    COUNT(DISTINCT invoice_no) AS monthly_orders,
    SUM(quantity) AS monthly_units_sold,
    ROUND(SUM(line_total) / NULLIF(COUNT(DISTINCT invoice_no), 0), 2) AS monthly_aov
FROM clean_sales
GROUP BY 1
ORDER BY 1;

CREATE OR REPLACE VIEW kpi_top_products AS
SELECT
    stock_code,
    MAX(description) AS description,
    SUM(line_total) AS product_revenue,
    SUM(quantity) AS units_sold,
    COUNT(DISTINCT invoice_no) AS order_count
FROM clean_sales
GROUP BY stock_code
ORDER BY product_revenue DESC
LIMIT 20;

CREATE OR REPLACE VIEW kpi_top_countries AS
SELECT
    COALESCE(country, 'Unknown') AS country,
    SUM(line_total) AS country_revenue,
    COUNT(DISTINCT invoice_no) AS order_count,
    SUM(quantity) AS units_sold,
    COUNT(DISTINCT customer_id) AS unique_customers
FROM clean_sales
GROUP BY 1
ORDER BY country_revenue DESC;




CREATE OR REPLACE VIEW kpi_customer_retention AS
WITH monthly_customers AS (
    SELECT DISTINCT
        customer_id,
        DATE_TRUNC('month', invoice_timestamp) AS active_month
    FROM clean_sales
    WHERE customer_id IS NOT NULL
),

retention_pairs AS (
    SELECT
        curr.active_month AS cohort_month,
        COUNT(DISTINCT curr.customer_id) AS active_customers,
        COUNT(DISTINCT next_m.customer_id) AS retained_next_month_customers
    FROM monthly_customers curr
    LEFT JOIN monthly_customers next_m
        ON curr.customer_id = next_m.customer_id
       AND next_m.active_month = curr.active_month + INTERVAL '1 month'
    GROUP BY 1
)
SELECT
    cohort_month,
    active_customers,
    retained_next_month_customers,
    ROUND(
        100.0 * retained_next_month_customers / NULLIF(active_customers, 0),
        2
    ) AS retention_rate_pct
FROM retention_pairs
ORDER BY 1;

CREATE OR REPLACE VIEW kpi_customer_clv AS
SELECT
    customer_id,
    COUNT(DISTINCT invoice_no) AS order_count,
    SUM(quantity) AS total_units,
    SUM(line_total) AS observed_customer_revenue,
    MIN(invoice_timestamp) AS first_order_at,
    MAX(invoice_timestamp) AS last_order_at
FROM clean_sales
WHERE customer_id IS NOT NULL
GROUP BY customer_id
ORDER BY observed_customer_revenue DESC;
