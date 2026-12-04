# Retail Sales & Customer Retention Analytics Pipeline

An end-to-end retail data engineering and analytics pipeline built with **Python**, **DuckDB**, **SQL**, and **Power BI**. The project ingests raw online retail transaction records, separates cancellations and non-positive adjustments from valid sales for auditability, calculates core revenue and retention KPIs in DuckDB, and presents the results in a single-page Power BI report (`dashboard.pdf`).

---

## Repository Structure

```text
analytics-assessment/
├── README.md                 # Project overview, verified results, and setup instructions
├── pipeline.py               # Data ingestion, cleaning, and DuckDB table/CSV generation
├── metrics_definitions.sql   # SQL definitions for clean sales, cancellations, and KPIs
├── metrics_documentation.md  # Metric formulas, business rules, and analytical assumptions
├── requirements.txt          # Python package dependencies
├── dashboard.pdf             # Single-page exported Power BI dashboard
├── .env.example              # Environment configuration template
└── .gitignore                # Excludes local .env, DuckDB binary, and generated exports

```

## Architecture & Data Model

```text
[Raw Retail Data]
       │
       ▼
  pipeline.py (Python ingestion, validation & partitioning)
       │
       ├──► DuckDB: retail_analytics.duckdb
       │       ├── clean_sales           (511,565 valid rows; invoice_no not starting with 'C', quantity > 0, unit_price > 0)
       │       ├── cancellations         (10,206 isolated cancellation row count alongside the filtered non-positive quantity/price rows [12,325 non-positive qty, 3,690 non-positive price])
       │       └── kpi_customer_retention (cohort/monthly retention series across Dec 2009 – Dec 2010)
       │
       ├──► CSV Exports (e.g., clean_sales.csv, cancellations.csv)
       │
       ▼
  Power BI (.pbix) ──► dashboard.pdf (Single-page executive summary)
```



## Data Model Decisions & Trade-Offs

Isolating Cancellations Instead of Hard-Deleting: Partitioning 'C'-prefixed invoices and non-positive rows into cancellations (10,206 rows) rather than deleting them prevents revenue and order inflation in clean_sales while preserving full auditability for return/adjustment analysis.

DuckDB Embedded Analytical Store: Using DuckDB (retail_analytics.duckdb) provides fast local SQL execution and reproducible table generation without external database server overhead, at the trade-off of keeping the binary database file local/ignored in Git and regenerating it via pipeline.py.

Cohort Retention End-of-Window Censoring: Monthly retention drops to 21.53% in November 2010 and 0.00% in December 2010 because no subsequent period exists past the end of the dataset window to observe repeat activity—a standard right-censoring behavior that is documented rather than artificially smoothed.

Single-Page Power BI Summary: Consolidating KPI cards, trend visuals, top products, and country breakdown onto one page (dashboard.pdf) keeps executive reporting scannable at the trade-off of limiting deep multi-page drill-downs in the static PDF export.


## SQL KPI Layer & Design Choices (`metrics_definitions.sql`)
Analytical views (`kpi_overview`, `kpi_monthly_revenue`, `kpi_top_products`, `kpi_top_countries`, `kpi_customer_retention`, and `kpi_customer_clv`) sit on top of `clean_sales` so business logic lives in SQL rather than inside individual Power BI visuals:

- **Order-Level AOV (`COUNT(DISTINCT invoice_no)`):** Divides revenue by distinct invoices rather than total row counts (since one invoice spans multiple line items), wrapped in `NULLIF(..., 0)` to guard against divide-by-zero errors.
- **Guest Checkouts vs. Customer Metrics:** `NULL` `customer_id` rows count toward `total_revenue` and `total_orders` in `kpi_overview`, but are filtered out (`WHERE customer_id IS NOT NULL`) in `kpi_customer_retention` and `kpi_customer_clv` so anonymous checkouts do not merge into one synthetic customer.


- **Month-over-Month Retention (`LEFT JOIN` + `DISTINCT`):** Self-joins monthly active customers to the following month using a `LEFT JOIN` so non-returning customers remain in the denominator rather than being dropped—preserving baseline counts and exposing December right-censoring.
- **Product & Window Accuracy:** `kpi_top_products` groups strictly by `stock_code` using `MAX(description)` to prevent splitting products with minor description text differences, and `kpi_customer_clv` reports `observed_customer_revenue` to reflect spend strictly within the dataset window.





## Data Hygiene & Cleaning Rules




Raw retail datasets include cancellation invoices and non-positive adjustments that distort net sales and order counts if aggregated directly. pipeline.py partitions incoming records into two mutually exclusive tables inside retail_analytics.duckdb (and exports corresponding CSVs):


clean_sales (511,565 rows): Excludes 'C'-prefixed cancellation invoices (invoice_no) and retains only line items with strictly positive quantity > 0 and unit_price > 0.

cancellations (10,206 rows): Isolates all 'C'-prefixed cancellation lines and non-positive quantity/price rows into cancellations.csv so return activity remains auditable without reducing valid sales totals.


### Audit Summary (Raw Ingestion Breakdown)
- **Clean Sales (`clean_sales`):** `511,565` valid rows retained.
- **Cancellations (`C`-prefixed invoices):** `10,206` rows isolated into `cancellations`.
- **Non-Positive / Invalid Values:** `12,326` rows with non-positive quantities and `3,690` rows with non-positive unit prices flagged (overlapping with `C`-cancellations, while ~2,120 non-`C` rows represent stock adjustments or manual overrides).
- **Missing `customer_id`:** `107,927` guest/anonymous line items (~21% of clean sales) retained in `clean_sales` for gross revenue and order totals, but excluded from customer-level retention and CLV views.





## Key Metrics & Verified Results


All headline figures below are verified directly against retail_analytics.duckdb (clean_sales, cancellations, and kpi_customer_retention):

| Metric | Verified Value | Definition / Calculation |
| :--- | :--- | :--- |
| **Net Valid Revenue** | **$10,305,892.02** | `SUM(quantity * unit_price)` across `clean_sales` |
| **Total Valid Orders** | **20,951** | `COUNT(DISTINCT invoice_no)` in `clean_sales` |
| **Average Order Value (AOV)** | **$491.90** | `Net Valid Revenue / Total Valid Orders` (`$10,305,892.02 / 20,951`) |
| **Observed Customer Revenue (CLV Proxy)** | **$2.05K** | Mean cumulative net valid revenue per identified customer |
| **Avg Monthly Retention Rate** | **34.17%** | Average consecutive-month customer retention (Dec 2009 – Dec 2010) |
| **Isolated Cancellation / Invalid Lines** | **10,206** | Total rows isolated in `cancellations` (`cancellations.csv`) |






## Retention Trend Observations (kpi_customer_retention)

Steady Core Retention: Consecutive-month customer retention opened at 35.29% in December 2009 and held consistently between 35.76% and 40.67% from January through September 2010.

Peak Month: Retention reached a high of 43.89% in October 2010.

End-of-Window Right-Censoring: Retention dropped to 21.53% in November 2010 and 0.00% in December 2010 because December 2010 marks the end of the dataset observation window, leaving no subsequent month to observe repeat purchases.



Power BI Dashboard (dashboard.pdf)

The single-page executive report (dashboard.pdf) surfaces the DuckDB analytical layer through:

Interactive Slicers: Year / Month hierarchy filter and Country filter for dynamic cross-filtering.

Data Hygiene Annotation: Explicit note documenting the exclusion of 10,206 'C'-prefixed cancellation and non-positive rows into cancellations.csv.

 Executive KPI Cards: Net Valid Revenue ($10.31M), Average Order Value ($491.90), Observed Customer Revenue ($2.05K), and Avg Monthly Retention (34.17%).

  Visual Breakdowns:

  Net Valid Revenue by Year and Month (column chart)

  Customer Retention Rate by Cohort Month (line chart)

  Top 10 Products by Net Valid Revenue (horizontal bar chart)

  Country Breakdown Table (Country, Net Valid Revenue, and Total Orders)




Quickstart & Verification

## Configure environment (optional):
```text

cp .env.example .env

```


## Install Dependencies:
```text

pip install -r requirements.txt

```


## Run the pipeline to build retail_analytics.duckdb and CSV exports:
```text

python pipeline.py

```

## Verify DuckDB row counts and headline metrics

```text
python -c "import duckdb; con = duckdb.connect('retail_analytics.duckdb'); print('cancellations:', con.sql('SELECT COUNT(*) FROM cancellations').fetchall()); print('clean_sales:', con.sql('SELECT COUNT(*), ROUND(SUM(quantity * unit_price), 2), COUNT(DISTINCT invoice_no) FROM clean_sales').fetchall())"

```



## How to Refresh the Dashboard

Re-run the data pipeline: Execute python pipeline.py (and apply any SQL updates from metrics_definitions.sql) so retail_analytics.duckdb and exported CSVs reflect the latest data.

Clear active filters in Power BI: Open the .pbix report in Power BI Desktop and clear any active selections on the Year / Month or Country slicers (and confirm no leftover visual-level filters remain on KPI cards).

Refresh visuals: Click Refresh on the Home ribbon in Power BI Desktop to pull the updated DuckDB / source data into all visuals.

Save and re-export PDF: Save the .pbix file (Ctrl + S), then select File → Export → Export to PDF to overwrite dashboard.pdf and verify the exported single-page layout.


Time Spent: 3 hours and 13 minutes (9:15 AM - 12:28 PM):


 ## Estimated time breakdown

 
| Priority | Task | Approx. Time | What It Covered |
| :--- | :--- | :--- | :--- |
| **1 (High)** | **Data Cleaning, SQL & DuckDB Verification** | ~55 min | Isolating `10,206` cancellation/invalid rows vs. `511,565` clean rows, verifying `$10,305,892.02` revenue, `20,951` orders, `$491.90` AOV, and `34.17%` average retention in `retail_analytics.duckdb` |
| **2 (High)** | **Power BI Report & Single-Page PDF Export** | ~65 min | Building visuals, fixing card types and visual/slicer filters so numbers match ground truth, and exporting `dashboard.pdf` |
| **3 (Medium)** | **Pipeline & Metric Documentation (`pipeline.py`, `metrics_definitions.sql`, `metrics_documentation.md`)** | ~40 min | Structuring pipeline logic, SQL definitions, formulas, and business assumptions |
| **4 (Medium)** | **Repository Hygiene & `README.md` Finalization** | ~33 min | Confirming GitHub upload vs. `.gitignore` exclusions (`.env`, `retail_analytics.duckdb`, `exports/`) and formatting `README.md` with architecture, trade-offs, refresh steps, and session time |




## What Was Deferred (Out of Scope / Excluded from Repo)

* **Multi-Page Drill-Down Views & Custom Visual Styling in Power BI:** Deferred secondary drill-through pages, cosmetic theme polish, and extra chart types in favor of a single-page executive summary (`dashboard.pdf`) verified against DuckDB ground-truth metrics.
* **Live Power BI Service Publishing (`dashboard_link.txt`):** Deferred publishing to a cloud workspace and sharing a live link in favor of exporting a static, self-contained single-page `dashboard.pdf`.
* **Automated Scheduling & Orchestration:** Deferred cron/Airflow/GitHub Actions scheduling so `pipeline.py` runs deterministically on demand via CLI.
* **Tracking Heavy Binary & Generated Artifacts in Git:** Excluded `retail_analytics.duckdb` (~33 MB), `exports/`, `dashboard.pbix` (~4 MB), and local `.env` from version control via `.gitignore` so the repository stays lightweight and reproducible from `pipeline.py` and `metrics_definitions.sql`.



## What I Could Add With More Time


- **Statistical Analysis (R):** Build on top of the `clean_sales` DuckDB table to move beyond descriptive KPIs—such as analyzing order-value distributions and outliers, modeling cohort retention curves, and testing whether month-over-month retention shifts are statistically significant.



