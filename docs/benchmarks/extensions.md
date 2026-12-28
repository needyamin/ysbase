# M4-T7 — Extension Strategy: Native Vector & Geospatial Primitives

- **Date:** 2026-12-27
- **Task:** m4-t7 — "Extension strategy decision: native built-in vector index (HNSW/IVF) and geospatial primitives, or a documented isolation boundary; no arbitrary native C extensions in v1.x."
- **Decision record:** [ADR-006](../adr/ADR-006-extension-strategy.md)
- **Status:** DONE `[VERIFIED]` (evidence below)

## 1. Decision `[VERIFIED]`

1. **No arbitrary native C extensions / dynamic module loading in v1.x.** `CREATE EXTENSION ...` (pgvector, postgis, timescale…) is rejected deterministically with `SQLSTATE 0A000`; there is no `LOAD`/shared-library path into the SQL engine, and the YamOS adapter stays behind the platform boundary.
2. **Vector search is a native built-in module** (`src/sql/vector.matrix`, `src/index/vector.matrix`) with a pgvector-compatible SQL surface.
3. **Geospatial primitives are native built-in modules** (`src/sql/geo.matrix`): PostgreSQL `point`/`box` types, Euclidean distance, containment, WGS84 haversine.
4. **Extension boundary:** future extension functionality is implemented as built-in Spid3r modules inside this repo (type + operators/functions + index access method + catalog entries + tests + ADR). No runtime plugin ABI in v1.x; PostGIS (`geometry`/`geography`) remains `0A000`.

## 2. Implemented surface

### Vector (`vector`, OID 16385)
- Text format `[1,2,3]` (canonical: no inner whitespace, integral values without `.0`); invalid input → `22P02`.
- Operators: `<->` L2, `<=>` cosine (`1 - cos`, zero-norm → `NULL`), `<#>` negative inner product, `<+>` L1; non-vector operands → `42883`.
- Functions: `vector_dims`, `vector_norm`, `l2_distance`, `cosine_distance`, `inner_product`, `l1_distance`.
- Index access methods:
  - **IVFFlat** — deterministic k-means (8 Lloyd passes) over `lists` centroids, probe `ivfflat.probes` lists (default 1).
  - **HNSW** — multi-layer proximity graph, deterministic level assignment, beam search with `hnsw.ef_search` (default 40), `m` and `ef_construction` options.
  - Operator classes `vector_l2_ops`, `vector_cosine_ops`, `vector_ip_ops`, `vector_l1_ops`; unknown opclass → `42704`; non-vector column → `42804`; multi-column index → `42704`.
  - DML maintenance on INSERT/UPDATE/DELETE; `DROP INDEX` removes the index cleanly.
- kNN path: `ORDER BY col <op> '<query>'::vector LIMIT k` (single table, no GROUP BY/DISTINCT/JOIN) uses the matching index for candidate slots; falls back to a normal scan when no index matches.
- Introspection: `pg_am` rows `ivfflat` (16390) / `hnsw` (16391), `pg_indexes`, `pg_class` index relations, `pg_type` row for `vector`.

### Geospatial (`point` OID 600, `box` OID 603)
- PostgreSQL-compatible text formats; boxes normalise to `(upper-right),(lower-left)`; invalid text → `22P02`.
- `<->` Euclidean point distance; `@>` / `<@` box-point and box-box containment with inclusive bounds.
- `point(x, y)`, `box(point, point)` (PostgreSQL-compatible) and `box(x1, y1, x2, y2)` (YSBASE convenience).
- `geodistance(point, point)` and `geodistance(lon1, lat1, lon2, lat2)` — WGS84 haversine metres on mean earth radius 6,372,797.560856 m, `(lon, lat)` degrees.
- `geometry` / `geography` types → `0A000` (no PostGIS surface).

## 3. Defects found and fixed while completing M4-T7 `[VERIFIED]`

1. **`DROP INDEX` corrupted the table's index map (pre-existing, all index types).** `Catalog.drop_index` built a filtered map but never installed it, and instead set the dropped entry to `null` in place. Any later index lookup (`gin_search_slots`, `vector_search_slots`, DML maintenance) crashed with `null values have no methods`. Fixed by adding `TableStore.remove_index()` and installing the rebuilt map. Covered by the m4-t7 flow (drop IVFFlat index, create HNSW index, query) and by existing GIN/btree tests.
2. **HNSW could drop a newly inserted node's only in-edges.** Distance-only pruning of a neighbor's adjacency list could evict the new node in dense clusters, leaving it unreachable from the entry point (inserted near-duplicate not returned). `hnsw_prune` now takes a `keep_key` and retains the new link (replacing the farthest kept neighbor) so each inserted node keeps at least one back-edge. Covered by the HNSW maintenance assertions in `tests/test_sql_extensions.matrix`.
3. **Stale expectation** in `tests/test_sql_engine.matrix` (`'x'::vector` → `0A000`) updated to the new supported types; `geometry` remains the `0A000` probe.
4. **Differential runner staleness:** `tools/pg_diff/extensions.py` rebuilds `build/sql_batch_runner.exe` when any `src/**/*.matrix` is newer than the binary (the previous mtime check only looked at the runner source, so an old runner produced false divergences).

## 4. Evidence

| Check | Result | Artifact |
| :--- | :--- | :--- |
| Unit/integration suite | `SQL_M4_T7_TESTS_OK` (66 assertion statements, loop-expanded) | `tests/test_sql_extensions.matrix` |
| Parser surface | `SQL_PARSER_SURFACE_OK` | `tests/test_sql_parser_surface.matrix` |
| PostgreSQL 16.16 differential (point/box) | **25/25 steps matched, 0 diverged** | `tools/pg_diff/extensions.py` → `docs/benchmarks/results/sql/m4_t7_pg16_diff.json` |
| CI gate | **8/8 gates PASS** — 29/29 AOT suites, static PASS (0 diagnostics, max complexity 200), coverage src 60.46% / core 80.05% (sql 83.81%, storage 70.65%, txn 69.08%, index 93.49%), 7 driver checks | `docs/benchmarks/ci/2026-12-27-m4-t7/` |
| Decision record | Accepted | `docs/adr/ADR-006-extension-strategy.md` |

**Measured behaviour on the test fixture `[MEASURED]`** (48 four-dimensional vectors, 4 clusters):
- IVFFlat `lists = 4`, `probes = 4`: top-5 ids equal brute-force L2 top-5.
- IVFFlat `lists = 4`, `probes = 1`: top-1 id equals brute-force top-1.
- HNSW `m = 8`, `ef_construction = 32`, `ef_search = 40`, cosine: top-1 exact, recall ≥ 4/5 for top-5; freshly inserted near-duplicate is returned as top-1; deleted rows disappear from results.

**Not claimed `[NON-CLAIM]`:** no benchmark of vector index throughput/latency was run for m4-t7; no claim of pgvector binary/catalog compatibility; no PostGIS compatibility; no recall guarantee beyond the fixture assertions.

## 5. Documented limits

- Vector indexes are in-memory structures attached to `TableStore` (maintained on DML, rebuilt when the index is recreated, e.g. after dump/restore); they are not yet a separately persisted on-disk index format.
- The kNN index path only applies to the top-level `ORDER BY col <op> const LIMIT k` shape on a single table; filters and joins use sequential scans.
- IVFFlat with `probes < lists` and HNSW are approximate; cosine distance for zero-norm vectors is `NULL` (indexed with a large sentinel).
- No vector dimension enforcement against `vector(n)` on values (parse accepts any non-empty list); dimensions are not validated across rows.
- Geospatial coverage is `point`/`box` + haversine only: no `line`/`lseg`/`polygon`/`circle`, no SRIDs, no spherical/ellipsoidal PostGIS functions, no spatial index; `geodistance` uses `(lon, lat)` degrees (Redis convention), unlike PostgreSQL's `(x, y)` point ordering.
- `box(x1, y1, x2, y2)` and `geodistance` are YSBASE additions without a PostgreSQL 16 baseline; the 25 differential steps cover only the PostgreSQL-compatible subset.
- No arbitrary native extensions, no dynamic loading, no `CREATE EXTENSION` — by design (ADR-006).
