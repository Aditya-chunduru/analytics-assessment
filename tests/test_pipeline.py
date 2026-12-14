import duckdb


def test_cancellation_isolation_and_left_join():
    con = duckdb.connect(":memory:")

    con.execute("""
        CREATE TABLE customers (customer_id INT);
        INSERT INTO customers VALUES (101), (102);

        CREATE TABLE months (month_start DATE);
        INSERT INTO months VALUES ('2026-01-01'), ('2026-02-01');

        CREATE TABLE raw_invoices (
            invoice_no VARCHAR,
            customer_id INT,
            invoice_date DATE,
            amount DECIMAL(10, 2)
        );
        INSERT INTO raw_invoices VALUES
            ('536365', 101, '2026-01-15', 150.00),
            ('C536366', 101, '2026-01-20', -50.00);
    """)

    # Isolate C-prefixed cancellation invoices
    con.execute("""
        CREATE VIEW clean_sales AS
        SELECT * FROM raw_invoices
        WHERE invoice_no NOT LIKE 'C%';
    """)

    # Preserve zero-spend customer-months via LEFT JOIN
    rows = con.execute("""
        SELECT
            c.customer_id,
            m.month_start,
            COALESCE(SUM(s.amount), 0) AS monthly_revenue
        FROM customers c
        CROSS JOIN months m
        LEFT JOIN clean_sales s
            ON c.customer_id = s.customer_id
            AND DATE_TRUNC('month', s.invoice_date) = m.month_start
        GROUP BY 1, 2
        ORDER BY 1, 2;
    """).fetchall()

    # 2 customers x 2 months = 4 rows preserved; C-prefixed row excluded
    assert len(rows) == 4
    assert rows[0][2] == 150.00  # Customer 101 Jan (cancellation excluded)
    assert rows[1][2] == 0.00    # Customer 101 Feb (zero spend)
    assert rows[2][2] == 0.00    # Customer 102 Jan (zero spend)
    assert rows[3][2] == 0.00    # Customer 102 Feb (zero spend)
