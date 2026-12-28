-- DuckDB zero-ETL analytical attachment to YSBASE via pgwire v3
INSTALL postgres;
LOAD postgres;
ATTACH 'host=ysbase-prod port=5432 dbname=ysbase user=ys_readonly' AS ysbase (TYPE POSTGRES, READ_ONLY);
SELECT count(*) FROM ysbase.public.citizens;
