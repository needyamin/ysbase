# ADR-003: SQL Subset v1.0 & Driver Compatibility Contract

- **Status:** Accepted (Phase 0 design freeze; enforced in Phase 3)
- **Date:** 2026-12-26

## Context
Partial emulation of obscure PostgreSQL `pg_catalog` views or extensions creates an "uncanny valley" where ORMs silently misbehave. YSBASE needs a crisp, deterministic SQL v1.0 surface with explicit `SQLSTATE` errors for unsupported syntax.

## Decision

### 1. In Scope (v1.0)
- **Protocol:** `pgwire v3` (startup, simple & extended query `Parse`/`Bind`/`Describe`/`Execute`/`Sync`, `COPY IN/OUT`, cancel, terminate; strict `1 MiB` frame cap).
- **0-Planner Fast-Path:** Prepared primary-key `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `UPSERT`, `TTL` expiry, and atomic counter updates bypass parsing/planning and execute directly as `O(1)` Robin-Hood shard micro-ops.
- **DDL:** `CREATE / ALTER / DROP TABLE`, `INDEX`, `VIEW`, plus table durability/TTL clauses (`MODE STRICT | TURBO | CACHE`, `TTL <interval>`).
- **DML:** `SELECT`, `INSERT ... ON CONFLICT`, `UPDATE`, `DELETE` (all with `RETURNING`), `BEGIN / COMMIT / ROLLBACK`.
- **Relational Ops:** `INNER / LEFT JOIN`, `GROUP BY / HAVING`, aggregates (`COUNT`, `SUM`, `AVG`, `MIN`, `MAX`), `ORDER BY`, `LIMIT / OFFSET`, non-recursive CTEs (`WITH`), `UNION [ALL]`, basic subqueries, `EXPLAIN`.
- **Types:** `bool`, `int2`, `int4`, `int8`, `numeric`, `text`, `varchar`, `bytea`, `date`, `time`, `timestamp`, `timestamptz`, `uuid` (`uuidv7()`), `jsonb`, basic 1D arrays.
- **Constraints:** `PRIMARY KEY`, `UNIQUE`, `FOREIGN KEY`, `CHECK`, `NOT NULL`, `DEFAULT`.
- **Security (Phase 5):** `ENABLE / FORCE ROW LEVEL SECURITY`, `SET LOCAL app.tenant_id`, RBAC roles/grants.
- **Introspection:** Engine-backed catalog tables plus minimal tested `pg_catalog` and `information_schema` views.

### 2. Explicitly Out of Scope (v1.0)
Unsupported constructs MUST fail deterministically at parse/plan time with an explicit `SQLSTATE` (e.g., `0A000` feature_not_supported):
- Extensions (`PostGIS`, `pgvector`, `Timescale`)
- `PL/pgSQL`, stored procedures, user-defined triggers
- Window functions (`OVER (...)`), recursive CTEs (`WITH RECURSIVE`), full-text `tsvector`
- Arbitrary cross-schema ORM auto-migrations outside the tested matrix

### 3. Supported v1.0 Driver Matrix (CI Gate in Phase 3)
1. Spid3r `db.matrix`
2. `psql`
3. `psycopg` (Python)
4. `pgx` (Go)
5. `node-postgres` (`pg`)
6. PostgreSQL JDBC

## Evidence (Hot-Tier Feasibility — Phase 0 Spike S1, `build/spike_s1_hash.exe`)
Across 3 trials (`65,536` keys, `131,072` cap, 50% load, `10,000,000` ops, `--release`):
- Pure unboxed `list<int>` Robin-Hood lookup: **`47.4M–50.6M ops/s`** (`19–21 ns/op`).
- Full Robin-Hood lookup + off-heap `IoBuf` slab `read_u64_le`: **`6.29M–6.35M ops/s`** (`157–159 ns/op`).
- Batched latency (`10,000 x 1,000` ops): **`p50 = 177–185 ns`, `p95 = 240–300 ns`, `p99 = 291–491 ns`**.
- GC audit: **`minor_delta = 0`, `full_delta = 0`, `live_cells_delta = 0`, `max_stw_us = 0`**.

## Consequences
- The 0-planner fast-path easily exceeds the `200k ops/s` Phase 0 gate by **>31x** in-process with zero GC churn.
- Drivers in the 6-driver matrix get predictable behavior; unsupported SQL fails loudly rather than silently producing wrong results.
