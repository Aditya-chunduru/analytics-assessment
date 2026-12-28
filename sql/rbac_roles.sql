-- =============================================================================
-- Least-Privilege RBAC Roles for analytics-assessment (database: analytics)
-- Run as postgres superuser with runtime password variables:
--   sudo -u postgres psql -d analytics \
--     -v analyst_password="'YOUR_ANALYST_PW'" \
--     -v bi_password="'YOUR_BI_PW'" \
--     -f sql/rbac_roles.sql
-- =============================================================================

-- 1. Create read-only roles (idempotent; retail_pipeline already owns objects)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'analyst_readonly') THEN
        EXECUTE format(
            'CREATE ROLE analyst_readonly LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE',
            :'analyst_password'
        );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_service') THEN
        EXECUTE format(
            'CREATE ROLE bi_service LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE',
            :'bi_password'
        );
    END IF;
END
$$;

-- 2. Lock down default PUBLIC privileges on schema public
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO retail_pipeline, analyst_readonly, bi_service;
GRANT CREATE ON SCHEMA public TO retail_pipeline;

-- 3. analyst_readonly: SELECT strictly on clean_sales and the 6 KPI views
REVOKE ALL ON TABLE raw_transactions, cancellations FROM analyst_readonly;
GRANT SELECT ON TABLE clean_sales TO analyst_readonly;
GRANT SELECT ON
    kpi_overview,
    kpi_monthly_revenue,
    kpi_top_products,
    kpi_top_countries,
    kpi_customer_retention,
    kpi_customer_clv
TO analyst_readonly;

-- 4. bi_service: SELECT strictly on the 6 KPI views (no base table access)
REVOKE ALL ON TABLE raw_transactions, clean_sales, cancellations FROM bi_service;
GRANT SELECT ON
    kpi_overview,
    kpi_monthly_revenue,
    kpi_top_products,
    kpi_top_countries,
    kpi_customer_retention,
    kpi_customer_clv
TO bi_service;
