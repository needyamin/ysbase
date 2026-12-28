# M4-T6 — Migration, Logical Replication/CDC and 8-ORM Ecosystem Matrix

**Task:** `pg_dump`/`pg_restore`-compatible export/import (or a documented native
equivalent), logical replication/CDC, and an 8-ORM/tool matrix (Hibernate,
Prisma, SQLAlchemy, Django, TypeORM, GORM, Dapper, Sequelize).

**Status:** DONE — 27 Dec 2026.
All claims below are `[VERIFIED]` unless marked `[MEASURED]` or `[NON-CLAIM]`.
No commit or push was made.

## 1. Native dump / restore (documented native equivalent of pg_dump / pg_restore)

YSBASE ships a plain-SQL logical dump format (`-- YSBASE dump v1`) with a
checksum manifest. It is a **native equivalent** of `pg_dump --format=plain`
(not the PostgreSQL custom/archive format, no TOC, no `pg_restore` binary).

| Piece | File | What it does |
| :--- | :--- | :--- |
| Wire client | `tools/ysbase_pgwire.py` | Raw pgwire v3 text-protocol client (no third-party deps) so server text representations stay verbatim |
| Dumper | `tools/ysbase_dump.py` | Reads `ys_ddl`, `pg_tables`, `ys_partitions`, `ys_columns`; emits header, `BEGIN;`, table DDL, function DDL, batched INSERTs (generated columns excluded), index/view/trigger DDL, `COMMIT;`; writes a manifest JSON (`format`, per-table `rows`/`columns`/`checksum`, `total_rows`, `ddl`, `out`, `sha256`) |
| Restorer | `tools/ysbase_restore.py` | Quote/dollar-quote/comment-aware statement splitter; executes via `PgConn`; prints `RESTORE_OK statements=N` or `RESTORE_FAIL statement=idx code=...` |
| DDL registry | `src/catalog/catalog.matrix` (`_ddl`, `ys_ddl`) | `parse_sql` keeps `raw_sql` for `CREATE/ALTER TABLE`, `CREATE VIEW/INDEX/FUNCTION/TRIGGER`; catalog stores `(obj_type, obj_name, seq, ddl)` and exposes `ys_ddl`; drops remove entries; `ALTER TABLE ... RENAME TO` rewrites dependent object DDL (`ddl_rewrite_ident`, quote-aware) |

The dump file is written with `newline="\n"` so embedded newlines inside string
literals survive both YSBASE restore and `psql -f` from a Linux container.

### Evidence (tools/gates/ecosystem_gate.py → docs/benchmarks/results/sql/m4_t6_ecosystem.json)

- Fixture: `cust` (ALTERs, FK, CHECK, GENERATED `total`), `orders`, `audit`,
  `docs MODE COLUMN` (jsonb / array / bytea / float), partitioned `sales` with
  children, view `big_orders`, functions `double_it` / `audit_fn`, trigger
  `trg_cust`.
- Dump A: `DUMP_OK tables=5 rows=13 ddl_tables=7 ddl_indexes=1 ddl_views=1
  ddl_functions=2 ddl_triggers=1`, sha256 `db49767d…cbe7`.
- Restore B (YSBASE restorer): `RESTORE_OK statements=21`.
- Dump A → restore B → dump B: **all 5 tables checksum-equal**, dump text
  normalized-equal, 6 probe queries equal, trigger fires after restore.
- **PostgreSQL 16.16 `psql` restore**: the same dump restored into a TLS-enabled
  `ysbased serve` by `psql -v ON_ERROR_STOP=1 -f` (postgres:16-alpine) with
  **checksums equal for every table** (earlier CRLF-in-literal discrepancy
  fixed by LF-only dump output).

## 2. Logical replication / CDC

- DDL: `CREATE PUBLICATION name FOR TABLE t1, t2 [WITH (...)]` /
  `CREATE PUBLICATION name FOR ALL TABLES`, `DROP PUBLICATION [IF EXISTS] name`
  (dup → 42710, missing table → 42P01, missing publication → 42704).
- Catalog: `_pubs`, `_cdc_log`, `_cdc_lsn`; `cdc_append`, `cdc_changes(pub, since_lsn)`,
  `cdc_published(table)`, `cdc_max_lsn()`.
- Capture: INSERT/UPDATE/DELETE on published tables emit `I`/`U`/`D` records
  with old/new row maps (ON CONFLICT update included). Records are buffered in
  the session (`cdc_pending`) and appended at `COMMIT`; `ROLLBACK` discards
  them; `ROLLBACK TO SAVEPOINT` trims them.
- Read API: table function `ys_cdc_changes(publication[, since_lsn])` returning
  `lsn, op, tbl, old_row, new_row` ordered by `lsn`; unknown publication → 42704.
- Applier: `tools/ysbase_cdc_apply.py --source h:p --target h:p --publication pub
  [--since N] [--checkpoint file] [--follow]`; builds INSERT/UPDATE/DELETE from
  `ys_columns` (pk, `is_generated`, `data_type`), writes a checkpoint JSON,
  prints `CDC_APPLY_OK changes=N last_lsn=L`.

### Evidence (ecosystem JSON, `cdc_replication`)

- Phase 1: 11 changes → `CDC_APPLY_OK changes=11 last_lsn=11`; target rows equal
  (accounts 4, ledger 3); unpublished table not replicated; rolled-back
  transaction absent.
- Phase 2 (resume from checkpoint): `CDC_APPLY_OK changes=0 last_lsn=11`.
- Phase 3 (incremental): `CDC_APPLY_OK changes=3 last_lsn=14`; rows equal;
  checkpoint lsn 14.

## 3. 8-ORM / tool matrix (live against `ysbased serve`)

Runner: `tools/run_orm_matrix.py` (one server per run: TLS on `0.0.0.0` +
loopback plaintext; host ORMs use `postgresql://` loopback, container ORMs use
`sslmode=require` via `host.docker.internal`). Every ORM executes the same
7-step scenario: schema creation by the tool's own DDL path, INSERT 3 rows,
filtered+ordered SELECT, aggregate SUM, primary-key lookup, UPDATE row 1,
transaction INSERT + ROLLBACK (row absent), DELETE row 2.

| # | ORM / tool | Version | Stack | Transport | Schema creation | Result |
| :- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | SQLAlchemy | 2.1.10 | Python / psycopg 3 | loopback plaintext | `Base.metadata.create_all` | PASS |
| 2 | Django ORM | 6.1.4 | Python / psycopg 3 | loopback plaintext | `schema_editor` | PASS |
| 3 | Prisma Client | 6.19.0 | Node.js | loopback plaintext | `prisma db push` | PASS |
| 4 | TypeORM | 1.1.4 | Node.js / pg | loopback plaintext | `synchronize` | PASS |
| 5 | Sequelize | 6.x | Node.js / pg | loopback plaintext | `sync({force:true})` | PASS |
| 6 | GORM v2 | v1.25.12 | Go / pgx v5 | TLS | `AutoMigrate` | PASS |
| 7 | Hibernate ORM | 6.x | Java 21 / pgjdbc | TLS | `hbm2ddl` create | PASS |
| 8 | Dapper 2 | 2.x + Npgsql 8 | .NET 9 | TLS | explicit DDL | PASS |

**Result: 8/8 PASS** (`docs/benchmarks/results/sql/m4_t6_orm_matrix.json`,
`ORM_MATRIX_OK`). Prisma runs `db push` twice idempotently and restores a
schema after other ORMs created tables on the same server.

### Compatibility surface added for the ecosystem (all live-tested by the matrix)

- **pgwire:** type-aware Bind decoding (bool/int2/int4/int8/float8, binary
  arrays, binary `numeric` for pgx `float64`→`decimal`), binary result format
  (format code 1) with matching RowDescription format codes, `Describe`
  portal/statement format handling, RowDescription for `RETURNING`, no
  RowDescription on Execute after Describe, ParameterDescription and Bind
  decoding from inferred OIDs (ANY arrays, IN lists, comparisons, LIMIT/OFFSET,
  INSERT/UPDATE columns, subquery/CTE recursion), comment/quote-aware `$N`
  scanning, empty / comment-only statements → `EmptyQueryResponse` (pgx
  `Conn.Ping` sends `-- ping`).
- **Parser/executor:** simple `CASE expr WHEN ...`, `TRUNCATE`, `SAVEPOINT` /
  `RELEASE` / `ROLLBACK TO`, `SET TIME ZONE` / `set_config` / `current_schema()`
  / `current_database()`, `BEGIN [ISOLATION LEVEL ...]` / `START TRANSACTION`,
  `SHOW TRANSACTION ISOLATION LEVEL`, `DEALLOCATE`/`DISCARD` no-ops, bitwise
  `&`/`|`, 3-part column references, quoted alias case preservation,
  SELECT-list set-returning functions (`unnest`, `generate_subscripts`, lockstep
  rows, 0-based subscripts for `pg_index` vector columns), `array_agg`
  aggregate, qualified ORDER BY columns in aggregate queries, aggregate
  detection inside function calls (`COALESCE(SUM(x), 0)`), `coalesce` result
  OID inference, PostgreSQL `int2vector` text form (`"1 2"`) as array input.
- **Catalog:** full `pg_class` (incl. index relations `relkind='i'`),
  `pg_attribute`, `pg_type`, `pg_index` (PK/unique/explicit indexes with stable
  synthetic OIDs, `indkey`/`indclass`/`indoption`), `pg_constraint` (`conindid`
  for PK/unique), `pg_opclass`, `pg_am` (+gin), `pg_language`, `pg_range`,
  extended `information_schema.columns`; `format_type`, `pg_get_expr`,
  `pg_get_constraintdef`, `pg_get_indexdef`, `pg_indexdef` from catalog,
  `pg_table_is_visible` family; `name` type (OID 19) for identifier columns.

## 4. Tests and CI

- `tests/test_sql_ecosystem.matrix` → `SQL_M4_T6_TESTS_OK`: DDL registry (`ys_ddl`),
  publications, CDC via executor (I/U/D, LSN order, publication filter,
  transactional COMMIT/ROLLBACK, `ys_cdc_changes`), generated-column
  introspection, plus ORM-surface checks (`array_agg`, simple `CASE`,
  lockstep `unnest`/`generate_subscripts`, 0-based `pg_index` subscripts,
  `pg_class` index rows, `pg_get_indexdef`, `pg_opclass`, empty-statement
  `parse_sql("-- ping") == null`).
- `tests/test_sql_parser_surface.matrix` updated: simple `CASE` now parses
  (was `ERR_SYNTAX`); an invalid `CASE` (missing `THEN`) remains `42601`.
- Full CI gate `docs/benchmarks/ci/2026-12-27-m4-t6/`: **8/8 PASS** —
  platform_boundary 0 violations, engine_build, **28/28 AOT suites**,
  fuzz_smoke, harness_smoke, static_gate PASS (complexity ceiling 200, max 198
  after extracting `query_system_table` view branches and `execute_stmt`
  helpers), coverage src **59.90%** / core **79.98%** (storage 70.65%, txn
  69.08%, sql 83.99%, crypto 87.92%, repl 81.15%, backup 93.86%), driver
  matrix 7/7 PASS.

## 5. Documented limits / gaps (honest scope)

- Dump/restore is a **native plain-SQL equivalent**, not the PostgreSQL custom
  archive format; no `pg_restore`, no TOC/parallel restore, no sequences,
  ownership, comments, GRANTs or tablespace clauses; manifest checksums are
  YSBASE's own per-table checksum.
- CDC is **logical capture inside the engine + polling applier**
  (`ys_cdc_changes` / `--follow`), not the PostgreSQL streaming replication
  protocol (no walsender, no replication slots); publications are table-level
  only (no row filters / column lists); the change log is in-memory and
  unbounded until the catalog is restarted.
- ORM matrix is one representative CRUD + DDL + transaction-rollback scenario
  per tool (7 steps), not full ORM feature parity (no migrations history, no
  connection pools, no advanced types per ORM); Dapper uses explicit DDL
  because it is a micro-ORM; Hibernate logs an auto-commit warning; Prisma is
  exercised over loopback plaintext with `sslmode=disable` in the test URL.
- Extended protocol relies on Parse-time column/OID inference; statements whose
  output types cannot be inferred fall back to `text` in RowDescription.
