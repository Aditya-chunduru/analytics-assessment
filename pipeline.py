<<<<<<< HEAD
import csv
import os
import kagglehub
import openpyxl
import psycopg
from pathlib import Path

from dotenv import load_dotenv


def load_config() -> dict:
    load_dotenv()
    dataset = os.getenv("KAGGLE_DATASET", "lakshmi25npathi/online-retail-dataset").strip()
    if not dataset:
        raise ValueError("Missing KAGGLE_DATASET in environment or .env")

    pg_dsn = os.getenv("DATABASE_URL", "").strip()
    if not pg_dsn:
        pg_dsn = (
            f"host={os.getenv('PGHOST', 'localhost').strip()} "
            f"port={os.getenv('PGPORT', '5432').strip()} "
            f"dbname={os.getenv('PGDATABASE', 'analytics_assessment').strip()} "
            f"user={os.getenv('PGUSER', 'adi').strip()} "
            f"password={os.getenv('PGPASSWORD', '').strip()}"
        )

    return {
        "kaggle_dataset": dataset,
        "pg_dsn": pg_dsn,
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


def load_rows_as_text(data_file: Path) -> tuple[list[str], list[list[str]]]:
    if data_file.suffix.lower() == ".xlsx":
        wb = openpyxl.load_workbook(data_file, read_only=True, data_only=True)
        ws = wb.active
        row_iter = ws.iter_rows(values_only=True)
        header_raw = next(row_iter, None)
        if not header_raw:
            raise ValueError(f"Empty spreadsheet: {data_file}")
        headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(header_raw)]
        rows = [
            ["" if v is None else str(v) for v in r]
            for r in row_iter
            if any(v is not None and str(v).strip() != "" for v in r)
        ]
        wb.close()
        return headers, rows

    with data_file.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header_raw = next(reader, None)
        if not header_raw:
            raise ValueError(f"Empty CSV file: {data_file}")
        headers = [h.strip() for h in header_raw]
        rows = [r for r in reader if any(cell.strip() != "" for cell in r)]
        return headers, rows


def export_query_to_csv(cur: psycopg.Cursor, query: str, out_path: Path) -> None:
    cur.execute(query)
    col_names = [desc[0] for desc in cur.description]
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(col_names)
        for row in cur:
            writer.writerow(row)


def main() -> None:
    cfg = load_config()
    exports_dir = Path(cfg["exports_dir"])
    exports_dir.mkdir(parents=True, exist_ok=True)

    print(f"Downloading dataset via kagglehub: {cfg['kaggle_dataset']}")
    download_path = kagglehub.dataset_download(cfg["kaggle_dataset"])
    data_file = resolve_data_file(download_path)
    print(f"Using source file: {data_file}")

    headers, rows = load_rows_as_text(data_file)
    quoted_cols = ", ".join(f'"{c.replace(chr(34), chr(34)*2)}" TEXT' for c in headers)
    insert_cols = ", ".join(f'"{c.replace(chr(34), chr(34)*2)}"' for c in headers)
    placeholders = ", ".join(["%s"] * len(headers))

    with psycopg.connect(cfg["pg_dsn"]) as conn, conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS raw_transactions CASCADE;")
        cur.execute(f"CREATE TABLE raw_transactions ({quoted_cols});")

        if rows:
            cur.executemany(
                f"INSERT INTO raw_transactions ({insert_cols}) VALUES ({placeholders});",
                rows,
            )

        cur.execute("SELECT COUNT(*) FROM raw_transactions;")
        total_rows = cur.fetchone()[0]
        print("Columns:", headers)
        print(f"Raw row count: {total_rows:,}")

        needed = {"Invoice", "Quantity", "Price", "Customer ID"}
        if needed.issubset(set(headers)):
            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE TRIM("Invoice") LIKE 'C%%') AS cancellation_rows,
                    COUNT(*) FILTER (
                        WHERE "Quantity" IS NULL
                           OR TRIM("Quantity") = ''
                           OR TRIM("Quantity") !~ '^-?[0-9]+(\\.[0-9]+)?$'
                           OR CAST(TRIM("Quantity") AS DOUBLE PRECISION) <= 0
                    ) AS non_positive_or_bad_qty,
                    COUNT(*) FILTER (
                        WHERE "Price" IS NULL
                           OR TRIM("Price") = ''
                           OR TRIM("Price") !~ '^-?[0-9]+(\\.[0-9]+)?$'
                           OR CAST(TRIM("Price") AS DOUBLE PRECISION) <= 0
                    ) AS non_positive_or_bad_price,
                    COUNT(*) FILTER (
                        WHERE "Customer ID" IS NULL OR TRIM("Customer ID") = ''
                    ) AS missing_customer_id
                FROM raw_transactions;
                """
            )
            audit = cur.fetchone()
            print(
                "Audit summary -> "
                f"C-cancellations: {audit[0]:,}, "
                f"non-positive/bad Qty: {audit[1]:,}, "
                f"non-positive/bad Price: {audit[2]:,}, "
                f"missing Customer ID: {audit[3]:,}"
            )

        parsed_cte = """
        WITH parsed AS (
            SELECT
                TRIM("Invoice") AS invoice_no,
                TRIM("StockCode") AS stock_code,
                NULLIF(TRIM("Description"), '') AS description,
                CASE
                    WHEN TRIM("Quantity") ~ '^-?[0-9]+$' THEN CAST(TRIM("Quantity") AS BIGINT)
                    WHEN TRIM("Quantity") ~ '^-?[0-9]+\\.[0-9]+$' THEN CAST(CAST(TRIM("Quantity") AS DOUBLE PRECISION) AS BIGINT)
                    ELSE NULL
                END AS quantity,
                CASE
                    WHEN TRIM("InvoiceDate") ~ '^[0-9]+(\\.[0-9]+)?$'
                        THEN TIMESTAMP '1899-12-30' + (CAST(TRIM("InvoiceDate") AS DOUBLE PRECISION) * INTERVAL '1 day')
                    WHEN TRIM("InvoiceDate") ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}'
                        THEN TO_TIMESTAMP(SUBSTRING(TRIM("InvoiceDate") FROM 1 FOR 19), 'YYYY-MM-DD HH24:MI:SS')
                    WHEN TRIM("InvoiceDate") ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}$'
                        THEN TO_TIMESTAMP(TRIM("InvoiceDate"), 'YYYY-MM-DD HH24:MI')
                    WHEN TRIM("InvoiceDate") ~ '^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4} [0-9]{1,2}:[0-9]{2}'
                        THEN TO_TIMESTAMP(TRIM("InvoiceDate"), 'MM/DD/YYYY HH24:MI')
                    ELSE NULL
                END AS invoice_timestamp,
                CASE
                    WHEN TRIM("Price") ~ '^-?[0-9]+(\\.[0-9]+)?$' THEN CAST(TRIM("Price") AS NUMERIC(14, 4))
                    ELSE NULL
                END AS unit_price,
                NULLIF(TRIM("Customer ID"), '') AS customer_id,
                NULLIF(TRIM("Country"), '') AS country
            FROM raw_transactions
        )
        """

        cur.execute("DROP TABLE IF EXISTS clean_sales CASCADE;")
        cur.execute(
            f"""
            CREATE TABLE clean_sales AS
            {parsed_cte}
            SELECT
                invoice_no,
                stock_code,
                description,
                quantity,
                invoice_timestamp,
                unit_price,
                (quantity::NUMERIC * unit_price)::NUMERIC(14, 2) AS line_total,
                customer_id,
                country
            FROM parsed
            WHERE invoice_no NOT LIKE 'C%%'
              AND quantity > 0
              AND unit_price > 0
              AND invoice_timestamp IS NOT NULL;
            """
        )

        cur.execute("DROP TABLE IF EXISTS cancellations CASCADE;")
        cur.execute(
            f"""
            CREATE TABLE cancellations AS
            {parsed_cte}
            SELECT
                invoice_no,
                stock_code,
                description,
                quantity,
                invoice_timestamp,
                unit_price,
                (quantity::NUMERIC * unit_price)::NUMERIC(14, 2) AS line_total,
                customer_id,
                country
            FROM parsed
            WHERE invoice_no LIKE 'C%%';
            """
        )

        cur.execute("SELECT COUNT(*) FROM clean_sales;")
        clean_rows = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM cancellations;")
        cancel_rows = cur.fetchone()[0]
        print(f"Clean sales row count: {clean_rows:,} | Cancellations row count: {cancel_rows:,}")

        export_query_to_csv(cur, "SELECT * FROM clean_sales;", exports_dir / "clean_sales.csv")
        export_query_to_csv(cur, "SELECT * FROM cancellations;", exports_dir / "cancellations.csv")

        metrics_sql_path = Path(__file__).resolve().parent / "metrics_definitions.sql"
        if metrics_sql_path.exists():
            cur.execute(metrics_sql_path.read_text(encoding="utf-8"))
            cur.execute("SELECT * FROM kpi_overview;")
            overview = cur.fetchone()
            print(
                "KPI overview -> "
                f"revenue: {overview[0]:,.2f}, "
                f"orders: {overview[1]:,}, "
                f"units: {overview[2]:,}, "
                f"AOV: {overview[3]:,.2f}, "
                f"known-customer revenue: {overview[4]:,.2f}, "
                f"unique customers: {overview[6]:,}"
            )

            export_query_to_csv(cur, "SELECT * FROM kpi_monthly_revenue;", exports_dir / "kpi_monthly_revenue.csv")
            export_query_to_csv(cur, "SELECT * FROM kpi_top_products;", exports_dir / "kpi_top_products.csv")
            export_query_to_csv(cur, "SELECT * FROM kpi_top_countries;", exports_dir / "kpi_top_countries.csv")
            export_query_to_csv(cur, "SELECT * FROM kpi_customer_retention;", exports_dir / "kpi_customer_retention.csv")
            export_query_to_csv(cur, "SELECT * FROM kpi_customer_clv;", exports_dir / "kpi_customer_clv.csv")
        else:
            print(f"Warning: {metrics_sql_path} not found; skipped KPI views and exports.")

        print(f"Exported CSVs to {exports_dir}")


if __name__ == "__main__":
    main()
=======
import csv
import os
from pathlib import Path

import kagglehub
import openpyxl
import psycopg
from dotenv import load_dotenv


def load_config() -> dict:
    load_dotenv()
    dataset = os.getenv("KAGGLE_DATASET", "lakshmi25npathi/online-retail-dataset").strip()
    if not dataset:
        raise ValueError("Missing KAGGLE_DATASET in environment or .env")

    pg_dsn = os.getenv("DATABASE_URL", "").strip()
    if not pg_dsn:
        pg_dsn = (
            f"host={os.getenv('PGHOST', 'localhost').strip()} "
            f"port={os.getenv('PGPORT', '5432').strip()} "
            f"dbname={os.getenv('PGDATABASE', 'analytics_assessment').strip()} "
            f"user={os.getenv('PGUSER', 'adi').strip()} "
            f"password={os.getenv('PGPASSWORD', '').strip()}"
        )

    return {
        "kaggle_dataset": dataset,
        "pg_dsn": pg_dsn,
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


def load_rows_as_text(data_file: Path) -> tuple[list[str], list[list[str]]]:
    if data_file.suffix.lower() == ".xlsx":
        wb = openpyxl.load_workbook(data_file, read_only=True, data_only=True)
        ws = wb.active
        row_iter = ws.iter_rows(values_only=True)
        header_raw = next(row_iter, None)
        if not header_raw:
            raise ValueError(f"Empty spreadsheet: {data_file}")
        headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(header_raw)]
        rows = [
            ["" if v is None else str(v) for v in r]
            for r in row_iter
            if any(v is not None and str(v).strip() != "" for v in r)
        ]
        wb.close()
        return headers, rows

    with data_file.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header_raw = next(reader, None)
        if not header_raw:
            raise ValueError(f"Empty CSV file: {data_file}")
        headers = [h.strip() for h in header_raw]
        rows = [r for r in reader if any(cell.strip() != "" for cell in r)]
        return headers, rows


def export_query_to_csv(cur: psycopg.Cursor, query: str, out_path: Path) -> None:
    cur.execute(query)
    col_names = [desc[0] for desc in cur.description]
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(col_names)
        for row in cur:
            writer.writerow(row)


def main() -> None:
    cfg = load_config()
    exports_dir = Path(cfg["exports_dir"])
    exports_dir.mkdir(parents=True, exist_ok=True)

    print(f"Downloading dataset via kagglehub: {cfg['kaggle_dataset']}")
    download_path = kagglehub.dataset_download(cfg["kaggle_dataset"])
    data_file = resolve_data_file(download_path)
    print(f"Using source file: {data_file}")

    headers, rows = load_rows_as_text(data_file)
    quoted_cols = ", ".join(f'"{c.replace(chr(34), chr(34)*2)}" TEXT' for c in headers)
    insert_cols = ", ".join(f'"{c.replace(chr(34), chr(34)*2)}"' for c in headers)
    placeholders = ", ".join(["%s"] * len(headers))

    with psycopg.connect(cfg["pg_dsn"]) as conn, conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS raw_transactions CASCADE;")
        cur.execute(f"CREATE TABLE raw_transactions ({quoted_cols});")

        if rows:
            cur.executemany(
                f"INSERT INTO raw_transactions ({insert_cols}) VALUES ({placeholders});",
                rows,
            )

        cur.execute("SELECT COUNT(*) FROM raw_transactions;")
        total_rows = cur.fetchone()[0]
        print("Columns:", headers)
        print(f"Raw row count: {total_rows:,}")

        needed = {"Invoice", "Quantity", "Price", "Customer ID"}
        if needed.issubset(set(headers)):
            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE TRIM("Invoice") LIKE 'C%%') AS cancellation_rows,
                    COUNT(*) FILTER (
                        WHERE "Quantity" IS NULL
                           OR TRIM("Quantity") = ''
                           OR TRIM("Quantity") !~ '^-?[0-9]+(\\.[0-9]+)?$'
                           OR CAST(TRIM("Quantity") AS DOUBLE PRECISION) <= 0
                    ) AS non_positive_or_bad_qty,
                    COUNT(*) FILTER (
                        WHERE "Price" IS NULL
                           OR TRIM("Price") = ''
                           OR TRIM("Price") !~ '^-?[0-9]+(\\.[0-9]+)?$'
                           OR CAST(TRIM("Price") AS DOUBLE PRECISION) <= 0
                    ) AS non_positive_or_bad_price,
                    COUNT(*) FILTER (
                        WHERE "Customer ID" IS NULL OR TRIM("Customer ID") = ''
                    ) AS missing_customer_id
                FROM raw_transactions;
                """
            )
            audit = cur.fetchone()
            print(
                "Audit summary -> "
                f"C-cancellations: {audit[0]:,}, "
                f"non-positive/bad Qty: {audit[1]:,}, "
                f"non-positive/bad Price: {audit[2]:,}, "
                f"missing Customer ID: {audit[3]:,}"
            )

        parsed_cte = """
        WITH parsed AS (
            SELECT
                TRIM("Invoice") AS invoice_no,
                TRIM("StockCode") AS stock_code,
                NULLIF(TRIM("Description"), '') AS description,
                CASE
                    WHEN TRIM("Quantity") ~ '^-?[0-9]+$' THEN CAST(TRIM("Quantity") AS BIGINT)
                    WHEN TRIM("Quantity") ~ '^-?[0-9]+\\.[0-9]+$' THEN CAST(CAST(TRIM("Quantity") AS DOUBLE PRECISION) AS BIGINT)
                    ELSE NULL
                END AS quantity,
                CASE
                    WHEN TRIM("InvoiceDate") ~ '^[0-9]+(\\.[0-9]+)?$'
                        THEN TIMESTAMP '1899-12-30' + (CAST(TRIM("InvoiceDate") AS DOUBLE PRECISION) * INTERVAL '1 day')
                    WHEN TRIM("InvoiceDate") ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}'
                        THEN TO_TIMESTAMP(SUBSTRING(TRIM("InvoiceDate") FROM 1 FOR 19), 'YYYY-MM-DD HH24:MI:SS')
                    WHEN TRIM("InvoiceDate") ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}$'
                        THEN TO_TIMESTAMP(TRIM("InvoiceDate"), 'YYYY-MM-DD HH24:MI')
                    WHEN TRIM("InvoiceDate") ~ '^[0-9]{1,2}/[0-9]{1,2}/[0-9]{4} [0-9]{1,2}:[0-9]{2}'
                        THEN TO_TIMESTAMP(TRIM("InvoiceDate"), 'MM/DD/YYYY HH24:MI')
                    ELSE NULL
                END AS invoice_timestamp,
                CASE
                    WHEN TRIM("Price") ~ '^-?[0-9]+(\\.[0-9]+)?$' THEN CAST(TRIM("Price") AS NUMERIC(14, 4))
                    ELSE NULL
                END AS unit_price,
                NULLIF(TRIM("Customer ID"), '') AS customer_id,
                NULLIF(TRIM("Country"), '') AS country
            FROM raw_transactions
        )
        """

        cur.execute("DROP TABLE IF EXISTS clean_sales CASCADE;")
        cur.execute(
            f"""
            CREATE TABLE clean_sales AS
            {parsed_cte}
            SELECT
                invoice_no,
                stock_code,
                description,
                quantity,
                invoice_timestamp,
                unit_price,
                (quantity::NUMERIC * unit_price)::NUMERIC(14, 2) AS line_total,
                customer_id,
                country
            FROM parsed
            WHERE invoice_no NOT LIKE 'C%%'
              AND quantity > 0
              AND unit_price > 0
              AND invoice_timestamp IS NOT NULL;
            """
        )

        cur.execute("DROP TABLE IF EXISTS cancellations CASCADE;")
        cur.execute(
            f"""
            CREATE TABLE cancellations AS
            {parsed_cte}
            SELECT
                invoice_no,
                stock_code,
                description,
                quantity,
                invoice_timestamp,
                unit_price,
                (quantity::NUMERIC * unit_price)::NUMERIC(14, 2) AS line_total,
                customer_id,
                country
            FROM parsed
            WHERE invoice_no LIKE 'C%%';
            """
        )

        cur.execute("SELECT COUNT(*) FROM clean_sales;")
        clean_rows = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM cancellations;")
        cancel_rows = cur.fetchone()[0]
        print(f"Clean sales row count: {clean_rows:,} | Cancellations row count: {cancel_rows:,}")

        export_query_to_csv(cur, "SELECT * FROM clean_sales;", exports_dir / "clean_sales.csv")
        export_query_to_csv(cur, "SELECT * FROM cancellations;", exports_dir / "cancellations.csv")

        metrics_sql_path = Path(__file__).resolve().parent / "metrics_definitions.sql"
        if metrics_sql_path.exists():
            cur.execute(metrics_sql_path.read_text(encoding="utf-8"))
            cur.execute("SELECT * FROM kpi_overview;")
            overview = cur.fetchone()
            print(
                "KPI overview -> "
                f"revenue: {overview[0]:,.2f}, "
                f"orders: {overview[1]:,}, "
                f"units: {overview[2]:,}, "
                f"AOV: {overview[3]:,.2f}, "
                f"known-customer revenue: {overview[4]:,.2f}, "
                f"unique customers: {overview[6]:,}"
            )

            export_query_to_csv(cur, "SELECT * FROM kpi_monthly_revenue;", exports_dir / "kpi_monthly_revenue.csv")
            export_query_to_csv(cur, "SELECT * FROM kpi_top_products;", exports_dir / "kpi_top_products.csv")
            export_query_to_csv(cur, "SELECT * FROM kpi_top_countries;", exports_dir / "kpi_top_countries.csv")
            export_query_to_csv(cur, "SELECT * FROM kpi_customer_retention;", exports_dir / "kpi_customer_retention.csv")
            export_query_to_csv(cur, "SELECT * FROM kpi_customer_clv;", exports_dir / "kpi_customer_clv.csv")
        else:
            print(f"Warning: {metrics_sql_path} not found; skipped KPI views and exports.")

        print(f"Exported CSVs to {exports_dir}")


if __name__ == "__main__":
    main()
>>>>>>> 6033cfe (Fix ruff import order and migrate pipeline to PostgreSQL)
