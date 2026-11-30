\set ON_ERROR_STOP on
\getenv reader_password BANK_BI_READER_PASSWORD

CREATE ROLE bank_reader LOGIN PASSWORD :'reader_password';
ALTER ROLE bank_reader SET default_transaction_read_only = on;
CREATE SCHEMA bi;
CREATE TABLE bi.balances (
    period text NOT NULL,
    metric text NOT NULL,
    currency text NOT NULL,
    amount_rub_m bigint NOT NULL,
    PRIMARY KEY (period, metric, currency)
);
\copy bi.balances (period, metric, currency, amount_rub_m) FROM '/demo/balances.csv' WITH (FORMAT csv, HEADER true)

CREATE VIEW bi.asset_trend AS
    SELECT period AS label, SUM(amount_rub_m) AS value
    FROM bi.balances WHERE metric = 'assets' GROUP BY period;

CREATE VIEW bi.asset_comparison AS
    SELECT label, value FROM bi.asset_trend WHERE label IN ('2026-01', '2026-06');

CREATE VIEW bi.asset_structure AS
    SELECT currency AS label, SUM(amount_rub_m) AS value FROM bi.balances
    WHERE metric = 'assets' AND period = '2026-06' GROUP BY currency;

GRANT USAGE ON SCHEMA bi TO bank_reader;
GRANT SELECT ON bi.asset_trend, bi.asset_comparison, bi.asset_structure TO bank_reader;
