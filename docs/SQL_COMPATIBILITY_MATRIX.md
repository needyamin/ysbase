# YSBASE v1.0 SQL Compatibility Matrix

This document defines the exact SQL v1.0 surface supported by `ysbased serve` (`pgwire v3`), deterministic `SQLSTATE` error codes for unsupported syntax, and the 6-driver verification matrix.

## 1. Protocol & Framing
- PostgreSQL wire protocol **v3** (`0x00030000`)
- Strict **`1 MiB` (`1,048,576` B) frame cap** validated before payload allocation (`SQLSTATE 08P01`)
- `SSLRequest` (`'N'` when no `--tls-cert`, `'S'` with real TLS 1.3 upgrade via `"tls1.3"` when `--tls-cert` is supplied; non-loopback plaintext fails closed with `SQLSTATE 28000`)
- `CancelRequest` (`pid` + `secret_key` cooperative statement cancel → `SQLSTATE 57014`)
- Simple Query (`'Q'`, multi-statement)
- Extended Query (`'P'` Parse w/ FastPath compilation, `'B'` Bind, `'D'` Describe, `'E'` Execute, `'C'` Close, `'H'` Flush, `'S'` Sync)
- `COPY ... FROM STDIN` / `COPY ... TO STDOUT` (text TSV format)

## 2. Supported SQL Subset (v1.0)
| Category | Supported |
| :--- | :--- |
| **DDL** | `CREATE / ALTER / DROP TABLE`, `CREATE [UNIQUE] INDEX`, `DROP INDEX`, `CREATE [OR REPLACE] VIEW`, `DROP VIEW`, `MODE STRICT\|TURBO\|CACHE`, `TTL <n> [ms\|s\|m\|h\|d]` |
| **DML** | `SELECT [DISTINCT]`, `INSERT ... VALUES ... [ON CONFLICT DO NOTHING\|UPDATE] [RETURNING]`, `UPDATE ... [RETURNING]`, `DELETE ... [RETURNING]` |
| **Relational** | `INNER JOIN`, `LEFT [OUTER] JOIN`, `CROSS JOIN`, `GROUP BY`, `HAVING`, `COUNT/SUM/AVG/MIN/MAX`, `ORDER BY [ASC\|DESC]`, `LIMIT/OFFSET`, non-recursive `WITH` CTEs, `UNION [ALL]`, `IN/EXISTS`/scalar/derived subqueries, `CASE WHEN`, `EXPLAIN` |
| **Transactions** | `BEGIN [ISOLATION LEVEL READ COMMITTED\|REPEATABLE READ]`, `COMMIT`, `ROLLBACK`, `SET [LOCAL]`, `SHOW` |
| **Types** | `bool`, `int2`, `int4`, `int8`, `float8`, `numeric`, `text`, `varchar`, `bytea`, `date`, `time`, `timestamp`, `timestamptz`, `uuid` (`uuidv7()`), `jsonb`, `int8[]`/`text[]` |
| **Constraints** | `PRIMARY KEY`, `UNIQUE`, `FOREIGN KEY ... REFERENCES`, `CHECK (...)`, `NOT NULL`, `DEFAULT` |
| **Introspection** | `pg_catalog.{pg_tables,pg_class,pg_namespace,pg_attribute,pg_type,pg_index,pg_database}`, `information_schema.{tables,columns,views}`, `ys_{tables,columns,indexes,views}` |
| **Budgets** | `statement_timeout`, `lock_timeout`, `work_mem` (`ArenaSlice`-accounted, checked per 64-row batch) |

## 3. Explicitly Unsupported (Deterministic `SQLSTATE 0A000`)
| Construct | SQLSTATE |
| :--- | :--- |
| `CREATE EXTENSION` (`PostGIS`, `pgvector`, `Timescale`) | `0A000` |
| `CREATE FUNCTION` / `CREATE PROCEDURE` / `PL/pgSQL` | `0A000` |
| `CREATE TRIGGER` | `0A000` |
| `WITH RECURSIVE` | `0A000` |
| Window functions (`OVER (...)`) | `0A000` |
| `tsvector` / `to_tsvector()` / full-text search | `0A000` |

## 4. 6-Driver Matrix (`tests/drivers/` — **6/6 PASS live**)
| Driver | Test Script | Status | Notes |
| :--- | :--- | :--- | :--- |
| **Spid3r `db.matrix`** | `tests/drivers/driver_spid3r_db.matrix` | **PASS** | Live loopback `pg_connect` / `db_open` |
| **`psycopg` (Python)** | `tests/drivers/driver_pgwire_py.py` | **PASS** | Live `psycopg` (binary param decoding + `Describe('P')` `'T'`) + raw `pgwire v3` over TLS 1.3 (`Simple`, `Extended`, `COPY`, `CancelRequest`, `1 MiB` cap, `0A000`) |
| **`node-postgres` (`pg`)** | `tests/drivers/driver_node_pg.js` | **PASS** | Live `pg` package (`build/drv_cache/node`) |
| **`psql`** | `tests/drivers/driver_psql.sql` | **PASS** | Live `postgres:16-alpine` `psql` over TLS 1.3 (`sslmode=require`) |
| **`pgx` v5 (Go)** | `tests/drivers/driver_pgx.go` | **PASS** | Live `golang:1.23-alpine` `pgx/v5` over TLS 1.3 (`sslmode=require`, inferred `$1..$N` param count) |
| **PostgreSQL JDBC 42.7.5** | `tests/drivers/DriverJdbc.java` | **PASS** | Live `eclipse-temurin:21-jdk-alpine` JDBC over TLS 1.3 (`sslmode=require`, `PreparedStatement`) |

Run via: `python tools/run_driver_matrix.py`
