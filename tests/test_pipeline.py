import sqlite3
from decimal import Decimal



def test_cancellation_isolation_and_left_join():
    conn = sqlite3.connect(":memory:")
    try:
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE customers (customer_id INT);
            INSERT INTO customers VALUES (101), (102);

            CREATE TABLE months (month_start TEXT);
            INSERT INTO months VALUES ('2026-01-01'), ('2026-02-01');

            CREATE TABLE raw_invoices (
                invoice_no TEXT,
                customer_id INT,
                invoice_date TEXT,
                amount NUMERIC
            );
            INSERT INTO raw_invoices VALUES
                ('536365', 101, '2026-01-15', 150.00),
                ('C536366', 101, '2026-01-20', -50.00);

            CREATE VIEW clean_sales AS
            SELECT * FROM raw_invoices
            WHERE invoice_no NOT LIKE 'C%';
            """
        )

        rows = cur.execute(
            """
            SELECT
                c.customer_id,
                m.month_start,
                COALESCE(SUM(s.amount), 0) AS monthly_revenue
            FROM customers c
            CROSS JOIN months m
            LEFT JOIN clean_sales s
                ON c.customer_id = s.customer_id
                AND strftime('%Y-%m-01', s.invoice_date) = m.month_start
            GROUP BY c.customer_id, m.month_start
            ORDER BY c.customer_id, m.month_start;
            """
        ).fetchall()

        # 2 customers x 2 months = 4 rows preserved; C-prefixed row excluded
        assert len(rows) == 4
        assert Decimal(str(rows[0][2])) == Decimal("150.00")
        assert Decimal(str(rows[1][2])) == Decimal("0.00")
        assert Decimal(str(rows[2][2])) == Decimal("0.00")
        assert Decimal(str(rows[3][2])) == Decimal("0.00")
    finally:
        conn.close()
