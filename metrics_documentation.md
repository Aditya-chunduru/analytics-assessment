# Metrics Documentation

Defines the core retail KPIs built on `clean_sales` inside `retail_analytics.duckdb` using the views in `metrics_definitions.sql`.

## 1. Monthly Revenue

- **Business definition:** Total sales revenue generated per calendar month from valid, non-cancelled transactions (`quantity * unit_price`), alongside monthly order volume, units sold, and monthly average order value. Cancelled invoices (`Invoice` starting with `C`) and non-positive quantities or prices are separated into `cancellations` rather than netted inside `clean_sales` so gross sales trends stay clear while cancellation volume remains auditable.

- **SQL logic and calculation method:** Implemented in `kpi_monthly_revenue` via `DATE_TRUNC('month', invoice_timestamp)`, `SUM(line_total)`, `COUNT(DISTINCT invoice_no)`, `SUM(quantity)`, and `SUM(line_total) / NULLIF(COUNT(DISTINCT invoice_no), 0)` grouped by month.
- **Refresh frequency / latency requirements:** Batch refresh on each `pipeline.py` run (scheduled or on-demand); sub-second execution in DuckDB over `511,565` clean rows.
- **Known limitations or caveats:** Includes orders where `customer_id IS NULL` so storewide revenue is not undercounted, and does not automatically subtract `cancellations` rows from monthly totals.



## 2. Customer Retention Rate

- **Business definition:** Percentage of active customers (`customer_id IS NOT NULL`) in a given calendar month who place at least one valid order in the immediately following calendar month (`active_month + INTERVAL '1 month'`).

- **SQL logic and calculation method:** Implemented in `kpi_customer_retention` using a `monthly_customers` CTE (`SELECT DISTINCT customer_id, DATE_TRUNC('month', invoice_timestamp)` for non-null `customer_id`), self-joining each month's customers to the next calendar month in `retention_pairs`, and computing `ROUND(100.0 * retained_next_month_customers / NULLIF(active_customers, 0), 2)`.
- **Refresh frequency / latency requirements:** Batch refresh per pipeline or reporting cycle; partial current months will show incomplete next-month follow-through until that month closes.
- **Known limitations or caveats:** Excludes transactions missing `Customer ID` (`107,927` raw rows), and consecutive-month matching treats skipped months as non-retained for that transition even if a customer returns later.



## 3. Average Order Value (AOV)

- **Business definition:** Average revenue per distinct order (`invoice_no`), reported overall in `kpi_overview` (`avg_order_value`) and by month in `kpi_monthly_revenue` (`monthly_aov`), alongside known-customer revenue and orders (`customer_id IS NOT NULL`).
- **SQL logic and calculation method:** Calculated as `SUM(line_total) / NULLIF(COUNT(DISTINCT invoice_no), 0)` across `clean_sales` in `kpi_overview` (`$491.90` across `20,951` orders and `$10,305,892.02` total revenue) and per month in `kpi_monthly_revenue`.
- **Refresh frequency / latency requirements:** Batch refresh on every `pipeline.py` run; instant in-memory/local DuckDB aggregation.
- **Known limitations or caveats:** Sensitive to large multi-line or bulk wholesale orders, and includes valid orders without a `Customer ID` in `total_revenue` and `total_orders` (contrasted with `known_customer_revenue` and `known_customer_orders`).




## 4. Observed Customer Revenue (CLV Proxy)

- **Business definition:** Cumulative revenue observed per unique `customer_id` within the dataset window (`observed_customer_revenue`), paired with order count, total units, and first/last order timestamps as an empirical lifetime-value proxy.
- **SQL logic and calculation method:** Implemented in `kpi_customer_clv` by filtering `WHERE customer_id IS NOT NULL`, grouping by `customer_id`, and aggregating `COUNT(DISTINCT invoice_no)`, `SUM(quantity)`, `SUM(line_total)`, `MIN(invoice_timestamp)`, and `MAX(invoice_timestamp)` ordered by `observed_customer_revenue DESC`.
- **Refresh frequency / latency requirements:** Batch refresh per `pipeline.py` run.
- **Known limitations or caveats:** Bounded by the dataset's observed date range (no pre-window history or future churn/discounting) and excludes guest/unattributed rows where `customer_id IS NULL`.




## 5. Top Products by Revenue

- **Business definition:** Products (`stock_code`) ranked highest by total revenue (`product_revenue`), with units sold and distinct order count (`kpi_top_products`), complemented by country-level revenue in `kpi_top_countries`.
- **SQL logic and calculation method:** Implemented in `kpi_top_products` by grouping `clean_sales` by `stock_code`, taking `MAX(description)`, summing `line_total` and `quantity`, counting `DISTINCT invoice_no`, ordering by `product_revenue DESC`, and applying `LIMIT 20` (filterable or sliceable to top 10 in downstream reporting).
- **Refresh frequency / latency requirements:** Batch refresh per `pipeline.py` run.
- **Known limitations or caveats:** `MAX(description)` selects one description string per `stock_code` if text varies across records, and `kpi_top_products` caps output at `20` rows rather than all stock codes.