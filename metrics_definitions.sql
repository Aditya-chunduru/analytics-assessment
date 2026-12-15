CREATE OR REPLACE VIEW kpi_overview AS
SELECT
    SUM(line_total) AS total_revenue,
    COUNT(DISTINCT invoice_no) AS total_orders,
    SUM(quantity) AS total_units_sold,
    SUM(line_total) / NULLIF(COUNT(DISTINCT invoice_no), 0) AS avg_order_value,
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
    SUM(line_total) / NULLIF(COUNT(DISTINCT invoice_no), 0) AS monthly_aov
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
        (100.0 * retained_next_month_customers / NULLIF(active_customers, 0))::NUMERIC,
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
