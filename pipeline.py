import csv
import os
import subprocess  # >>> NEW
import time  # >>> NEW
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import kagglehub
import openpyxl
import psycopg
from dotenv import load_dotenv


def load_config() -> dict[str, str]:
    load_dotenv()
    dataset = os.getenv("KAGGLE_DATASET", "lakshmi25npathi/online-retail-dataset").strip()
    if not dataset:
        raise ValueError("Missing KAGGLE_DATASET in environment or .env")

    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        host = os.getenv("PGHOST", "localhost").strip()
        port = os.getenv("PGPORT", "5432").strip()
        dbname = os.getenv("PGDATABASE", "analytics").strip()
        user = os.getenv("PGUSER", "postgres").strip()
        password = os.getenv("PGPASSWORD", "").strip()
        database_url = f"postgresql://{user}:{password}@{host}:{port}/{dbname}"

    return {
        "kaggle_dataset": dataset,
        "database_url": database_url,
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


def _normalize_cell(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    text = str(value).strip()
    return text if text else None


def iter_source_rows(data_file: Path) -> tuple[list[str], list[list[str | None]]]:
    if data_file.suffix.lower() == ".csv":
        with data_file.open("r", encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.reader(f)
            raw_headers = next(reader, [])
            headers = [h.strip() for h in raw_headers]
            rows = [
                [_normalize_cell(cell) if idx < len(row) else None for idx in range(len(headers))]
                for row in reader
                for cell in [row]
            ]
            return headers, rows

    wb = openpyxl.load_workbook(data_file, read_only=True, data_only=True)
    try:
        ws = wb.active
        if ws is None:
            raise ValueError(f"No active worksheet found in {data_file}")
        iterator = ws.iter_rows(values_only=True)
        raw_headers = next(iterator, ())
        headers = [str(h).strip() if h is not None else "" for h in raw_headers]
        rows = [
            [_normalize_cell(row[idx]) if idx < len(row) else None for idx in range(len(headers))]
            for row in iterator
        ]
        return headers, rows
    finally:
        wb.close()


def _parse_timestamp(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        serial = float(raw)
        if 1 <= serial <= 200000:
            return datetime(1899, 12, 30) + timedelta(days=serial)
    except ValueError:
        pass

    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%m/%d/%Y %H:%M",
        "%d/%m/%Y %H:%M",
        "%Y-%m-%d",
    )
    for fmt in formats:
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _parse_int(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


def _parse_float(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def export_query_to_csv(cur: psycopg.Cursor[Any], query: str, dest: Path) -> None:
    cur.execute(query)
    columns = [desc.name for desc in cur.description or []]
    rows = cur.fetchall()
    with dest.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        writer.writerows(rows)


# >>> NEW: Helper functions for deployment-scoped observability
def get_commit_sha() -> str:
    """Read GITHUB_SHA in CI, falling back to local git rev-parse."""
    sha = os.getenv("GITHUB_SHA")
    if sha:
        return sha[:12]
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short=12", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


def start_pipeline_run(
    conn: psycopg.Connection[Any],
    trigger_source: str = "local",
) -> tuple[int, float]:
    """Ensure pipeline_runs exists and record the start of a run."""
    commit_sha = get_commit_sha()
    environment = os.getenv("PIPELINE_ENV", "ubuntu-server-lts")
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pipeline_runs (
                run_id            BIGSERIAL PRIMARY KEY,
                commit_sha        TEXT        NOT NULL,
                environment       TEXT        NOT NULL DEFAULT 'ubuntu-server-lts',
                trigger_source    TEXT        NOT NULL DEFAULT 'local',
                status            TEXT        NOT NULL CHECK (status IN ('running', 'success', 'failed', 'rolled_back')),
                rollback_status   TEXT        NOT NULL DEFAULT 'none' CHECK (rollback_status IN ('none', 'triggered', 'succeeded', 'failed')),
                started_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                finished_at       TIMESTAMPTZ,
                duration_ms       INTEGER     CHECK (duration_ms IS NULL OR duration_ms >= 0),
                rows_ingested     INTEGER     CHECK (rows_ingested IS NULL OR rows_ingested >= 0),
                rows_clean        INTEGER     CHECK (rows_clean IS NULL OR rows_clean >= 0),
                rows_quarantined  INTEGER     CHECK (rows_quarantined IS NULL OR rows_quarantined >= 0),
                error_message     TEXT
            );
            """
        )
        cur.execute(
            """
            INSERT INTO pipeline_runs (commit_sha, environment, trigger_source, status)
            VALUES (%s, %s, %s, 'running')
            RETURNING run_id;
            """,
            (commit_sha, environment, trigger_source),
        )
        run_id = cur.fetchone()[0]
    conn.commit()
    return run_id, time.perf_counter()


def finish_pipeline_run(
    conn: psycopg.Connection[Any],
    run_id: int,
    start_perf: float,
    status: str,
    rows_ingested: int | None = None,
    rows_clean: int | None = None,
    rows_quarantined: int | None = None,
    rollback_status: str = "none",
    error_message: str | None = None,
) -> None:
    """Update the pipeline_runs row with final status, duration, and row counts."""
    duration_ms = int((time.perf_counter() - start_perf) * 1000)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE pipeline_runs
            SET status = %s,
                rollback_status = %s,
                finished_at = NOW(),
                duration_ms = %s,
                rows_ingested = %s,
                rows_clean = %s,
                rows_quarantined = %s,
                error_message = %s
            WHERE run_id = %s;
            """,
            (
                status,
                rollback_status,
                duration_ms,
                rows_ingested,
                rows_clean,
                rows_quarantined,
                error_message[:1000] if error_message else None,
                run_id,
            ),
        )
    conn.commit()
# <<< END NEW


def main() -> None:
    cfg = load_config()
    exports_dir = Path(cfg["exports_dir"])
    exports_dir.mkdir(parents=True, exist_ok=True)

    print(f"Downloading dataset via kagglehub: {cfg['kaggle_dataset']}")
    download_path = kagglehub.dataset_download(cfg["kaggle_dataset"])
    data_file = resolve_data_file(download_path)
    print(f"Using source file: {data_file}")

    headers, rows = iter_source_rows(data_file)
    col_idx = {name: idx for idx, name in enumerate(headers)}
    print("Columns:", headers)
    print(f"Raw row count: {len(rows):,}")

    # >>> NEW: Capture trigger source and raw row count before opening DB transaction
    trigger = os.getenv("PIPELINE_TRIGGER", "local")
    rows_ingested = len(rows)
    # <<< END NEW

    with psycopg.connect(cfg["database_url"]) as conn:
        # >>> NEW: Record run start and wrap execution in try/except
        run_id, start_perf = start_pipeline_run(conn, trigger_source=trigger)

        try:
        # <<< END NEW
            with conn.cursor() as cur:
                cur.execute("DROP TABLE IF EXISTS raw_transactions CASCADE;")
                cur.execute(
                    """
                    CREATE TABLE raw_transactions (
                        invoice_no TEXT,
                        stock_code TEXT,
                        description TEXT,
                        quantity BIGINT,
                        invoice_timestamp TIMESTAMP,
                        unit_price NUMERIC(12, 4),
                        customer_id TEXT,
                        country TEXT
                    );
                    """
                )

                def get_val(row: list[str | None], key: str) -> str | None:
                    idx = col_idx.get(key)
                    if idx is None or idx >= len(row):
                        return None
                    return row[idx]

                c_cancellations = 0
                bad_qty = 0
                bad_price = 0
                missing_customer = 0
                insert_rows: list[tuple[Any, ...]] = []

                for row in rows:
                    inv = get_val(row, "Invoice")
                    stock = get_val(row, "StockCode")
                    desc = get_val(row, "Description")
                    qty_raw = get_val(row, "Quantity")
                    ts_raw = get_val(row, "InvoiceDate")
                    price_raw = get_val(row, "Price")
                    cust = get_val(row, "Customer ID")
                    country = get_val(row, "Country")

                    if inv and inv.startswith("C"):
                        c_cancellations += 1
                    qty = _parse_int(qty_raw)
                    if qty is None or qty <= 0:
                        bad_qty += 1
                    price = _parse_float(price_raw)
                    if price is None or price <= 0:
                        bad_price += 1
                    if not cust:
                        missing_customer += 1

                    insert_rows.append(
                        (
                            inv,
                            stock,
                            desc,
                            qty,
                            _parse_timestamp(ts_raw),
                            price,
                            cust,
                            country,
                        )
                    )

                print(
                    "Audit summary -> "
                    f"C-cancellations: {c_cancellations:,}, "
                    f"non-positive/bad Qty: {bad_qty:,}, "
                    f"non-positive/bad Price: {bad_price:,}, "
                    f"missing Customer ID: {missing_customer:,}"
                )

                cur.executemany(
                    """
                    INSERT INTO raw_transactions (
                        invoice_no, stock_code, description, quantity,
                        invoice_timestamp, unit_price, customer_id, country
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                    """,
                    insert_rows,
                )

                cur.execute("DROP TABLE IF EXISTS clean_sales CASCADE;")
                cur.execute(
                    """
                    CREATE TABLE clean_sales (
                        invoice_no TEXT NOT NULL CHECK (invoice_no NOT LIKE 'C%%'),
                        stock_code TEXT,
                        description TEXT,
                        quantity BIGINT NOT NULL CHECK (quantity > 0),
                        invoice_timestamp TIMESTAMP NOT NULL,
                        unit_price NUMERIC(12, 4) NOT NULL CHECK (unit_price > 0),
                        line_total NUMERIC(14, 4) NOT NULL CHECK (line_total > 0),
                        customer_id TEXT,
                        country TEXT
                    );
                    """
                )
                cur.execute(
                    """
                    INSERT INTO clean_sales (
                        invoice_no,
                        stock_code,
                        description,
                        quantity,
                        invoice_timestamp,
                        unit_price,
                        line_total,
                        customer_id,
                        country
                    )
                    SELECT
                        invoice_no,
                        stock_code,
                        description,
                        quantity,
                        invoice_timestamp,
                        unit_price,
                        (quantity::NUMERIC * unit_price)::NUMERIC(14, 4) AS line_total,
                        customer_id,
                        country
                    FROM raw_transactions
                    WHERE invoice_no IS NOT NULL
                      AND invoice_no NOT LIKE 'C%%'
                      AND quantity > 0
                      AND unit_price > 0
                      AND invoice_timestamp IS NOT NULL;
                    """
                )

                cur.execute("DROP TABLE IF EXISTS cancellations CASCADE;")
                cur.execute(
                    """
                    CREATE TABLE cancellations (
                        invoice_no TEXT NOT NULL CHECK (invoice_no LIKE 'C%%'),
                        stock_code TEXT,
                        description TEXT,
                        quantity BIGINT,
                        invoice_timestamp TIMESTAMP,
                        unit_price NUMERIC(12, 4),
                        line_total NUMERIC(14, 4),
                        customer_id TEXT,
                        country TEXT
                    );
                    """
                )
                cur.execute(
                    """
                    INSERT INTO cancellations (
                        invoice_no,
                        stock_code,
                        description,
                        quantity,
                        invoice_timestamp,
                        unit_price,
                        line_total,
                        customer_id,
                        country
                    )
                    SELECT
                        invoice_no,
                        stock_code,
                        description,
                        quantity,
                        invoice_timestamp,
                        unit_price,
                        (quantity::NUMERIC * unit_price)::NUMERIC(14, 4) AS line_total,
                        customer_id,
                        country
                    FROM raw_transactions
                    WHERE invoice_no LIKE 'C%%';
                    """
                )

                cur.execute("SELECT COUNT(*) FROM clean_sales;")
                clean_rows = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM cancellations;")
                cancel_rows = cur.fetchone()[0]
                print(
                    f"Clean sales row count: {clean_rows:,} | "
                    f"Cancellations row count: {cancel_rows:,}"
                )

                export_query_to_csv(cur, "SELECT * FROM clean_sales;", exports_dir / "clean_sales.csv")
                export_query_to_csv(cur, "SELECT * FROM cancellations;", exports_dir / "cancellations.csv")

                metrics_sql_path = Path(__file__).resolve().parent / "metrics_definitions.sql"
                if metrics_sql_path.exists():
                    cur.execute(metrics_sql_path.read_text(encoding="utf-8"))
                    cur.execute("SELECT * FROM kpi_overview;")
                    overview = cur.fetchone()
                    if overview:
                        print(
                            "KPI overview -> "
                            f"revenue: {overview[0]:,.2f}, "
                            f"orders: {overview[1]:,}, "
                            f"units: {overview[2]:,}, "
                            f"AOV: {overview[3]:,.2f}, "
                            f"known-customer revenue: {overview[4]:,.2f}, "
                            f"unique customers: {overview[6]:,}"
                        )

                    export_query_to_csv(
                        cur, "SELECT * FROM kpi_monthly_revenue;", exports_dir / "kpi_monthly_revenue.csv"
                    )
                    export_query_to_csv(
                        cur, "SELECT * FROM kpi_top_products;", exports_dir / "kpi_top_products.csv"
                    )
                    export_query_to_csv(
                        cur, "SELECT * FROM kpi_top_countries;", exports_dir / "kpi_top_countries.csv"
                    )
                    export_query_to_csv(
                        cur, "SELECT * FROM kpi_customer_retention;", exports_dir / "kpi_customer_retention.csv"
                    )
                    export_query_to_csv(
                        cur, "SELECT * FROM kpi_customer_clv;", exports_dir / "kpi_customer_clv.csv"
                    )
                else:
                    print(f"Warning: {metrics_sql_path} not found; skipped KPI views and exports.")

            conn.commit()

            # >>> NEW: Log successful run metrics or rollback and log failure
            rows_quarantined = rows_ingested - clean_rows
            finish_pipeline_run(
                conn,
                run_id=run_id,
                start_perf=start_perf,
                status="success",
                rows_ingested=rows_ingested,
                rows_clean=clean_rows,
                rows_quarantined=rows_quarantined,
            )
            print(f"Recorded successful run_id={run_id} in pipeline_runs.")
        except Exception as exc:
            conn.rollback()
            finish_pipeline_run(
                conn,
                run_id=run_id,
                start_perf=start_perf,
                status="failed",
                rows_ingested=rows_ingested,
                error_message=str(exc),
            )
            raise
        # <<< END NEW

    print(f"Exported CSVs to {exports_dir}")


if __name__ == "__main__":
    main()
