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

## Data Hygiene & Cleaning Rules




Raw retail datasets include cancellation invoices and non-positive adjustments that distort net sales and order counts if aggregated directly. pipeline.py partitions incoming records into two mutually exclusive tables inside retail_analytics.duckdb (and exports corresponding CSVs):


clean_sales (511,565 rows): Excludes 'C'-prefixed cancellation invoices (invoice_no) and retains only line items with strictly positive quantity > 0 and unit_price > 0.

cancellations (10,206 rows): Isolates all 'C'-prefixed cancellation lines and non-positive quantity/price rows into cancellations.csv so return activity remains auditable without reducing valid sales totals.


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


