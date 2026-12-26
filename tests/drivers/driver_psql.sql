-- tests/drivers/driver_psql.sql
-- CI driver test for `psql` (run against live `ysbased serve`).
\set ON_ERROR_STOP on
DROP TABLE IF EXISTS drv_psql;
CREATE TABLE drv_psql (id INT8 PRIMARY KEY, name TEXT NOT NULL, score INT4) MODE CACHE;
INSERT INTO drv_psql (id, name, score) VALUES (1, 'Alice', 100), (2, 'Bob', 200);
SELECT id, name, score FROM drv_psql ORDER BY id;
SELECT COUNT(*), SUM(score) FROM drv_psql;
SELECT tablename FROM pg_catalog.pg_tables;
DROP TABLE drv_psql;
