import os
from pathlib import Path

import duckdb
import kagglehub
from dotenv import load_dotenv


def load_config() -> dict:
    load_dotenv()
    dataset = os.getenv("KAGGLE_DATASET", "lakshmi25npathi/online-retail-dataset").strip()
    if not dataset:
        raise ValueError("Missing KAGGLE_DATASET in environment or .env")

    return {
        "kaggle_dataset": dataset,
        "duckdb_path": os.getenv("DUCKDB_PATH", "retail_analytics.duckdb").strip(),
        "exports_dir": os.getenv("EXPORTS_DIR", "exports").strip(),
    }


def resolve_data_file(dataset_dir: str) -> Path:
    base = Path(dataset_dir)
    if not base.exists():
        raise FileNotFoundError(f"Downloaded dataset directory not found: {base}")

    candidates = sorted(
        list(base.rglob("*.xlsx")) + list(base.rglob("*.csv")),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"No .xlsx or .csv file found inside {base}")

    return candidates[0]


def main() -> None:
    cfg = load_config()
    exports_dir = Path(cfg["exports_dir"])
    exports_dir.mkdir(parents=True, exist_ok=True)

    print(f"Downloading dataset via kagglehub: {cfg['kaggle_dataset']}")
    download_path = kagglehub.dataset_download(cfg["kaggle_dataset"])
    data_file = resolve_data_file(download_path)
    print(f"Using source file: {data_file}")

    con = duckdb.connect(cfg["duckdb_path"])
    try:
        con.execute("INSTALL excel; LOAD excel;")
        con.execute(
            "CREATE OR REPLACE TABLE raw_transactions AS SELECT * FROM read_xlsx(?, all_varchar = true);",
            [str(data_file)],
        )

        cols = [row[0] for row in con.execute("DESCRIBE raw_transactions").fetchall()]
        print("Columns:", cols)

        total_rows = con.execute("SELECT COUNT(*) FROM raw_transactions").fetchone()[0]
        print(f"Raw row count: {total_rows:,}")

        needed = {"Invoice", "Quantity", "Price", "Customer ID"}
        if needed.issubset(set(cols)):
            audit = con.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE TRIM(CAST("Invoice" AS VARCHAR)) LIKE 'C%') AS cancellation_rows,
                    COUNT(*) FILTER (WHERE TRY_CAST("Quantity" AS DOUBLE) <= 0 OR "Quantity" IS NULL OR TRIM(CAST("Quantity" AS VARCHAR)) = '') AS non_positive_or_bad_qty,
                    COUNT(*) FILTER (WHERE TRY_CAST("Price" AS DOUBLE) <= 0 OR "Price" IS NULL OR TRIM(CAST("Price" AS VARCHAR)) = '') AS non_positive_or_bad_price,
                    COUNT(*) FILTER (WHERE "Customer ID" IS NULL OR TRIM(CAST("Customer ID" AS VARCHAR)) = '') AS missing_customer_id
                FROM raw_transactions;
                """
            ).fetchone()
            print(
                "Audit summary -> "
                f"C-cancellations: {audit[0]:,}, "
                f"non-positive/bad Qty: {audit[1]:,}, "
                f"non-positive/bad Price: {audit[2]:,}, "
                f"missing Customer ID: {audit[3]:,}"
            )

        con.execute(
            """
            CREATE OR REPLACE TABLE clean_sales AS
            WITH parsed AS (
                SELECT
                    TRIM(CAST("Invoice" AS VARCHAR)) AS invoice_no,
                    TRIM(CAST("StockCode" AS VARCHAR)) AS stock_code,
                    NULLIF(TRIM(CAST("Description" AS VARCHAR)), '') AS description,
                    TRY_CAST("Quantity" AS BIGINT) AS quantity,
                    CASE
                        WHEN TRY_CAST(TRIM(CAST("InvoiceDate" AS VARCHAR)) AS DOUBLE) IS NOT NULL
                            THEN CAST('1899-12-30' AS TIMESTAMP)
                                 + (TRY_CAST(TRIM(CAST("InvoiceDate" AS VARCHAR)) AS DOUBLE) * INTERVAL '1 day')
                        ELSE COALESCE(
                            TRY_STRPTIME(TRIM(CAST("InvoiceDate" AS VARCHAR)), '%Y-%m-%d %H:%M:%S'),
                            TRY_STRPTIME(TRIM(CAST("InvoiceDate" AS VARCHAR)), '%Y-%m-%d %H:%M'),
                            TRY_STRPTIME(TRIM(CAST("InvoiceDate" AS VARCHAR)), '%m/%d/%Y %H:%M'),
                            TRY_STRPTIME(TRIM(CAST("InvoiceDate" AS VARCHAR)), '%d/%m/%Y %H:%M'),
                            TRY_CAST("InvoiceDate" AS TIMESTAMP)
                        )
                    END AS invoice_timestamp,
                    TRY_CAST("Price" AS DOUBLE) AS unit_price,
                    NULLIF(TRIM(CAST("Customer ID" AS VARCHAR)), '') AS customer_id,
                    NULLIF(TRIM(CAST("Country" AS VARCHAR)), '') AS country
                FROM raw_transactions
            )
            SELECT
                invoice_no,
                stock_code,
                description,
                quantity,
                invoice_timestamp,
                unit_price,
                quantity * unit_price AS line_total,
                customer_id,
                country
            FROM parsed
            WHERE invoice_no NOT LIKE 'C%'
              AND quantity > 0
              AND unit_price > 0
              AND invoice_timestamp IS NOT NULL;
            """
        )

        con.execute(
            """
            CREATE OR REPLACE TABLE cancellations AS
            WITH parsed AS (
                SELECT
                    TRIM(CAST("Invoice" AS VARCHAR)) AS invoice_no,
                    TRIM(CAST("StockCode" AS VARCHAR)) AS stock_code,
                    NULLIF(TRIM(CAST("Description" AS VARCHAR)), '') AS description,
                    TRY_CAST("Quantity" AS BIGINT) AS quantity,
                    CASE
                        WHEN TRY_CAST(TRIM(CAST("InvoiceDate" AS VARCHAR)) AS DOUBLE) IS NOT NULL
                            THEN CAST('1899-12-30' AS TIMESTAMP)
                                 + (TRY_CAST(TRIM(CAST("InvoiceDate" AS VARCHAR)) AS DOUBLE) * INTERVAL '1 day')
                        ELSE COALESCE(
                            TRY_STRPTIME(TRIM(CAST("InvoiceDate" AS VARCHAR)), '%Y-%m-%d %H:%M:%S'),
                            TRY_STRPTIME(TRIM(CAST("InvoiceDate" AS VARCHAR)), '%Y-%m-%d %H:%M'),
                            TRY_STRPTIME(TRIM(CAST("InvoiceDate" AS VARCHAR)), '%m/%d/%Y %H:%M'),
                            TRY_STRPTIME(TRIM(CAST("InvoiceDate" AS VARCHAR)), '%d/%m/%Y %H:%M'),
                            TRY_CAST("InvoiceDate" AS TIMESTAMP)
                        )
                    END AS invoice_timestamp,
                    TRY_CAST("Price" AS DOUBLE) AS unit_price,
                    NULLIF(TRIM(CAST("Customer ID" AS VARCHAR)), '') AS customer_id,
                    NULLIF(TRIM(CAST("Country" AS VARCHAR)), '') AS country
                FROM raw_transactions
            )
            SELECT
                invoice_no,
                stock_code,
                description,
                quantity,
                invoice_timestamp,
                unit_price,
                quantity * unit_price AS line_total,
                customer_id,
                country
            FROM parsed
            WHERE invoice_no LIKE 'C%';
            """
        )

        clean_rows = con.execute("SELECT COUNT(*) FROM clean_sales").fetchone()[0]
        cancel_rows = con.execute("SELECT COUNT(*) FROM cancellations").fetchone()[0]
        print(f"Clean sales row count: {clean_rows:,} | Cancellations row count: {cancel_rows:,}")

        clean_csv = str(exports_dir / "clean_sales.csv").replace("'", "''")
        cancel_csv = str(exports_dir / "cancellations.csv").replace("'", "''")
        con.execute(f"COPY clean_sales TO '{clean_csv}' (HEADER, DELIMITER ',');")
        con.execute(f"COPY cancellations TO '{cancel_csv}' (HEADER, DELIMITER ',');")
        metrics_sql_path = Path(__file__).resolve().parent / "metrics_definitions.sql"
        if metrics_sql_path.exists():
            con.execute(metrics_sql_path.read_text(encoding="utf-8"))
            overview = con.execute("SELECT * FROM kpi_overview").fetchone()
            print(
                "KPI overview -> "
                f"revenue: {overview[0]:,.2f}, "
                f"orders: {overview[1]:,}, "
                f"units: {overview[2]:,}, "
                f"AOV: {overview[3]:,.2f}, "
                f"known-customer revenue: {overview[4]:,.2f}, "
                f"unique customers: {overview[6]:,}"
            )

            monthly_csv = str(exports_dir / "kpi_monthly_revenue.csv").replace("'", "''")
            products_csv = str(exports_dir / "kpi_top_products.csv").replace("'", "''")
            countries_csv = str(exports_dir / "kpi_top_countries.csv").replace("'", "''")
            retention_csv = str(exports_dir / "kpi_customer_retention.csv").replace("'", "''")
            clv_csv = str(exports_dir / "kpi_customer_clv.csv").replace("'", "''")
            con.execute(f"COPY (SELECT * FROM kpi_monthly_revenue) TO '{monthly_csv}' (HEADER, DELIMITER ',');")
            con.execute(f"COPY (SELECT * FROM kpi_top_products) TO '{products_csv}' (HEADER, DELIMITER ',');")
            con.execute(f"COPY (SELECT * FROM kpi_top_countries) TO '{countries_csv}' (HEADER, DELIMITER ',');")
            con.execute(f"COPY (SELECT * FROM kpi_customer_retention) TO '{retention_csv}' (HEADER, DELIMITER ',');")
            con.execute(f"COPY (SELECT * FROM kpi_customer_clv) TO '{clv_csv}' (HEADER, DELIMITER ',');")
        else:
            print(f"Warning: {metrics_sql_path} not found; skipped KPI views and exports.")

        print(f"Exported CSVs to {exports_dir}")
    finally:
        con.close()


if __name__ == "__main__":
    main()
