# Retail Sales & Customer Retention Analytics Pipeline

An end-to-end retail data engineering and analytics pipeline built with Python, PostgreSQL, SQL, and Power BI on a hardened Ubuntu Server LTS host. The project ingests raw online retail transaction records, isolates cancellation invoices (`C%`) and filters non-positive/invalid rows from valid sales for auditability, **`[NEW]`** tracks deployment-scoped execution metadata per run in PostgreSQL, **`[NEW]`** enforces least-privilege PostgreSQL RBAC via Git-safe runtime secret injection, calculates core revenue and retention KPIs, deploys updates automatically via a self-hosted GitHub Actions runner, and presents the results in a single-page Power BI report (`dashboard.pdf`).

> **`[NEW — Updated December 25, 2026]` Deployment-Scoped Observability:** Added a `pipeline_runs` table and index (`idx_pipeline_runs_started_at`) in `metrics_definitions.sql` alongside run-tracking helpers (`get_commit_sha()`, `start_pipeline_run()`, `finish_pipeline_run()`) and fail-safe `try/except` rollback logging in `pipeline.py`.
>
> **`[NEW — Updated December 28, 2026]` Least-Privilege PostgreSQL RBAC & KPI Precision:** Added `sql/rbac_roles.sql` (using native `psql` `\gexec` and runtime `-v` variables) to revoke default `PUBLIC` schema privileges and isolate `retail_pipeline` (owner/write), `analyst_readonly` (`SELECT` on `clean_sales` + 6 `kpi_*` views), and `bi_service` (`SELECT` strictly on 6 `kpi_*` views) on the `analytics` database. Also updated `monthly_aov` in `kpi_monthly_revenue` to `ROUND(..., 2)` (`metrics_definitions.sql`) and re-applied in place via piped stdin to preserve all RBAC grants.

---

## Repository Structure

```text
analytics-assessment/
├── .github/
│   └── workflows/
│       └── ci.yml              # GitHub Actions CI/CD (secret check, Ruff, pytest, deploy, verify, rollback & alert)
├── sql/
│   └── rbac_roles.sql          # [NEW] Git-safe least-privilege PostgreSQL RBAC setup (\gexec + runtime -v variables)
├── tests/
│   └── test_pipeline.py        # Unit tests with sqlite3 & Decimal assertions
├── README.md                   # Project overview, verified results, and setup instructions
├── pipeline.py                 # Data ingestion, cleaning, [NEW] run observability, and PostgreSQL table/CSV generation
├── metrics_definitions.sql     # SQL definitions for [NEW] pipeline_runs, clean sales, cancellations, and KPIs (incl. rounded monthly_aov)
├── metrics_documentation.md    # Metric formulas, business rules, and analytical assumptions
├── requirements.txt            # Python package dependencies
├── dashboard.pdf               # Single-page exported Power BI dashboard
├── exports/                    # Generated CSV exports (excluded via .gitignore)
├── .env.example                # Environment configuration template
└── .gitignore                  # Excludes local .env, .venv/, and generated exports
```

---

## Architecture & Data Model

```text
[Raw Retail Data: KAGGLE_DATASET via kagglehub (default: lakshmi25npathi/online-retail-dataset)]
       │
       ▼
  pipeline.py (Python ingestion via openpyxl/csv, validation, partitioning & [NEW] run logging)
       │
       ├──► PostgreSQL (via psycopg[binary] on Ubuntu Server LTS — database: analytics)
       │       ├── [NEW] pipeline_runs   (Deployment-scoped run metadata: commit SHA, duration, row counts, status)
       │       ├── raw_transactions      (All ingested rows, including non-C invalid/non-positive rows)
       │       ├── clean_sales           (Valid sales rows; NUMERIC & CHECK constraints)
       │       ├── cancellations         (Cancellation invoices where invoice_no LIKE 'C%')
       │       ├── KPI Views             (6 analytical views in metrics_definitions.sql)
       │       └── [NEW] RBAC Roles      (retail_pipeline: owner/write | analyst_readonly: clean_sales + KPIs | bi_service: KPIs only)
       │
       ├──► CSV Exports (exports/*.csv — generated locally, excluded via .gitignore)
       │
       ▼
  Power BI (.pbix) ──► dashboard.pdf (Single-page executive summary)
```

---

## `[NEW]` Deployment-Scoped Observability (`pipeline_runs`)

Every execution of `pipeline.py` opens a record in `pipeline_runs` before processing and updates it on completion or failure:

* **Deployment Context:** Captures `commit_sha` (`GITHUB_SHA` in CI, falling back to `git rev-parse --short=12 HEAD` with narrowed `(subprocess.SubprocessError, OSError)` handling to satisfy Ruff `BLE001`), `environment` (`ubuntu-server-lts`), and `trigger_source` (`PIPELINE_TRIGGER`, defaulting to `local`).
* **Execution & Row Telemetry:** Tracks `status` (`running`, `success`, `failed`, `rolled_back`), `rollback_status` (`none`, `triggered`, `succeeded`, `failed`), `started_at`, `finished_at`, `duration_ms`, `rows_ingested`, `rows_clean`, and `rows_quarantined` (`rows_ingested - rows_clean`).
* **Fail-Safe Error Capture:** If an exception occurs mid-run, `pipeline.py` calls `conn.rollback()` to reset the aborted transaction before logging `status = 'failed'` and a truncated `error_message` (up to 1,000 characters), then re-raises.
* **Fast Triage Index:** Indexed on `started_at DESC` (`idx_pipeline_runs_started_at`) so recent runs can be inspected immediately:

```sql
SELECT
    run_id,
    commit_sha,
    trigger_source,
    status,
    rollback_status,
    duration_ms,
    rows_ingested,
    rows_clean,
    rows_quarantined,
    started_at
FROM pipeline_runs
ORDER BY started_at DESC
LIMIT 5;
```

---

## `[NEW]` Least-Privilege PostgreSQL RBAC (`sql/rbac_roles.sql`)

Access to the live `analytics` database is locked down by revoking default `PUBLIC` privileges on schema `public` and separating write, analyst, and BI responsibilities:

* **`retail_pipeline` (Owner / Write):** Owns the tables and views and retains `CREATE` privileges on schema `public` for pipeline runs and view updates.
* **`analyst_readonly` (Read-Only Analyst):** Login role with `NOSUPERUSER NOCREATEDB NOCREATEROLE` granted `SELECT` strictly on `clean_sales` (verified: 530,105 rows) and the six `kpi_*` views; explicitly revoked from `raw_transactions` and `cancellations`.
* **`bi_service` (BI Reporting Only):** Login role with `NOSUPERUSER NOCREATEDB NOCREATEROLE` granted `SELECT` strictly on the six `kpi_*` views; blocked from all base tables (verified: `permission denied for table clean_sales`).
* **Git-Safe Secret Injection (`\gexec`):** Uses `psql` conditional `\gexec` execution and runtime `-v` variables (`:'analyst_password'`, `:'bi_password'`) so no passwords are hardcoded or committed to Git.

Apply RBAC roles from the repo root on the Ubuntu VM:

```bash
cd ~/analytics-assessment
sudo -u postgres psql -d analytics \
  -v analyst_password='YOUR_ANALYST_PW' \
  -v bi_password='YOUR_BI_PW' \
  -f sql/rbac_roles.sql
```

---

## Data Model Decisions & Trade-Offs

* **Isolating Cancellations Instead of Hard-Deleting:** Partitioning cancellation invoices (`invoice_no LIKE 'C%'`) into `cancellations` (9,288 rows in the verified Ubuntu PostgreSQL run) rather than deleting them prevents revenue and order inflation in `clean_sales` while preserving full auditability for return analysis. Non-`C` rows with non-positive quantities/prices or missing timestamps are excluded from `clean_sales` and retained in `raw_transactions`.
* **PostgreSQL Over DuckDB:** Replaced DuckDB across `pipeline.py`, `requirements.txt`, and `tests/test_pipeline.py` with PostgreSQL (`psycopg[binary]`) and standard-library `sqlite3` in unit tests, eliminating prebuilt binary CPU-instruction issues on the Linux VM and establishing a production-style relational store with explicit `NUMERIC(12, 4)` / `NUMERIC(14, 4)` types, `NOT NULL` rules, and `CHECK` constraints.
* **Cohort Retention End-of-Window Censoring:** Monthly retention drops at the end of the dataset observation window because no subsequent period exists past the end of the window to observe repeat activity—a standard right-censoring behavior that is documented rather than artificially smoothed.
* **Single-Page Power BI Summary:** Consolidating KPI cards, trend visuals, top products, and country breakdown onto one page (`dashboard.pdf`) keeps executive reporting scannable at the trade-off of limiting deep multi-page drill-downs in the static PDF export.
* **Retaining `retail_pipeline` vs. Creating `etl_writer`:** Kept `retail_pipeline` as the owner/write role to avoid refactoring existing `.env` and `pipeline.py` configurations while still isolating `analyst_readonly` and `bi_service`.
* **`\gexec` + Runtime `-v` Variables vs. External Secret Vaults:** Keeps `sql/rbac_roles.sql` secret-free and idempotent in Git without adding external secrets-manager overhead on a single Ubuntu VM, trading off supplying `-v` flags at execution time.
* **Piped Stdin vs. Loosening Home-Directory Permissions:** Piped SQL from the user shell into `sudo -u postgres psql` instead of granting the `postgres` OS user read access to `/home/one-winged-adi`.
* **`CREATE OR REPLACE VIEW` vs. `DROP VIEW`:** Updating `kpi_monthly_revenue` in place preserves existing `analyst_readonly` and `bi_service` `SELECT` grants automatically without needing to re-run `sql/rbac_roles.sql`.

---

## SQL KPI Layer & Design Choices (`metrics_definitions.sql`)

Analytical views (`kpi_overview`, `kpi_monthly_revenue`, `kpi_top_products`, `kpi_top_countries`, `kpi_customer_retention`, and `kpi_customer_clv`) sit on top of `clean_sales` so business logic lives in SQL rather than inside individual Power BI visuals:

* **Order-Level AOV (`COUNT(DISTINCT invoice_no)`):** Divides revenue by distinct invoices rather than total row counts (since one invoice spans multiple line items), wrapped in `NULLIF(..., 0)` to guard against divide-by-zero errors. **`[NEW]`** `monthly_aov` in `kpi_monthly_revenue` is rounded to 2 decimal places via `ROUND(SUM(line_total) / NULLIF(COUNT(DISTINCT invoice_no), 0), 2)` (e.g., `528.38`, `636.62`, `476.03`).
* **Guest Checkouts vs. Customer Metrics:** `NULL` `customer_id` rows count toward gross revenue and order totals in `kpi_overview`, but are filtered out (`WHERE customer_id IS NOT NULL`) in `kpi_customer_retention` and `kpi_customer_clv` so anonymous checkouts do not merge into one synthetic customer.
* **Month-over-Month Retention (`LEFT JOIN` + `DISTINCT`):** Self-joins monthly active customers to the following month using a `LEFT JOIN` so non-returning customers remain in the denominator rather than being dropped—preserving baseline counts and exposing window-end right-censoring.
* **Product & Window Accuracy:** `kpi_top_products` groups strictly by `stock_code` using `MAX(description)` to prevent splitting products with minor description text differences, and `kpi_customer_clv` reports observed revenue strictly within the dataset window.

---

## Data Hygiene & Cleaning Rules

`pipeline.py` downloads `KAGGLE_DATASET` (defaulting to `lakshmi25npathi/online-retail-dataset`), dynamically selects the largest `.xlsx` or `.csv` file in the download directory, and loads every row into `raw_transactions`. From there, records are separated into PostgreSQL tables (and exported to `exports/`):

* **`clean_sales`:** Retains rows where `invoice_no IS NOT NULL`, `invoice_no NOT LIKE 'C%'`, `quantity > 0`, `unit_price > 0`, and `invoice_timestamp IS NOT NULL`, enforcing explicit `NUMERIC(12, 4)` / `NUMERIC(14, 4)` decimal types, `NOT NULL` rules, and `CHECK` constraints.
* **`cancellations`:** Isolates cancellation invoices matching `invoice_no LIKE 'C%'` so return activity remains auditable without distorting valid sales totals. Non-`C` rows with non-positive quantities/prices or missing invoice metadata are excluded from `clean_sales` and remain in `raw_transactions`.

---

## Audit Summary (Verified Ubuntu Server LTS PostgreSQL Run)

* **Raw Rows Ingested:** 541,910 rows read from `online_retail_II.xlsx` via `kagglehub` and `openpyxl`.
* **Clean Sales (`clean_sales`):** 530,105 reconciled rows retained.
* **Cancellations (`cancellations`):** 9,288 `C%` cancellation rows isolated for auditability.
* **Remaining Excluded Rows:** Retained in `raw_transactions` only (non-`C` rows failing quantity, price, or timestamp checks).
* **Repository Exclusions (`.gitignore`):** `.env`, `.venv/`, and `exports/` are excluded from Git and verified via CI secret-hygiene checks.

---

## Key Metrics & Verified Results

The figures below reflect a verified end-to-end `pipeline.py` run against PostgreSQL on the Ubuntu Server LTS VM (values will vary if the upstream dataset changes):

| Metric | Verified Value | Definition / Calculation |
| :--- | :--- | :--- |
| **Total Reconciled Revenue** | **$10,666,702.54** | Reconciled valid revenue across `clean_sales` |
| **Known-Customer Revenue** | **$8,911,425.90** | Revenue across identified customers (`customer_id IS NOT NULL`) |
| **Unique Identified Customers** | **4,338** | Distinct non-null `customer_id` count in `clean_sales` |
| **Total Valid Orders** | **19,960** | Distinct valid `invoice_no` count in `clean_sales` |
| **Clean Sales Rows (`clean_sales`)** | **530,105** | Reconciled rows with strict `NUMERIC` & `CHECK` constraints |
| **Isolated Cancellations (`cancellations`)** | **9,288** | Rows matching `invoice_no LIKE 'C%'` |

---

## Host Security & CI/CD Baseline

* **UFW Firewall:** Active with default-deny incoming and default-allow outgoing policies; only OpenSSH (`22/tcp` IPv4 and IPv6) permitted.
* **SSH Hardening:** `/etc/ssh/sshd_config.d/50-cloud-init.conf` and `/etc/ssh/sshd_config.d/99-hardening.conf` enforce `PasswordAuthentication no` alongside `PermitRootLogin no`, `KbdInteractiveAuthentication no`, `PubkeyAuthentication yes`, `MaxAuthTries 3`, and `X11Forwarding no`, validated with `sshd -t`.
* **Fail2ban & GitHub Actions CI/CD:** Fail2ban `sshd` jail (`backend = systemd`, `maxretry = 4`, `findtime = 10m`, `bantime = 1h`) is active alongside `.github/workflows/ci.yml`, which runs secret-hygiene checks, `ruff check .`, and `pytest -v` on `ubuntu-latest`, followed by a `deploy` job on a background self-hosted runner (`ubuntu-server-lts`). Before syncing `/home/one-winged-adi/analytics-assessment` to `origin/main`, the job records the current known-good commit SHA (`pre_deploy`), updates dependencies, and verifies PostgreSQL, Fail2ban, UFW, and effective `sshd -T` settings via a scoped passwordless sudoers rule (`/etc/sudoers.d/ci-verify`) without exposing SSH ports or storing private keys in GitHub secrets. If deployment or verification fails, a `failure()` block automatically rolls the repository and Python virtualenv back to the previous commit SHA and sends an alert via the optional `ALERT_WEBHOOK_URL` repository secret.

---

## Power BI Dashboard (`dashboard.pdf`)

The single-page executive report (`dashboard.pdf`) surfaces the analytical layer through:

* **Interactive Slicers:** Year / Month hierarchy filter and Country filter for dynamic cross-filtering.
* **Data Hygiene Annotation:** Exclusion of cancellation invoices (`cancellations`) and non-positive/invalid rows (retained in `raw_transactions`) from `clean_sales`.
* **Executive KPI Cards:** Headline revenue, order value, customer metrics, and retention summary.
* **Visual Breakdowns:**
  * Net Valid Revenue by Year and Month (column chart)
  * Customer Retention Rate by Cohort Month (line chart)
  * Top 10 Products by Net Valid Revenue (horizontal bar chart)
  * Country Breakdown Table (Country, Net Valid Revenue, and Total Orders)

---

## Quickstart & Verification

Configure environment (optional, required for running `pipeline.py`):

Create a local `.env` file (`chmod 600 .env`) with `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `KAGGLE_USERNAME`, and `KAGGLE_KEY`.

Install Dependencies:

```bash
pip install -r requirements.txt
```

Run the pipeline to build PostgreSQL tables, views, `[NEW]` run metadata, and CSV exports:

```bash
python pipeline.py
```

Apply updated KPI view definitions as `retail_pipeline` (piped from your shell so `postgres` does not need read access to your home directory):

```bash
{ echo "SET ROLE retail_pipeline;"; cat ~/analytics-assessment/metrics_definitions.sql; } | sudo -u postgres psql -d analytics
```

Verify tests, linter, and host security services:

```bash
pytest -q && ruff check . && systemctl is-active postgresql ssh && sudo ufw status && sudo fail2ban-client status sshd
```

Verify RBAC enforcement and rounded KPI output:

```bash
psql -h localhost -U analyst_readonly -d analytics -c "SELECT COUNT(*) FROM clean_sales;"
psql -h localhost -U bi_service -d analytics -c "SELECT * FROM kpi_monthly_revenue LIMIT 3;"
psql -h localhost -U bi_service -d analytics -c "SELECT COUNT(*) FROM clean_sales;"  # Expected: ERROR: permission denied for table clean_sales
```

---

## How to Refresh the Dashboard

1. **Re-run the data pipeline:** Execute `python pipeline.py` (and apply any SQL updates from `metrics_definitions.sql`) so PostgreSQL tables, views, `[NEW]` `pipeline_runs`, and exported CSVs in `exports/` reflect the latest data.
2. **Clear active filters in Power BI:** Open the `.pbix` report in Power BI Desktop and clear any active selections on the Year / Month or Country slicers (and confirm no leftover visual-level filters remain on KPI cards).
3. **Refresh visuals:** Click **Refresh** on the **Home** ribbon in Power BI Desktop to pull updated data into all visuals.
4. **Save and re-export PDF:** Save the `.pbix` file (`Ctrl + S`), then select **File → Export → Export to PDF** to overwrite `dashboard.pdf` and verify the exported single-page layout.

---

## What Was Deferred (Out of Scope / Excluded from Repo)

* **Full-System AIDE Baseline Scan:** Halted `aideinit` after 8+ minutes of single-threaded OS-wide hashing and removed `/var/lib/aide/aide.db.new` in favor of keeping UFW, key-only SSH, and Fail2ban active.
* **Multi-Page Drill-Down Views & Custom Visual Styling in Power BI:** Deferred secondary drill-through pages, cosmetic theme polish, and extra chart types in favor of a single-page executive summary (`dashboard.pdf`).
* **Live Power BI Service Publishing (`dashboard_link.txt`):** Deferred publishing to a cloud workspace and sharing a live link in favor of exporting a static, self-contained single-page `dashboard.pdf`.
* **Tracking Heavy Binary & Generated Artifacts in Git:** Excluded `.env`, `.venv/`, and `exports/` from version control via `.gitignore` so the repository stays lightweight and reproducible from `pipeline.py` and `metrics_definitions.sql`.

---

## What I Could Add With More Time

* **`[NEW]` Semantic & Quarantine Data Contract:** Automated reconciliation assertions (row counts, null spikes, cancellation ratio vs. the prior `pipeline_runs` row) that fail loudly before Power BI refreshes.
* **Statistical Analysis (R):** Build on top of the `clean_sales` PostgreSQL table/exports to move beyond descriptive KPIs—such as analyzing order-value distributions and outliers, modeling cohort retention curves, and testing whether month-over-month retention shifts are statistically significant.
* **Scoped File Integrity Monitoring:** Revisit integrity checks using a lightweight, scoped configuration targeting critical security configs and repository assets rather than full-OS scanning.
