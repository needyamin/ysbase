<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/ysbase-logo-dark.svg">
    <img alt="YSBASE — Memory-First Hybrid SQL Engine" src="assets/ysbase-logo.svg" width="440">
  </picture>
</p>

<p align="center">
  A memory-first hybrid relational database engine built in <a href="https://github.com/needyamin/spid3r">Spid3r</a> &mdash; sub-millisecond hot lookups, shard-per-core MVCC, and durable group-commit storage.
</p>

> **Claim labels (baseline 26 Dec 2026):** `[VERIFIED]` = reproduced locally from this repo (15/15 AOT suites, 92-file boundary lint, 7-check driver matrix); `[MEASURED]` = on-host benchmark with published configuration (embedded rows are in-process and not like-for-like against networked peers); `[TARGET]` / `[OPEN]` = not yet achieved; `[NON-CLAIM]` = explicitly not claimed (ISO certification, FIPS 140-3, official TPC results). Evidence: [masterplan.html](masterplan.html) · [baseline manifest](docs/baseline/v0.1.0-baseline.md) · [PHASE7 report](docs/benchmarks/embedded_oltp.md) · [harness v2 report](docs/benchmarks/harness_report.md) · [CI gate report](docs/benchmarks/ci/20261226-local/ci_gate_report.md).

---

## About YSBASE

YSBASE puts hot cache tables, atomic counters, and ACID relational tables behind one engine — replacing separate Redis and PostgreSQL stacks for workloads that need both speed and consistency. It compiles to a standalone native binary with zero third-party C dependencies on desktop hosts today, with a clean platform boundary ready for YamOS (`x86_64-unknown-yamos`).

- **[VERIFIED] Zero-GC hot tier:** Flat typed columns (`list<int>`, `list<float>`, packed null bitsets) paired with ping-pong off-heap `IoBuf`/`ArenaSlice` varlen slabs. *(tests: `test_memtier_and_indexes`, `test_robin_hood`)*
- **[VERIFIED] Fast indexes:** Open-addressed Robin-Hood hash index (`O(1)` PK/unique lookups, backward-shift delete) and composite slot-based B+Tree (`ASC`/`DESC` range scans). *(tests: `test_robin_hood`, `test_sql_engine`)*
- **[VERIFIED] Per-table durability modes:** Designed for `STRICT` (sync WAL, RPO 0), `TURBO` (group-async flush), and `CACHE` (RAM + hierarchical TTL wheel + bounded LRU eviction) in one schema. *(tests: `test_storage_durability`; ADR-002)*
- **[VERIFIED] Shard-per-core MVCC:** `u64 commit_seq` snapshots (`READ COMMITTED` / `REPEATABLE READ`), dead-version reclamation, lock-free atomic counters, and a deadlock-free 2PC coordinator using canonical shard-lock ordering. *(tests: `test_mvcc_and_shards`)*
- **[VERIFIED] YSBASE Studio Console desktop Console:** Built-in zero-CDN SQL workbench, schema/data browser, visual table designer, Security Center, and live Monitor (light/dark/system themes) over `pgwire v3` — available as both a standalone web server (`ysbase-console.exe`) and a single-file desktop app (`ysbase-console-desktop.exe` using `window.spid3r.invoke` IPC). *(documented E2E: `tools/e2e/console_e2e.py`)*
- **[VERIFIED] Strict portability boundary:** Every OS, file, network, TLS, poller, clock, and CSPRNG call lives inside `src/platform/`, enforced by CI lint. *(92 files scanned, 0 violations on 26 Dec 2026)*

---

## Quick Start

Requires **Spid3r v1.7.5+**. *(If `spid3r` on your `PATH` is older, invoke the v1.7.5 binary directly, e.g. `..\spid3r\target\release\spid3r.exe`.)*

### Build & Run

```powershell
# Build database server & Console
spid3r build src/main.matrix --release -o build/ysbased.exe
spid3r build src/console/main.matrix --release -o build/ysbase-console.exe

# Optional native desktop Console wrapper (single-file bundle via spid3r-gui)
spid3r gui src/console/desktop.matrix --dry-run
spid3r bundle src/console/desktop.matrix --target desktop --single-file --stub <spid3r-gui.exe> -o build/ysbase-console-desktop.exe

# Run
.\build\ysbased.exe version
.\build\ysbased.exe status
.\build\ysbased.exe serve --listen 127.0.0.1:5432
.\build\ysbase-console.exe --listen 127.0.0.1:8080 --db 127.0.0.1:5432
.\build\ysbase-console-desktop.exe   # connects to 127.0.0.1:5432 via desktop IPC
```

Default dev Console accounts (role-mapped, owner/superuser logins blocked; default passwords match usernames): `admin`/`admin` (`ys_admin`), `editor`/`editor` (`ys_editor`), `analyst`/`analyst` (`ys_readonly`). Override passwords via `--admin-pass` / `--editor-pass` / `--analyst-pass` or `YSBASE_CONSOLE_*_PASS`. Non-loopback binds require `--tls-cert <pkcs12_path>`.

### Verify & Test

```powershell
# Enforce src/platform/ OS isolation boundary
python tools/check_platform_boundary.py --self-test
python tools/check_platform_boundary.py

# Validate project overlay config
spid3r config validate

# Run test suites across tree, vm, and AOT
spid3r run --engine tree tests/test_memtier_and_indexes.matrix
spid3r run --engine vm tests/test_memtier_and_indexes.matrix
spid3r build tests/test_memtier_and_indexes.matrix --release -o build/test_memtier_and_indexes.exe
.\build\test_memtier_and_indexes.exe
```

Run the remaining suites (`tests/test_platform_host.matrix`, `tests/test_robin_hood.matrix`, `tests/test_mvcc_and_shards.matrix`) the same way.

### Benchmarks & Soak

```powershell
spid3r build benchmarks/soak_50m_ops.matrix --release -o build/soak_50m_ops.exe
python tools/reliability/soak_50m_runner.py
```

### M0 Harness v2, CI Gates & Baseline

```powershell
# Full local CI gates: boundary lint, from-source AOT engine build, 15/15 suites,
# fuzz smoke, harness smoke, 7-check driver matrix (requires Docker for drivers)
python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/local

# Benchmark harness v2: 5 runs, median/min/max, RSS/CPU/IO capture, HdrHistogram
# + coordinated-omission correction, raw JSON artifacts + Markdown report
spid3r build --release benchmarks/embedded_oltp.matrix -o build/embedded_oltp.exe
spid3r build --release benchmarks/co_latency.matrix -o build/co_latency.exe
python benchmarks/harness.py --suite all --runs 5

# Baseline manifest (writes docs/baseline/<tag>.{json,md}; does not commit or tag)
python tools/freeze_baseline.py --tag v0.1.0-baseline
```

M0 status: **complete (9/9 tasks, gate M0-G1 passed)**. Harness v2 reproduces all 7 PHASE7 embedded rows under the owner-approved amended criterion: CPU-bound rows are pinned to logical CPU 0 and must show no >15% median regression with the PHASE7 baseline inside the run envelope (5 rows pass: +0.4%, −0.9%, +13.0%, +7.9%, +2.2%); fsync-bound rows pass the PHASE7-calibrated fsync model because host raw fsync toggles 1.16↔2.9 ms (`STRICT_B1` 2.87 ms/op inside probe range, `STRICT_B64` +1.8% vs predicted). Earlier slow-mode attempts are preserved as `attempt1..5_*` in `docs/benchmarks/results/embedded/`. See [harness_report.md](docs/benchmarks/harness_report.md) and [masterplan.html](masterplan.html#phases).

### M1 Quality System & Standards Evidence

```powershell
# Static analysis (spid3r check/lints, complexity, secrets, deps) -> docs/quality/STATIC_ANALYSIS.md
python tools/static_gate.py

# Core-module line coverage via native `spid3r run --engine vm --coverage` -> docs/quality/COVERAGE.md
python tools/coverage_report.py

# Release supply chain: SPDX 2.3 SBOM, SHA-256 sums, provenance, build/signing notes -> docs/release/
python tools/release_supply_chain.py

# Quality report: 9 ISO/IEC 25010:2023 characteristics + §4.2 gate matrix -> docs/quality/QUALITY_REPORT.md
python tools/quality_report.py
```

M1 status: **complete (8/8 tasks, gate M1-G1 PASS)**. Quality register, ISO/IEC/IEEE 29119 test plan + templates, ISO/IEC/IEEE 42010 architecture description, defect process, static gate (0 regular diagnostics; 227 strict-types advisory; max complexity 167; 0 secret findings; 0 third-party packages), coverage gate (core modules 62.31%, 6/6 gated modules PASS; `wire` excluded — Spid3r BUG-001), SPDX 2.3 SBOM + checksums + provenance + dev-key signature. 0 open P0/P1 defects. See [QUALITY_REPORT.md](docs/quality/QUALITY_REPORT.md) and [masterplan.html](masterplan.html#phases).

### M2 Networked pgwire Head-to-Head vs PostgreSQL 16 (partial)

```powershell
# Native same-client benchmark binary (simple / prepared / TPC-B-like rw)
spid3r build benchmarks/pgwire_read_client.matrix --release -o build/pgwire_read_client.exe
# Tier B1 read: simple vs prepared, C=1/16/64, 5 runs, loopback TCP -> pgwire_read.md
python benchmarks/pgwire_read.py --runs 5
# Durable TPC-B-like RW: YSBASE STRICT (--data-dir) vs PG16 fsync=on -> pgwire_rw.md
python benchmarks/pgwire_rw.py --runs 5
# COPY IN/OUT throughput (same native client, 200k rows) -> pgwire_copy.md
spid3r build benchmarks/pgwire_copy_client.matrix --release -o build/ci/pgwire_copy_client.exe
python benchmarks/pgwire_copy.py --runs 5 --rows 200000 --chunk-rows 2000
# M2-T1 poller multiplexer: worker-loop mode (--workers N) vs default threads -> mux_workers.md
python benchmarks/mux_workers.py --runs 3
# Driver matrix in both connection modes (default threads / --workers 4)
python tools/run_driver_matrix.py
python tools/run_driver_matrix.py --workers 4
```

M2 status: **partial (7/9 checked)** — buffered `WrStream` I/O (read/write buffers + reusable message-body buffer), simple-query literal-PK FastPath, admission fast path, shared-catalog `rwlock`, SQL WAL group commit, TLS cert rotation (no restart), 50 `pg_catalog`/`information_schema` views, atomic COPY IN with undo rollback + deterministic stray-message drop, streaming COPY OUT (O(batch) memory, ≤32 KiB CopyData frames), and the poller-based N-worker connection multiplexer (`--workers N`, `--mux-queue N`; default `--workers 0` = dedicated thread per connection) are implemented and verified. **M2-G1 GAP PUBLISHED:** prepared C=1 9,575.3 ops/s vs PG16 native pgbench ref 16,377 (0.58x) — no C=1 parity claim; C=16 prepared 121,232.1 (1.35x ref), C=64 174,490.3 (1.02x ref). **M2-G2:** durable RW C=16 771.8 tx/s / C=64 968.0 tx/s ≥ 529.8 baseline with 0 errors, but trails concurrent PG16 (1,619.8 / 1,751.6 tx/s) — full concurrent parity not claimed. **M2-T3 COPY gap published:** COPY IN 48,961.6 rows/s vs PG16 same-client 1,093,822.0 (0.04x), COPY OUT 230,079.6 rows/s vs 2,202,371.5 (0.10x). **M2-T1 mux trade-off:** mux bounds threads and adds tenant fairness/backpressure, but at C=16/C=64 prepared read it trails dedicated threads (16 workers 99.6k / 116.5k, 32 workers 105.5k / 114.4k vs default 123.7k / 214.7k ops/s) — opt-in, default unchanged. Open: mTLS/session resumption (Spid3r `OBS-002`). See [pgwire_read.md](docs/benchmarks/pgwire_read.md) · [pgwire_rw.md](docs/benchmarks/pgwire_rw.md) · [pgwire_copy.md](docs/benchmarks/pgwire_copy.md) · [mux_workers.md](docs/benchmarks/mux_workers.md) · [TLS_POLICY.md](docs/security/TLS_POLICY.md).

### M4 PostgreSQL-Class SQL, Analytics & Ecosystem Parity (in progress)

```sh
# M4-T1 SQL:2023 core expansion suite (windows, recursive CTE, MERGE, LATERAL, grouping sets, generated columns, ALTER TABLE)
spid3r run --engine vm tests/test_sql_core_pg.matrix
# M4-T2 procedural / trigger / updatable-view suite + PostgreSQL 16 differential
spid3r run tests/test_sql_procedures_triggers.matrix
spid3r run tests/test_sql_parser_surface.matrix
python tools/pg_diff/procedures_triggers.py
# M4-T3 JSON path / full-text search / arrays / ranges suite + PostgreSQL 16 differential
spid3r run tests/test_sql_json_fts_types.matrix
python tools/pg_diff/json_fts_types.py
# M4-T4 parallel / vectorized / hash join & aggregate spill suite + PostgreSQL 16 differential
spid3r run tests/test_sql_parallel_spill.matrix
python tools/pg_diff/parallel_spill.py
# M4-T5 columnar mode (MODE COLUMN) suite + PostgreSQL 16 differential + B5 benchmark
spid3r run tests/test_sql_columnar.matrix
python tools/pg_diff/columnar.py
spid3r build benchmarks/columnar_olap.matrix --release -o build/columnar_olap.exe && ./build/columnar_olap.exe
# M4-T6 migration / CDC / 8-ORM ecosystem matrix
spid3r run tests/test_sql_ecosystem.matrix
python tools/gates/ecosystem_gate.py      # dump -> restore -> dump (ysbase + psql) + CDC apply
python tools/run_orm_matrix.py           # 8 ORMs live against ysbased serve (TLS + loopback)
python tools/pg_diff/analytics_gate.py           # window/recursive/trigger/procedure corpus vs PostgreSQL 16.16
python tools/gates/sql_analytics_gate.py                # M4-G2 gate checker -> M4_G2_GATE_OK
```

M4 status: **complete (10/10 checked)** — **m4-t1 DONE** `[VERIFIED]`: window functions (`ROW_NUMBER/RANK/DENSE_RANK/SUM/COUNT/AVG/MIN/MAX/LAG/LEAD/FIRST_VALUE/LAST_VALUE/NTH_VALUE` over `PARTITION BY`/`ORDER BY`/`ROWS|RANGE` frames), `WITH RECURSIVE` (UNION dedup / UNION ALL, column aliases, deterministic bounds), `MERGE` (matched update/delete, not-matched insert, `21000` double-match guard), `LATERAL` subqueries, `GROUPING SETS/ROLLUP/CUBE` + `GROUPING()`, `RIGHT`/`FULL OUTER JOIN` + `USING` + comma joins, `GENERATED ALWAYS AS (...) STORED` columns, wider `ALTER TABLE` (ADD COLUMN with constraints/defaults, RENAME COLUMN, ALTER COLUMN TYPE/SET/DROP NOT NULL/DEFAULT, ADD/DROP CONSTRAINT), `ORDER BY ... NULLS FIRST|LAST`. Evidence: `tests/test_sql_core_pg.matrix` (`SQL_M4_TESTS_OK`), CI 8/8 PASS (22/22 AOT suites, static PASS, coverage src 47.55% / core 62.28%, 7 driver checks), [SQL_COMPATIBILITY_MATRIX.md](docs/SQL_COMPATIBILITY_MATRIX.md). Documented `0A000` limits: window functions over GROUP BY, `GROUPS` frames, `RANGE` numeric-offset frames, `EXCLUDE`, `VIRTUAL` generated columns, composite PK/FK via ALTER. **m4-t2 DONE** `[VERIFIED]`: `CREATE [OR REPLACE] FUNCTION/PROCEDURE ... LANGUAGE spid3r AS $$ body $$` sandboxed interpreter (`LET/SET/IF/WHILE/RETURN/RAISE NOTICE|EXCEPTION` + DML, no OS/file/network), `CALL`, `DROP FUNCTION/PROCEDURE`; deterministic budgets (10,000 steps → `54001`, 5,000 ms → `57014`, recursion depth 16 → `54001`, query budget sampling); `BEFORE/AFTER/INSTEAD OF` row triggers + `BEFORE/AFTER ... FOR EACH STATEMENT` triggers (tables and views) with `NEW`/`OLD` rewriting, `RETURN NULL` veto, `WHEN`, firing order (creation order in M4-T2, corrected to alphabetical by trigger name in M4-G2); views with automatic DML and `WITH [LOCAL|CASCADED] CHECK OPTION` (`44000`), non-updatable → `55000`, INSTEAD OF row triggers; catalog introspection `pg_proc`, `pg_trigger`, `pg_tables.hastriggers`, `information_schema.routines`. Evidence: `tests/test_sql_procedures_triggers.matrix` (`SQL_M4_T2_TESTS_OK`, 195 assertions), PostgreSQL 16.16 differential **112/112 steps matched, 0 diverged** (`tools/pg_diff/procedures_triggers.py`, [m4_t2_pg16_diff.json](docs/benchmarks/results/sql/m4_t2_pg16_diff.json)), CI 8/8 PASS (24/24 AOT suites, static PASS, coverage src 49.72% / core 73.88% / sql 86.81%, 7 driver checks), [procedures_triggers.md](docs/benchmarks/procedures_triggers.md). Documented limits: sandboxed dialect (no `LANGUAGE plpgsql` → `0A000`), no function overloading, `MERGE`/`ON CONFLICT DO UPDATE` do not fire triggers, view auto-DML single-level only, statement atomicity on mid-statement trigger error was engine-wide at M4-T2 (fixed in M4-G2: every statement is atomic). **m4-t3 DONE** `[VERIFIED]`: JSON/JSONPath (`jsonb` canonical text, `-> ->> #> #>> @> <@ ? ?| ?& || - @@ @?`, `jsonb_path_query` in `FROM` + `_exists/_match/_first/_array`, filters/recursive/range steps, `jsonb_typeof/array_length/build_object/build_array/extract_path/to_jsonb`, table functions `jsonb_array_elements[_text]`, `jsonb_object_keys`), full-text search (`tsvector`/`tsquery` simple config with PG-identical text format, `to_tsvector`/`to_tsquery`/`plainto_tsquery`/`phraseto_tsquery`, `@@`, **GIN inverted index** `CREATE INDEX ... USING GIN (tsvector_col)` maintained on INSERT/UPDATE/DELETE and used for `col @@ const_tsquery`), 1-D arrays (`int[]`/`text[]`, `ARRAY[...]`, `@> <@ && ||`, subscripts, `ANY`/`ALL`, `unnest`, array functions), ranges (`int4range`/`int8range`/`numrange`, all comparison/position/union/intersection/difference operators, bound functions). Evidence: `tests/test_sql_json_fts_types.matrix` (`SQL_M4_T3_TESTS_OK`, 270 assertions), PostgreSQL 16.16 differential **144/144 steps matched, 0 diverged** (`tools/pg_diff/json_fts_types.py`, [m4_t3_pg16_diff.json](docs/benchmarks/results/sql/m4_t3_pg16_diff.json)), CI 8/8 PASS (25/25 AOT suites, static PASS, coverage src 52.29% / core 75.82% / sql 83.83%), [json_fts_types.md](docs/benchmarks/json_fts_types.md). Documented limits: value-shape operator dispatch, JSONB numeric normalisation, JSONPath lax subset, FTS simple config only (no stemming/ts_rank/weights), 1-D arrays only, no daterange/tsrange. **m4-t4 DONE** `[VERIFIED]`: vectorized columnar batch operators (`src/exec/batch.matrix`, 1024-row batches, vectorized conjunct filters + projection, batch scan fast path), hash join (equi keys from ON/USING, residual predicates, in-memory buckets preserving order, **grace spill to disk** with salted FNV-1a 16-way partitioning + recursive depth 2 + chunked-build skew fallback), hash aggregate (per-group states for count/sum/avg/min/max, AST rewrite for projections/HAVING, deterministic first-seen order, **group-key hash spill**, parallel partial aggregation), intra-query parallel workers (`spawn`; `max_parallel_workers_per_gather` default 2, cap 8, threshold 512 rows) for batch scan, in-memory hash-join probe and partial aggregation; `work_mem` now bounds hash operator state (spill instead of `53200`); deterministic cancellation (`57014`) at statement start, per batch, per 64/128 rows and in spill loops. Evidence: `tests/test_sql_parallel_spill.matrix` (`SQL_M4_T4_TESTS_OK`, 121 assertions), PostgreSQL 16.16 differential **79/79 steps matched, 0 diverged** (`tools/pg_diff/parallel_spill.py`, [m4_t4_pg16_diff.json](docs/benchmarks/results/sql/m4_t4_pg16_diff.json)), benchmark `benchmarks/parallel_spill.matrix` (parallel scan 27–36 ms vs serial 45–49 ms; parallel aggregate/join slower at 30k/3k rows; spill ~9–20x slower — reported honestly), CI 8/8 PASS (26/26 AOT suites, static PASS, coverage src 51.83% / core 75.82% / sql 83.83%), [parallel_spill.md](docs/benchmarks/parallel_spill.md). Documented limits: results still materialised in memory, spill single-threaded, spilled join order partition-dependent, canonical-string join keys, pure non-equi joins use nested loops, DISTINCT aggregates rejected 0A000, AVG float8 vs PG numeric. **m4-t5 DONE** `[VERIFIED]`: columnar table mode `MODE COLUMN` (`src/storage/columnar.matrix`): 1024-row compressed columnar segments (per-column plain/RLE encoding + deflate, ratio ~0.13), min/max + null zone maps with pruning, **late materialisation** (filter columns decoded first, projection columns only for surviving rows; verified counters), parallel segment scan, filter pushdown into single-table aggregate scans and JOIN sources, lazy segment rebuild after DML/ALTER (row store remains MVCC source of truth), TTL/PARTITION rejected `0A000`; benchmark tier B5 (derived TPC-H subset on synthetic data, **not an official TPC result**): Q6-derived columnar 186 ms vs row 1,010 ms (5.43x faster, 23/30 segments pruned, 720/30,000 rows materialised), Q3-derived 1.14x faster, Q1-derived 0.70x slower (honest — filter matches ~80% rows), compression 1,133,730 B → 149,804 B. Evidence: `tests/test_sql_columnar.matrix` (`SQL_M4_T5_TESTS_OK`, 107 assertions), PostgreSQL 16.16 differential **23/23 steps matched, 0 diverged** (`tools/pg_diff/columnar.py`, [m4_t5_pg16_diff.json](docs/benchmarks/results/sql/m4_t5_pg16_diff.json)), CI 8/8 PASS (27/27 AOT suites, static PASS, coverage src 51.75% / core 76.01% / sql 83.85% / storage 65.83%), [columnar_olap.md](docs/benchmarks/columnar_olap.md). Documented limits: derived in-memory segments with full lazy rebuild, plain/RLE+deflate encodings only, min/max/null zone maps only, aggregate/join scans decode all columns for surviving segments. **m4-t6 DONE** `[VERIFIED]`: migration and ecosystem — native plain-SQL dump/restore equivalent (`tools/ysbase_dump.py` + `tools/ysbase_restore.py` over raw pgwire `tools/ysbase_pgwire.py`; DDL registry `ys_ddl` with raw DDL capture, drop cleanup, quote-aware rename rewrite; checksum manifest; dump→restore→dump checksum & text equal; PostgreSQL 16.16 `psql` restore checksums equal), logical CDC (`CREATE/DROP PUBLICATION ... FOR TABLE | ALL TABLES`, INSERT/UPDATE/DELETE capture with old/new row maps, transactional session buffering at COMMIT/ROLLBACK/SAVEPOINT, `ys_cdc_changes(publication[, since_lsn])`, polling applier `tools/ysbase_cdc_apply.py` with checkpoint resume; 11 → 0 → 3 changes phases, rows equal, lsn 14), and the 8-ORM/tool matrix (`tools/run_orm_matrix.py` live against `ysbased serve`: SQLAlchemy 2.1.10 `create_all`, Django 6.1.4 `schema_editor`, Prisma Client 6.19.0 `db push`, TypeORM 1.1.4 `synchronize`, Sequelize 6 `sync`, GORM v2 `AutoMigrate` over TLS, Hibernate ORM 6 `hbm2ddl` over TLS, Dapper 2 + Npgsql 8 explicit DDL over TLS — **8/8 PASS**, 7 steps each). Evidence: `tests/test_sql_ecosystem.matrix` (`SQL_M4_T6_TESTS_OK`), `tools/gates/ecosystem_gate.py` (`M4_T6_ECOSYSTEM_OK`), [m4_t6_ecosystem.json](docs/benchmarks/results/sql/m4_t6_ecosystem.json), [m4_t6_orm_matrix.json](docs/benchmarks/results/sql/m4_t6_orm_matrix.json), CI 8/8 PASS (28/28 AOT suites, static PASS max complexity 198, coverage src 59.90% / core 79.98% / sql 83.99% / storage 70.65%), [ecosystem_migration.md](docs/benchmarks/ecosystem_migration.md). Documented limits: native plain-SQL dump (not the pg_dump custom archive format, no pg_restore/TOC, no sequences/ACL/comments), CDC is in-engine logical capture + polling applier (not the streaming replication protocol/walsender, no slots, table-level publications only, in-memory log), ORM matrix is one representative CRUD+DDL+rollback scenario per tool (Dapper uses explicit DDL), extended-protocol output types rely on Parse-time inference. **m4-t7 DONE** `[VERIFIED]`: extension strategy decided in [ADR-006](docs/adr/ADR-006-extension-strategy.md) — **no arbitrary native C extensions / dynamic module loading in v1.x** (`CREATE EXTENSION` → `0A000`), extension functionality is native built-in Spid3r modules. **Vector** (`src/sql/vector.matrix`, `src/index/vector.matrix`): `vector` type (YSBASE OID 16385, pgvector-compatible text format), `<->`/`<=>`/`<#>`/`<+>` distance operators, `vector_dims`/`vector_norm`/`l2_distance`/`cosine_distance`/`inner_product`/`l1_distance`, **IVFFlat** (`USING ivfflat ... WITH (lists = N)`, `ivfflat.probes`) and **HNSW** (`USING hnsw ... WITH (m = N, ef_construction = N)`, `hnsw.ef_search`) indexes over `vector_l2_ops`/`vector_cosine_ops`/`vector_ip_ops`/`vector_l1_ops`, kNN via `ORDER BY col <op> '[...]' LIMIT k`, DML maintenance, `pg_am`/`pg_indexes`/`pg_type` introspection. **Geospatial** (`src/sql/geo.matrix`): PostgreSQL-compatible `point`/`box` types (OIDs 600/603), `<->` Euclidean distance, `@>`/`<@` containment, `point(x,y)`, `box(point,point)`, `geodistance` WGS84 haversine metres; `geometry`/`geography` remain `0A000`. Evidence: `tests/test_sql_extensions.matrix` (`SQL_M4_T7_TESTS_OK`, 66 assertion statements), PostgreSQL 16.16 differential **25/25 steps matched, 0 diverged** (`tools/pg_diff/extensions.py`, [m4_t7_pg16_diff.json](docs/benchmarks/results/sql/m4_t7_pg16_diff.json)), CI 8/8 PASS (29/29 AOT suites, static PASS max complexity 200, coverage src 60.46% / core 80.05% / sql 83.81% / storage 70.65% / index 93.49%), [extensions.md](docs/benchmarks/extensions.md). Documented limits: vector indexes are in-memory (maintained on DML, rebuilt on recreate), kNN index path only for single-table `ORDER BY distance LIMIT k`, IVFFlat/HNSW approximate, no `vector(n)` dimension enforcement, geospatial is point/box + haversine only (no PostGIS/SRID/spatial index; `geodistance` uses `(lon, lat)` degrees), no pgvector binary/catalog identity. **m4-t8 DONE** `[VERIFIED]`: SQL logic/conformance corpus in sqllogictest style (`tests/sql_corpus/*.slt`, 19 feature areas, **459 cases**), runner `tools/sql_corpus_runner.py` + Spidr executor `tools/sql_logic_runner.matrix`, PostgreSQL 16.16 reference validator `tools/sql_corpus_pg_check.py` (**373/373 pg16-baseline expectations matched**; 86 YSBASE-native cases listed explicitly as `no_pg_baseline`), CI gate `sql_corpus` (9 gates total). Results: **457 pass, 2 explicit known diffs, 0 fail** — strict 99.56%, declared 100.00%, no skipped cases; known diffs (`tests/sql_corpus/known_diffs.json`): `CAST(float AS int)` truncation vs PG rounding (P3), unknown functions `0A000` vs PG `42883` (P3). Defects found by the corpus and fixed: case-sensitive `ILIKE`, `UNION` ignoring trailing `ORDER BY`/`LIMIT`/`OFFSET`, missing `INSERT ... SELECT`, correlated `EXISTS`/`IN`/scalar subqueries, `CREATE UNIQUE INDEX` not enforced on later DML, duplicate column names accepted in `CREATE TABLE` (now `42701`), `NULL IN`/`NOT IN` three-valued logic. Evidence: `docs/sql_corpus/REPORT.md` + `latest.json`, `docs/sql_corpus/pg16_validation.json`, CI 9/9 PASS `docs/benchmarks/ci/2026-12-27-m4-t8/` (29/29 AOT suites, static PASS max complexity 199, coverage src 60.32% / core 80.04% / sql 83.78%, sql_corpus gate PASS, 7 driver checks), [sql_logic_corpus.md](docs/benchmarks/sql_logic_corpus.md). Documented limits: corpus authored for the declared SQL:2023 subset (not the full SQLite sqllogictest suite); `INTERSECT`/`EXCEPT` outside subset (`42601`); `COUNT(DISTINCT ...)` `0A000`; unknown functions `0A000`; float→int cast truncates. **M4-G1 MET** `[VERIFIED]` (28 Dec 2026): declared SQL:2023-subset conformance corpus **457 pass / 2 explicit P3 known diffs / 0 fail** of 459 cases — strict **99.56%** (≥98%), declared 100.00%, 0 skipped, 0 known wrong-result P0/P1 defects, PostgreSQL 16.16 reference validation 373/373; **8/8 ORM matrix PASS** re-run on the final build (SQLAlchemy, Django, Prisma, TypeORM, Sequelize, GORM, Hibernate, Dapper); **dump/restore round-trip checksum-equal** (5/5 tables, dump text equal, probe queries equal, trigger restored, PG16 `psql` restore checksums equal). Gate checker `tools/gates/sql_conformance_gate.py` → `M4_G1_GATE_OK` (`docs/benchmarks/results/sql/m4_g1_gate.json`); CI 9/9 PASS `docs/benchmarks/ci/2026-12-28-m4-g1/`; [sql_conformance.md](docs/benchmarks/sql_conformance.md). **M4-G2 MET** `[VERIFIED]` (28 Dec 2026): window, recursive CTE, trigger and procedure workloads match PostgreSQL 16.16 on the differential corpus `tools/pg_diff/analytics_gate.py` — **198/198 steps matched, 0 diverged** (`window_workloads` 29, `recursive_cte_workloads` 28, `trigger_workloads` 87, `procedure_workloads` 54; [m4_g2_pg16_diff.json](docs/benchmarks/results/sql/m4_g2_pg16_diff.json)); 6 intentional P3 divergences documented in `tests/sql_known_divergences.json` (sandboxed procedural dialect, deterministic budgets, unsupported analytics `0A000` surface, no function overloading, SQLSTATE-only error comparison, permissive recursive CTE typing). Defects found and fixed: statement-level atomicity (mid-statement failure rolls back all row changes and CDC records of the statement in autocommit and explicit transactions), trigger firing order now alphabetical by trigger name (PostgreSQL 16 semantics), recursive CTE on the left side of a JOIN no longer corrupts the shared working-table column list, multi-arm recursive CTEs flattened and classified correctly. Evidence: `tests/test_sql_analytics_gate.matrix` (`SQL_M4_G2_TESTS_OK`), gate checker `tools/gates/sql_analytics_gate.py` → `M4_G2_GATE_OK` ([m4_g2_gate.json](docs/benchmarks/results/sql/m4_g2_gate.json)), CI 9/9 PASS `docs/benchmarks/ci/2026-12-28-m4-g2/` (30/30 AOT suites, static PASS max complexity 199, coverage src 60.41% / core 80.04% / sql 83.78% / storage 70.65% / txn 69.08%, sql_corpus gate PASS, 7 driver checks), [sql_analytics.md](docs/benchmarks/sql_analytics.md). M4 complete (10/10 checked).

### M5 Stability, Durability & Chaos Proof (in progress)

```sh
# M5-T1 deterministic simulation harness (virtual clock/disk, faults, seeded scheduler, replay)
python tools/reliability/sim_runner.py                # -> M5_T1_SIM_OK (crash sweep, fault matrix, txn, repl, replay)
python tools/gates/sim_gate.py                # -> M5_T1_GATE_OK
spid3r build tests/test_sim_deterministic.matrix --release -o build/ci/test_sim_deterministic.exe && build/ci/test_sim_deterministic.exe  # -> M5_T1_TESTS_OK
# M5-T2 Jepsen/Elle verification (linearizability, RC/RR anomalies, failover histories)
python tools/reliability/jepsen_runner.py                 # -> M5_T2_JEPSEN_OK (66 archived histories, 13 negative controls)
python tools/gates/jepsen_gate.py                # -> M5_T2_GATE_OK
spid3r build tests/test_jepsen_elle.matrix --release -o build/ci/test_jepsen_elle.exe && build/ci/test_jepsen_elle.exe  # -> M5_T2_TESTS_OK
# M5-T3 chaos matrix (kill -9 steps/storm, disk faults, TCP partition/asymmetric delay, clock skew, memory pressure)
python tools/reliability/chaos_runner.py                 # -> M5_T3_CHAOS_OK (66 rows, 7 groups, 32 real kill -9 kills)
python tools/gates/chaos_gate.py                # -> M5_T3_GATE_OK
spid3r build tests/test_chaos_faults.matrix --release -o build/ci/test_chaos_faults.exe && build/ci/test_chaos_faults.exe  # -> M5_T3_TESTS_OK
# M5-T4 soak ladder (2x peak open-loop, automated gates; smoke = 240 s harness check, ladder rungs are literal 24h/72h/7d/30d)
python tools/reliability/soak_runner.py calibrate     # -> M5_T4_CALIBRATION_OK (peak P, offered 2xP)
python tools/reliability/soak_runner.py rung --stage smoke  # -> M5_T4_SMOKE_PASS
python tools/reliability/soak_runner.py rung --stage 24h    # ladder rung (86400 s); then 72h / 7d / 30d
python tools/gates/soak_gate.py                # -> M5_T4_LADDER_PENDING now; M5_T4_GATE_OK only when all 4 rungs pass
spid3r build tests/test_soak_stability.matrix --release -o build/ci/test_soak_stability.exe && build/ci/test_soak_stability.exe  # -> M5_T4_TESTS_OK
```

M5 status: **in progress (3 / 9 checked)** — **m5-t1 DONE** `[VERIFIED]`: deterministic simulation harness — `src/platform/sim.matrix` (virtual clock with I/O delay, skew, slow fsync; virtual disk with live vs stable buffers, pending-write log, power/kill crash modes; programmable faults: crash_at, eio, read_eio, enospc, enospc_cap, short_write, torn_write, bitrot, slow_fsync) routed through `src/platform/mod.matrix`; seeded RNG `src/sim/rng.matrix` + scheduler `src/sim/sched.matrix`; scenarios `src/sim/harness.matrix` (storage, fault, 2PC txn bank, replication failover) with replayable FNV-1a trace/snapshot digests; evidence `tools/reliability/sim_runner.py` → `docs/benchmarks/results/reliability/m5_t1_sim.json` (crash sweep **194/194** (re-run after M5-T3 engine fixes; was 196/196 before the WAL-retention fix removed a no-op delete op), fault matrix **16/16**, txn **12/12** with 600/600 conservation, repl **5/5** zero split-brain/RPO 0, replay **8/8**, 17 determinism checks), AOT `tests/test_sim_deterministic.matrix` (`M5_T1_TESTS_OK`), gate `tools/gates/sim_gate.py` (`M5_T1_GATE_OK`), CI 9/9 PASS `docs/benchmarks/ci/2026-12-28-m5-t1/` (31/31 AOT suites, static PASS max complexity 199, coverage 31/31 src 61.49% / core 80.17%), report [deterministic_sim.md](docs/benchmarks/deterministic_sim.md). Defects found and fixed by the simulator: non-atomic initial MANIFEST creation (`manifest.matrix`), WAL read I/O error treated as torn tail and truncating committed records (`wal.matrix`, `engine.matrix`), SQL WAL fail-open on read error (`sql_wal.matrix`); plus 2PC shard locking was a silent no-op because Spid3r releases mutex guards at function/block scope exit (`shard.matrix`, `coordinator.matrix`; Spid3r OBS-003 logged in `spid3r/bugs.html`). **m5-t2 DONE** `[VERIFIED]`: Jepsen-style linearizability + Elle-style RC/RR verification — `src/sim/history.matrix` (logical-clock history model), `src/sim/lin.matrix` (Wing–Gong/Lowe backtracking search for register write/read/cas and list append/read), `src/sim/elle.matrix` (wr/rw/rt/ww dependency edges from every observed read version; G0/G1a/G1b/G1c/G-single/G2-item/non-repeatable; ok/si_ok/serializable_ok), `src/sim/jepsen.matrix` (reg_single durable + restart, reg_cas, list_single 2PC, elle_single RC/RR, reg_repl/list_repl durable sync-standby failover with witness fencing, elle_repl replicated MVCC failover); evidence `tools/reliability/jepsen_runner.py` → `docs/benchmarks/results/reliability/m5_t2_jepsen.json`: **66/66 histories pass** (38 linearizability, 28 Elle; 9/9 groups), 66/66 re-runs byte-identical, 66/66 archived histories sha256-verified under `docs/benchmarks/results/reliability/histories/`, 13/13 negative controls; RC core anomalies 0 (G2-item 203, G-single 26, non-repeatable 23 allowed), RR all classes 0; 26 replicated failover histories — split-brain writes 0, RPO lost 0, fencing + epoch 2 everywhere, promote RTO 26–50 ms virtual clock; AOT `tests/test_jepsen_elle.matrix` (`M5_T2_TESTS_OK`), gate `tools/gates/jepsen_gate.py` (`M5_T2_GATE_OK`), CI 9/9 PASS `docs/benchmarks/ci/2026-12-28-m5-t2/` (32/32 AOT suites, coverage 32/32 src 63.13% / core 80.17%), report [jepsen_elle.md](docs/benchmarks/jepsen_elle.md). **m5-t3 DONE** `[VERIFIED]`: chaos matrix with expected outcome per fault — `src/sim/chaos.matrix` (wal_put, engine_cp, engine_read, lease_skew, memctrl), `tools/reliability/chaos_driver.matrix`, `tools/reliability/chaos_worker.matrix` (real-process step-marked commit/WAL/checkpoint/compact sequence, WAL/checkpoint/compact storm, fresh-process recovery, SQL work_mem OOM), `tools/reliability/chaos_net_worker.matrix` + TCP proxy; evidence `tools/reliability/chaos_runner.py` → `docs/benchmarks/results/reliability/m5_t3_chaos.json`: **66/66 rows, 7/7 groups** — disk faults 26/26 (ENOSPC/EIO/short write/torn page/bit rot/read EIO/slow fsync/disk cap), **32 real kill -9 kills** (14 step boundaries + 18 storm rounds, 0 lost acked rows, replay 1–6 ms), TCP partition failover (in-doubt put refused at 1504 ms ACK timeout, fence 57P03, promote epoch 2 real RTO 7 ms, stale primary refused, RPO 0, split-brain 0), asymmetric delay +119/+121 ms, clock-skew lease, memory pressure (memctrl; SQL work_mem 53200 rollback + retry in-process and over pgwire). Two engine defects fixed: newest-MANIFEST-slot bit rot lost the last checkpoint's rows (checkpoint now keeps the previous WAL for the alternate slot and retires only older WALs), `dir_fsync` errors now propagated by `checkpoint`/`manifest_write`. M5-T1 evidence refreshed (crash sweep 194/194; gate derives expected count from report). AOT `tests/test_chaos_faults.matrix` (`M5_T3_TESTS_OK`), gate `tools/gates/chaos_gate.py` (`M5_T3_GATE_OK`), CI 9/9 PASS `docs/benchmarks/ci/2026-12-28-m5-t3/` (33/33 AOT suites, coverage 33/33 src 63.63% / core 80.34%), report [chaos_matrix.md](docs/benchmarks/chaos_matrix.md). **m5-t4 PARTIAL** `[MEASURED]` harness / calibration / smoke, `[TARGET]` ladder rungs pending — **GAP PUBLISHED**: `src/ops/soak.matrix` (SoakHist two-level latency histogram, open-loop slot pacing with shed accounting, `soak_eval_gates`, `soak_ladder_status`, `SoakEnv` declared mix 80% durable STRICT put / 19% verified get / 1% SQL FORCE-RLS SELECT + time-based checkpoint + compact + fresh-reopen verify), `tools/reliability/soak_worker.matrix` (AOT calibrate/soak worker), `tools/reliability/soak_gate_worker.matrix`, `tools/reliability/soak_runner.py` (OS sampler for RSS / fds / threads / data-dir bytes), `tools/gates/soak_gate.py`, AOT `tests/test_soak_stability.matrix` (`M5_T4_TESTS_OK`, 6 groups incl. per-gate negative controls and a mini soak under the sim backend). Calibration: closed-loop peak **P = 906.46 ops/s** (p99 1,968 µs, 0 errors, verify ok) → ladder offered **2×P = 1,812.92 ops/s**. 240 s smoke rung at 2×P: served 188,852 / shed 246,239 (56.6%, by design — never queued), 0 errors / 0 CRC / 0 lost STRICT, 4,096/4,096 keys verified after fresh reopen, RSS +0.653%, GC max STW 0 ms, fds −7, threads −3, post-checkpoint disk 0.000%, p99 −20.45%, throughput −4.31% — 7/7 gates PASS. Gate checker: `M5_T4_LADDER_PENDING` (`docs/benchmarks/results/reliability/m5_t4_gate.json`); CI 9/9 PASS `docs/benchmarks/ci/2026-12-28-m5-t4/` (34/34 AOT suites, static PASS max complexity 199, coverage 34/34 src 64.11% / core 80.34%); report [soak_ladder.md](docs/benchmarks/soak_ladder.md). **Gap:** the 24h / 72h / 7d / 30d ladder rungs have not been run (literal contiguous wall-clock); m5-t4 and M5-G1 stay unchecked, no long-duration claim. **m5-t5 PARTIAL** `[MEASURED]` harness / corpus / smoke, `[TARGET]` 24 h release rung pending — **GAP PUBLISHED**: `src/ops/fuzz.matrix` (6 real-decoder targets: sql `lexer.tokenize → parser.parse_sql → planner.plan_stmt → format_explain → part_prune`; `wal_scan` strict+recovery on a real WAL file; `segment_open → scan_all_rows → lookup_pk` on 16 KiB-page segments; `bloom_deserialize → may_contain`; `wr_read_msg`/`wr_read_cstr` and `RespConn.read_command` over loopback TCP; Park-Miller RNG, normalised outcome signatures, byte/text mutators, CRC repair passes for WAL/Bloom/segment), `tools/reliability/fuzz_seedgen.matrix` (real-encoder seed corpus: sql 40, wal 3, page 3, bloom 3, pgwire 10, resp 12), `tools/reliability/fuzz_worker.matrix` (AOT worker: replay every entry against its recorded signature, deterministic mutation, retain new-signature inputs, `current.bin`/`current.meta` crash triage, `findings.tsv`), `tools/reliability/fuzz_runner.py` (6 concurrent workers, OS sampler for RSS / fds / threads, stage gates, corpus merge into `index.tsv` + `index.json` sha256 manifest), `tools/gates/fuzz_gate.py`, AOT `tests/test_fuzz_corpus.matrix` (`M5_T5_TESTS_OK`, 6 groups incl. segment hardening and partition BETWEEN regression), CI gate `fuzz_m5` (60 iterations / 2 s per target on every CI run). Smoke rung 543.75 s (seed 20261228, max_new 160): **14,533,885 iterations**, 0 runtime faults / 0 crashes / 0 hangs / 0 replay signature diffs / 0 loopback pair failures (134 pair waits), 844 new corpus entries, 9/9 gates PASS — RSS sql +1.55%, wal +2.45%, page +10.27%, bloom +1.32%, pgwire +2.06%, resp +26.73% (page/resp pass via the published absolute-tolerance rule: abs Δ 2,330 / 5,096 KiB ≤ 8 MiB, peak Δ ≤ 16 MiB). Corpus after the rung: **2,733 entries / 1,451,957 bytes** (sql 479, wal 364, page 450, bloom 480, pgwire 480, resp 480), sha256 manifest integrity verified. Fuzzing found and fixed **6 real defects**: partition pruning crash on `BETWEEN` (`expr["neg"]` vs parser key `"negated"` → `missing key 'neg'`), segment trailer entry outside the file with valid trailer CRC (`segment_bounds_overflow`), raw page length ≠ 16 KiB overran the 16 KiB destination buffer in `file_pread` (validated before pread: `page_invalid_raw_size`/`page_unknown_flag`/`page_bad_comp_header`), CRC-valid page with `row_count = 0x7FFFFFFF` reading past the page buffer (`page_bad_row_count`), parser INT tokens (MODULUS/REMAINDER/TTL/CONNECTION LIMIT) throwing runtime errors instead of SQLSTATE (`pt_int_tok`), `TTL` multiplication overflow → SQLSTATE `ERR_RANGE`. Harness fixes during bring-up: loopback-pair retry (the first smoke lost ~2/3 of wire iterations to `pair_err`; now 134 waits, 0 failures), empty-input corpus entries no longer stored, `parse_one` complexity 201 → extracted `parse_grant_revoke` (184; project max 199). Gate checker: `M5_T5_RELEASE_PENDING` (`docs/benchmarks/results/reliability/m5_t5_gate.json`); CI 10/10 PASS `docs/benchmarks/ci/2026-12-28-m5-t5/` (35/35 AOT suites, static PASS max complexity 199, coverage 35/35 src 64.75% / core 80.29%); report [continuous_fuzzing.md](docs/benchmarks/continuous_fuzzing.md). **Gap:** the 24 h contiguous release rung (`python tools/reliability/fuzz_runner.py run --stage 24h` → `fuzz/24h.json`) has not been run; m5-t5 stays unchecked, no 24 h continuous-fuzzing claim. Open: m5-t4 ladder rungs, m5-t5 24 h release rung, m5-t6..m5-t7, M5-G1 (30-day soak), M5-G2.

---

## Project Layout

```text
assets/                  # Permanent brand logo assets (SVG, PNG, multi-size ICO)
src/
├── main.matrix          # CLI entrypoint (version, status, serve, verify, help)
├── platform/            # Sole OS/I/O boundary (mod, host, yamos_adapter, shm_ring, memctrl, sec_anchors)
├── memtier/             # Flat typed MemTable, ping-pong VarSlab, TTL wheel, LRU, atomics
├── index/               # Robin-Hood hash index & composite slot-based B+Tree
├── txn/                 # MVCC manager, sharded engine, 2PC coordinator
├── storage/             # Group-commit WAL, 16 KiB/2 MiB segments, Bloom, PageCache, MANIFEST, verify
├── sql/                 # Lexer, parser, AST, types, uuidv7, SQLSTATE errors
├── catalog/             # TableStore, pg_catalog, information_schema, ys_* views
├── fastpath/            # 0-planner prepared PK micro-op compiler & executor
├── plan/                # Cost-based planner, plan cache, EXPLAIN
├── exec/                # QueryBudget (ArenaSlice/timeouts/work_mem) & batch executor
├── wire/                # pgwire v3 framing (1 MiB cap) & TCP server
├── console/             # YSBASE Studio Console (zero-backdoor pgwire v3 web + desktop IPC UI, ui/ui_css/ui_js)
├── auth/                # TLS 1.3 policy, SCRAM-SHA-256, enrollment keys, RBAC
├── crypto/              # KeyRing (0600 ACL + HKDF), AES-256-GCM page/WAL enc, rotation, envelope & blind index
├── audit/               # SQL fingerprinting, SHA-256 hash chain, Ed25519 Merkle checkpoints
├── repl/                # WAL streaming (sync/async), WitnessLease fencing_epoch, promote & rebuild
├── backup/              # Encrypted full/incremental backup, WAL archiver, append-only receiver, PITR
├── ops/                 # Admission control (53300/53200), connection multiplexer (poller workers), Prometheus metrics, slow-query log, watermarks
├── resp/                # RESP2/RESP3 server, 128 declared commands, ACLs, AOF/RDB persistence & import
tests/                   # Differential suites (tree / vm / AOT) + 6-target fuzz corpus
benchmarks/              # Micro-benchmark spikes (S1–S3), 50M soak, vs PG16/Redis, OLTP soak,
                         # harness.py + co_latency.matrix (M0 harness v2)
docs/adr/                # Architecture decision records (ADR-001 through ADR-004)
docs/baseline/           # Frozen v0.1.0-baseline manifest (JSON + Markdown, hashes, host, Docker digests)
docs/quality/            # M1 quality register, test plan, architecture description, defect process,
                         # static/coverage/quality reports + templates (ISO/IEC 25010 / 29119 / 42010)
docs/release/            # SPDX 2.3 SBOM, SHA256SUMS, provenance, reproducible-build + signing notes
docs/benchmarks/         # PHASE7/PHASE8 reports, harness_report.md, results/embedded/ raw JSON, ci/ gate reports
.github/workflows/ci.yml # Mandatory CI gates on Windows + Linux (boundary, AOT suites, fuzz/harness smoke, drivers)
tools/                   # Boundary linter, driver matrix, ci_gate.py, freeze_baseline.py, soak/fuzz/E2E runners
masterplan.html          # Enterprise master plan vs PostgreSQL & Redis (M0–M8 checkbox tracker, claim labels)
```

---

## Progress & Measured Benchmarks

**[VERIFIED] Status (26 Dec 2026):** Core engine, SQL v1.0 (**6/6 live external drivers PASS over TLS 1.3 / loopback**), `--data-dir` CRC32C SQL WAL persistence, YSBASE Studio Console, enterprise security/RLS/audit, HA replication & PITR, partitioning & backpressure, and Stage-2 YamOS integration (`build/ysbased.elf` 10.18 MB w/ `SEC-B`, **15/15** test suites + FastPath bench on booted YamOS QEMU) are verified. **[MEASURED]** 3-way **YSBASE + Redis 7 + PostgreSQL 16** benchmarks are in [embedded_oltp.md](docs/benchmarks/embedded_oltp.md) (embedded rows are in-process and not like-for-like against Docker peers). **[OPEN]** Literal 24-hour wall-clock soak/fuzz runs, bare-metal NVMe benchmarks, and YamWeb mbedTLS `hostfwd` load testing remain open. Evidence: [masterplan.html](masterplan.html) · [baseline manifest](docs/baseline/v0.1.0-baseline.md) · [harness v2 report](docs/benchmarks/harness_report.md) · [CI gate report](docs/benchmarks/ci/20261226-local/ci_gate_report.md) · [yamos_qemu.md](docs/benchmarks/yamos_qemu.md).

**Measured on-host results `[MEASURED]`** (configuration and caveats travel with each report; see PHASE7 and ADRs):

| Suite | Key Measured Result |
| :--- | :--- |
| **Spike S1** — Robin-Hood + `IoBuf` (`10M` ops) | `47.4M–50.6M ops/s` pure · `6.29M–6.35M ops/s` + slab (`p50 177–185 ns`, `p99 291–491 ns`, `0` GC pauses) |
| **Spike S2** — Group-commit WAL (`160 B` + `crc32c`) | `file_fsync`: `360` (`b1`) → **`196,332 commits/s`** (`b256`, **`545.4x`**) · `crc_verify=OK` |
| **Spike S3** — Cold-page `deflate` (`16 KiB` pages) | JSON: `204 B` (`80.3x`, **`663.5 MB/s`** decomp) · Random: `SKIP_RAW` · `1 MiB` chunks (`< 16 MiB` limit) |
| **In-Memory 50M Soak** (`4` shards, `MODE_CACHE`) | **`380,802 ops/s`** · `4.88M` LRU evictions · `1,016` slab compactions · `0` GC pauses · **`-0.05 MiB` RSS drift** (`14.62 MiB` peak) |
| **Kill-9 Crash Recovery & Verify** | `wal_storm`, `checkpoint_storm`, `compact_storm`: **`0` lost `STRICT` txns** (`0–6 ms` replay) · cold lookup = exact **`1 × 16 KiB`** page · bit-flips caught by `ysbased verify` |
| **FastPath vs Full SQL** | Full SQL: `10,742 ops/s` (`p50 93.8 us`) · **FastPath: `547,511 ops/s` (`p50 1.9 us`)** → **`49.0x` lower p50, `51.0x` higher throughput** |
| **Console E2E** | Zero backdoor imports (`9` files) · strict CSP (`unsafe-inline` denied, zero CDN/inline styles) · `HttpOnly; SameSite=Strict` + CSRF + `429` lockout · non-loopback TLS guard · `ys_readonly`/`ys_editor`/`ys_admin` isolation · desktop IPC Studio workbench (gutter, formatter, snippets, visual table designer, Security & Monitor dashboards) → **`PASS`** |
| **Security, RLS, Crypto & Audit** | TLS 1.3 (`28000`) · RFC 7677 `SCRAM-SHA-256` (`28P01`) · `NOLOGIN` owner + conn cap (`53300`) · `PUBLIC` default-deny + column grants (`42501`) · **zero cross-tenant RLS leaks** (SELECT/FastPath/JOIN/view/subquery/UPDATE/DELETE/unset) · live AES-256-GCM key rotation (`v1→v2→v3`) · crypto-shred · **1-byte audit tamper caught** by Ed25519 Merkle → **`PASS`** |
| **HA Failover, Backup & PITR** | Live TCP WAL streaming (sync ACK **RPO 0**, async lag) · partition drill + `promote` (**`rto_ms 3–6 ms`**, **`57P03 FENCED`**, 0 split-brain) · rebuild-as-standby exact checksum · encrypted full + inc + WAL archive + PITR (`--to-lsn`/`--to-time`) · 1-byte tamper rejected · append-only receiver (`401`/`201`/`409`/`403`) → **`PASS`** |
| **Partitioning, Overload, Fuzz & Bench** | `RANGE`/`HASH` + `EXPLAIN` pruning + instant file-drop + `FORCE RLS` · 5× burst (`80` vs cap `16`): **`ok=16, shed_53300=64, other=0`** · `/metrics` scrape-only (`405` on write) · 6-target fuzz (`60,000` ops, caught & fixed `wr_read_cstr` UTF-8 crash) · 15s OLTP soak (`458k` ops, `0` RLS leaks, `0` CRC errors) · embedded `CACHE` **`1.20M–1.63M ops/s`** (`0.3–0.4 us` p50), `STRICT_B64` **`40.9k ops/s`** vs PG16 `pgbench_tpcb_rw` `529.8 ops/s` vs Redis 7 `AOF_SYNC` `299.0 ops/s` (see [embedded_oltp.md](docs/benchmarks/embedded_oltp.md)) → **`PASS`** *(24h soak/fuzz pending)* |

### Capabilities

Checkbox legend: `[x]` = `[VERIFIED]` baseline capability (suites/ADRs linked from [masterplan.html §12](masterplan.html#evidence)); `[~]` = partial, with the `[OPEN]` items named inline.

- [x] **Portability & Spikes** — `src/platform/` adapter, boundary linter, and feasibility spikes (S1–S4)
- [x] **Hot Tier & MVCC** — Zero-GC `MemTable`/`VarSlab`, Robin-Hood & B+Tree indexes, TTL/LRU/atomics, MVCC, shards, 2PC
- [x] **Durable Storage** — Group-commit WAL, `sql_wal` `--data-dir` durability, `16 KiB` / `2 MiB` paged segments, Bloom filters, `PageCache`, `MANIFEST`, crash recovery & `ysbased verify`
- [x] **SQL & `pgwire v3`** — 0-planner FastPath (`49x` p50), SQL v1.0, Catalog, Planner, Budgets, **6/6 live external drivers PASS over TLS 1.3**
- [x] **Studio Console** — `ysbase-console.exe` + `ysbase-console-desktop.exe` (strictly over `pgwire v3` + desktop IPC)
- [x] **Enterprise Security** — TLS 1.3, SCRAM-SHA-256, RBAC, `FORCE RLS`, AES-256-GCM rotation, Ed25519 audit chain
- [x] **HA & Recovery** — WAL streaming, fencing epoch, failover/rebuild, encrypted backups, append-only receiver & PITR
- [~] **Scale & Benchmarks** — Partitioning, backpressure, scrape-only metrics, 6-target fuzz & 3-way benchmarks (**YSBASE + Redis 7 + PostgreSQL 16** live in [embedded_oltp.md](docs/benchmarks/embedded_oltp.md)) *(literal 24h soak/fuzz pending)*
- [~] **YamOS Stage 2** — `yamos_adapter`, `shm_ring`, `memctrl`, `sec_anchors`, `sql_wal`, `build/ysbased.elf` 10.18 MB + `SEC-B` Ed25519 pinning, dual-signed `ysbased.ypkg`, `yamd`/`ypkg3`, `pg16d` migrator, **[15/15 suites + FastPath bench on booted YamOS QEMU](docs/benchmarks/yamos_qemu.md)** *(24h soak / bare-metal NVMe / YamWeb mbedTLS load pending)*

---

## Documentation

- [Master Plan](masterplan.html) — Enterprise head-to-head program vs PostgreSQL & Redis (M0–M8 gates, standards register, claim labels)
- [Quality Report](docs/quality/QUALITY_REPORT.md) — M1 snapshot: 9 ISO/IEC 25010:2023 characteristics measured + §4.2 gate matrix
- [Quality Register](docs/quality/QUALITY_REGISTER.md) · [Test Plan](docs/quality/TEST_PLAN.md) · [Architecture](docs/quality/ARCHITECTURE.md) · [Defect Process](docs/quality/DEFECT_PROCESS.md) — M1 quality system documents
- [Static Analysis](docs/quality/STATIC_ANALYSIS.md) · [Coverage](docs/quality/COVERAGE.md) — generated static/coverage reports
- [Release Supply Chain](docs/release/REPRODUCIBLE_BUILD.md) — SPDX 2.3 SBOM, checksums, provenance, signing notes
- [Baseline Manifest](docs/baseline/v0.1.0-baseline.md) — Frozen `v0.1.0-baseline` commit, binary SHA-256s, host and Docker manifest
- [Harness v2 Report](docs/benchmarks/harness_report.md) — M0 benchmark harness v2 results, gate verdict and CO-corrected latency
- [Developer Documentation](docs/dev.html) — Full offline portal (architecture, benchmarks, SQL, security, CLI & roadmap)
- [Benchmark Report](docs/benchmarks/embedded_oltp.md) — YSBASE vs Redis 7 vs PostgreSQL 16 numbers & honest win/loss matrix
- [M2 pgwire Report](docs/benchmarks/pgwire_read.md) · [M2 Durable RW Report](docs/benchmarks/pgwire_rw.md) · [M2 COPY Report](docs/benchmarks/pgwire_copy.md) · [M2 MUX Report](docs/benchmarks/mux_workers.md) — tier-B1 head-to-head vs PostgreSQL 16 (honest gaps published)
- [TLS Policy](docs/security/TLS_POLICY.md) — TLS 1.3 policy, rotation-without-restart, mTLS/session-resumption limitations (Spid3r OBS-002)
- [ADR-001](docs/adr/ADR-001-storage-page-format.md) — Storage page & segment format (`16 KiB` / `2 MiB`)
- [ADR-002](docs/adr/ADR-002-durability-modes.md) — Durability modes (`STRICT` / `TURBO` / `CACHE`) & WAL group commit
- [ADR-003](docs/adr/ADR-003-sql-subset-v1.md) — SQL subset v1.0 & driver compatibility contract
- [ADR-004](docs/adr/ADR-004-stage2-yamos-pal-gaps.md) — Stage 1 portable primitives vs Stage 2 YamOS PAL gaps

---

## Repository Boundary

See [AGENTS.md](AGENTS.md). 100% of YSBASE lives inside this repository — Spid3r remains a general-purpose programming language, and all OS-specific calls stay isolated behind `src/platform/`.
