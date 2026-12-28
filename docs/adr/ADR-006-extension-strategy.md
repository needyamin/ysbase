# ADR-006: Extension Strategy — Native Built-in Vector and Geospatial Primitives; No Arbitrary Native Extensions in v1.x

- **Status:** Accepted (M4-T7, 27 Dec 2026)
- **Date:** 2026-12-27

## Context

YSBASE v1.x is a single portable binary written in Spid3r (VM/AOT), with a pgwire v3 server, a native SQL engine and an explicit non-goal of becoming a C extension host. PostgreSQL's ecosystem value is concentrated in extensions (pgvector for vector similarity search, PostGIS for geospatial work, Timescale for time series), and `CREATE EXTENSION` is one of the first things ORM/tool users try.

Three facts shape the decision:

1. **No native module loading.** Spid3r has no dynamic-library FFI in the SQL engine, and loading arbitrary `.so`/`.dll` code would void the memory-safety, determinism and cross-platform guarantees (Windows/Linux/macOS) that the rest of the system is built on. Extension code would also sit outside RBAC, audit, resource budgets and the static quality gate.
2. **Vector search is now a core database workload.** A database without a vector type, distance operators and an approximate-nearest-neighbour index forces users to bolt on a separate service. pgvector's SQL surface (`vector`, `<->`, `<=>`, `<#>`, `<+>`, `vector_l2_ops`/`vector_cosine_ops`/`vector_ip_ops`, IVFFlat and HNSW DDL) is the de-facto interface.
3. **Geospatial basics are cheap to provide natively.** PostgreSQL's built-in `point`/`box` types (OIDs 600/603) plus WGS84 distance cover the common "distance between locations / bounding box" use cases without a 40 MB PostGIS install.

## Decision

1. **No arbitrary native C extensions or dynamic module loading in v1.x.** `CREATE EXTENSION ...` (pgvector, postgis, timescaledb, …) is rejected deterministically with `SQLSTATE 0A000`. There is no `LOAD`, no shared-library FFI, and no SQL-reachable hook into the YamOS adapter (which stays behind the platform boundary, ADR-004). Third-party code enters YSBASE only through documented wire protocols, never in-process.
2. **Native built-in vector extension surface** — implemented in Spid3r inside this repo (`src/sql/vector.matrix`, `src/index/vector.matrix`, executor/catalog/parser/types wiring):
   - `vector` type: pgvector-compatible text format `[1,2,3]` (canonical, no inner whitespace), YSBASE-assigned OID `16385` (not a pgvector installation's OID); invalid input → `22P02`.
   - Distance operators: `<->` L2, `<=>` cosine (zero-norm → `NULL`), `<#>` negative inner product, `<+>` L1; scalar functions `vector_dims`, `vector_norm`, `l2_distance`, `cosine_distance`, `inner_product`, `l1_distance`; non-vector operands → `42883`.
   - Index access methods: `CREATE INDEX ... USING ivfflat (col opclass) WITH (lists = N)` (deterministic k-means, 8 Lloyd passes, probe `ivfflat.probes` lists, default 1) and `CREATE INDEX ... USING hnsw (col opclass) WITH (m = N, ef_construction = N)` (multi-layer proximity graph, deterministic level assignment, beam search `hnsw.ef_search`, default 40). Operator classes `vector_l2_ops`, `vector_cosine_ops`, `vector_ip_ops`, `vector_l1_ops`; unknown opclass → `42704`, non-vector column → `42804`, multi-column / unsupported access method → `42704`.
   - kNN query path: `ORDER BY col <op> '<query>'::vector LIMIT k` (single table, no GROUP BY/DISTINCT/JOIN) asks the matching index for candidate slots and falls back to a normal scan when no index matches; indexes are maintained on INSERT/UPDATE/DELETE and exposed via `pg_am` (OIDs 16390/16391), `pg_indexes` and `pg_type`.
3. **Native built-in geospatial primitives** — `src/sql/geo.matrix`:
   - PostgreSQL-compatible `point` (OID 600) and `box` (OID 603) text formats; boxes normalise to `(upper-right),(lower-left)`; invalid text → `22P02`.
   - `<->` Euclidean point distance, `@>` / `<@` box-point and box-box containment (inclusive bounds), constructors `point(x, y)`, `box(point, point)`, `box(x1, y1, x2, y2)` (the 4-argument form is a YSBASE convenience, not PostgreSQL).
   - `geodistance(point, point)` and `geodistance(lon1, lat1, lon2, lat2)`: WGS84 haversine in metres (mean earth radius 6,372,797.560856 m, `(lon, lat)` degrees — the Redis convention, not PostgreSQL `earth_distance`).
   - This is **not PostGIS**: `geometry`/`geography` types, SRIDs, polygons, linestrings, `ST_*` functions and spatial indexes remain out of scope (`geometry`/`geography` → `0A000`).
4. **Isolation boundary for future extensions.** Extension functionality is a built-in, statically compiled module set (value types + operators/functions + index access method + catalog/introspection entries + tests + ADR). There is no runtime plugin ABI in v1.x. If a future release adds a sandboxed plugin mechanism (e.g. bytecode/Wasm UDFs), it must run inside the Spid3r VM with explicit budgets and no raw native handles; a third-party extension never executes as native code in the server process.
5. **Compatibility stance.** The vector surface is pgvector-compatible at the SQL level (type text format, operators, function names, opclass names, IVFFlat/HNSW DDL) so clients and ORMs can target it as they would pgvector, but it is not binary- or catalog-identical to a pgvector installation. Divergences are published in the compatibility matrix and the M4-T7 report.

## Alternatives considered

- **Host native C extensions like PostgreSQL.** Rejected: arbitrary native code in-process, no cross-platform single binary, breaks memory-safety/audit/static-gate guarantees, and would put extension bugs outside the phase's evidence rules.
- **Wasm/bytecode plugin sandbox in v1.x.** Deferred: needs a stable host ABI, budget integration and a security review of its own; not required for the two extensions that carry real demand.
- **No built-in vector/geo support (client-side only).** Rejected: kNN search is a core pgwire ecosystem workload; a separate service defeats the single-binary deployment story.
- **Full PostGIS subset.** Out of scope for v1.x: geometry engine + spatial indexing is a project of its own; `point`/`box` + haversine cover distance and bounding-box queries.

## Evidence

- `tests/test_sql_extensions.matrix` — `SQL_M4_T7_TESTS_OK` (vector type/operators/functions, IVFFlat build + kNN parity with brute force at `probes = lists`, HNSW kNN recall and top-1, DML maintenance, index error SQLSTATEs, `pg_am`/`pg_type`, point/box/geodistance, `CREATE EXTENSION`/`geometry`/`geography` → `0A000`).
- `tools/pg_diff/extensions.py` — **25/25 steps matched PostgreSQL 16.16, 0 diverged** for the `point`/`box` surface (`docs/benchmarks/results/sql/m4_t7_pg16_diff.json`); the vector surface has no PostgreSQL 16 baseline by design.
- `docs/benchmarks/extensions.md` — implementation notes, measured recall, limits.
- `docs/benchmarks/ci/2026-12-27-m4-t7/` — CI gate run (AOT suites, static gate, coverage, drivers).

## Consequences

- Predictable single-binary deployment with no shared-library ABI or extension trust boundary; `CREATE EXTENSION` stays a deterministic `0A000`.
- Vector indexes are in-memory structures attached to the table store, maintained on DML and rebuilt when the index is recreated (e.g. after a dump/restore); they are not yet a separately persisted on-disk index format, and the planner uses them only for the top-level `ORDER BY distance LIMIT k` shape.
- IVFFlat results with `probes < lists` and HNSW results are approximate; tests bound recall rather than claiming exactness. Cosine on zero-norm vectors is `NULL` (indexed as a large sentinel).
- Future work: persist vector indexes / WAL integration, spatial index for `point`/`box`, richer geospatial types, and a sandboxed plugin mechanism if demand justifies it.
