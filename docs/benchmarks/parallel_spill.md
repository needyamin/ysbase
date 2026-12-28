# M4-T4 — Parallel Execution, Vectorized Batches & Hash Operator Spill Report

**Date:** 27 Dec 2026
**Task:** m4-t4 — *Parallel query execution (intra-query workers), vectorized batch operators, hash join and aggregate spill-to-disk within `work_mem` with deterministic cancellation.*
**Status:** DONE `[VERIFIED]` — unit suite passes, 79/79 PostgreSQL 16.16 differential steps match, CI gate PASS.

## 1. What was built

| Area | Files | Contents |
| :--- | :--- | :--- |
| Vectorized batch operators | `src/exec/batch.matrix` (new) | Columnar batch of up to `BATCH_SIZE = 1024` rows (`cols` + per-column value arrays); `batch_append/from_rows/to_rows`, vectorized comparison `batch_mask_cmp` / `batch_filter_cmp` (int/float numeric compare, bytewise string compare, SQL NULL = false), `batch_filter_mask`, `batch_project`, `batch_slice`, `batch_concat`, `batch_bytes` |
| Spill manager | `src/exec/spill.matrix` (new) | Temp-file partitions (`$YSBASE_SPILL_DIR`, else `$TEMP/ysbase_spill`, else `/tmp/ysbase_spill`), JSON-line records, `spill_ctx_new/open_part/write_line/close_part/read_rows/cleanup`; every spill file is deleted after the query |
| Hash join | `src/exec/executor.matrix` | Equi-key extraction from `ON` (`col = col` conjuncts, multi-key, swapped sides) and `USING (...)`; residual non-equi conjuncts evaluated after key match; in-memory bucket hash join for INNER/LEFT/RIGHT/FULL (preserves nested-loop output order); **grace hash join spill**: 16-way salted FNV-1a partitioning of both sides to disk, recursive re-partitioning (depth ≤ 2) then **chunked build-side probing** for skewed keys; parallel probe across workers; non-equi / CROSS / LATERAL joins fall back to nested loops |
| Hash aggregate | `src/exec/executor.matrix` | Per-group aggregate states (`count/sum/avg/min/max`, `COUNT(*)`, `COUNT(expr)` ignoring NULLs) instead of storing all group rows; aggregate nodes collected from projections + `HAVING` and rewritten to literals per group (cached ASTs never mutated); deterministic first-seen group order (`seq`); **spill by group-key hash** (16-way, recursive depth ≤ 2) when group state exceeds `work_mem`; parallel partial aggregation merged in chunk order; `ROLLUP`/`CUBE`/`GROUPING SETS` keep the existing in-memory path |
| Vectorized / parallel scan | `src/exec/executor.matrix` | Fast path for plain single-table `SELECT col-list` queries: columnar batch scan → vectorized conjunct filters (`col op const`, operand-flipped for `const op col`) → batch projection; contiguous slot-range workers via `spawn` with results merged in slot order (identical to serial); ORDER BY on output columns + LIMIT/OFFSET supported; non-vectorizable predicates / expressions / RLS / partitions fall back to the general executor |
| Parallelism control | `Session` | GUC `max_parallel_workers_per_gather` (default `2`, clamped 0–8; `SET ... = 0` disables); activation threshold `PARALLEL_MIN_ROWS = 512`; parallel scan, parallel in-memory hash-join probe, parallel partial hash aggregate; result map exposes `workers_used`, `spilled`, `batched` for observability |
| Deterministic cancellation | `executor.matrix` | `budget.check_batch` at statement start, every batch in the batch scan, every 64/128 rows in join/aggregate loops, and in spill partition write/read loops → cancel flag / statement timeout → `57014`; `work_mem` now bounds hash-join build state and hash-aggregate state (spilling instead of erroring), while scan/filter/projection loops only check cancel/timeout |
| Tests / tooling | `tests/test_sql_parallel_spill.matrix` (new), `benchmarks/parallel_spill.matrix` (new), `tools/pg_diff/parallel_spill.py` (new) | 121 assertions; AOT benchmark; PostgreSQL 16 differential (3 scenarios) |

## 2. Memory model

* `work_mem` bounds **hash operator state** (join build-side buckets, aggregate per-group states), measured as an estimate of key + entry + state bytes.
* When the estimate exceeds `work_mem`, both operators switch to disk partitioning keyed by a salted FNV-1a hash. Partitions are processed one at a time; each partition that still exceeds `work_mem` is re-partitioned with the next salt (depth ≤ 2). Hash-join partitions that remain over budget (single-key skew) are processed with a chunked build side where each chunk fits `work_mem`.
* Spill files are removed at the end of the operator (`spill_cleanup`), including on error paths.
* Result rows are still materialised by the executor (engine-wide row-at-a-time result model); the spill guarantee applies to operator state, which is what `work_mem` controls (PostgreSQL semantics).

## 3. Verification evidence

### 3.1 Unit suite `[VERIFIED]`

`tests/test_sql_parallel_spill.matrix` → `SQL_M4_T4_TESTS_OK` (121 assertions): hash join INNER/LEFT/RIGHT/FULL/USING/multi-key/residual/non-equi/CROSS/3-table/subquery/empty-side, hash aggregates (GROUP BY, HAVING, expressions, CASE, COUNT NULLs, GROUP BY expression, empty input, whole-table, ROLLUP), batched fast path (filter/offset/reversed operand/fallback comparison), parallel scan/aggregate/join with parallel on/off producing identical rows and `workers_used` 2 vs 0, deterministic order without ORDER BY (parallel vs serial JSON-identical), spill joins (INNER/FULL/LEFT/RIGHT with skewed keys, `spilled=true`), spill aggregate (identical rows to in-memory, `spilled=true`), spill file read/cleanup, cancellation (`57014`) on every path, cached AST re-execution.

### 3.2 PostgreSQL 16 differential `[MEASURED]`

`python tools/pg_diff/parallel_spill.py` against `postgres:16-alpine` (PostgreSQL 16.16): **79 / 79 steps matched, 0 diverged** (`docs/benchmarks/results/sql/m4_t4_pg16_diff.json`).

| Scenario | Steps | Matched | What is compared |
| :--- | ---: | ---: | :--- |
| `joins_parallel` | 38 | 38 | INNER/LEFT/RIGHT/FULL/USING/residual/multi-key/non-equi/CROSS/3-table/subquery/empty-side joins; 600-row batched filter+ORDER+LIMIT/OFFSET; parallel on/off scan, aggregate and self-join results |
| `aggregates` | 19 | 19 | GROUP BY + COUNT/SUM/MIN/MAX, HAVING, aggregate expressions + CASE, GROUP BY expression, NULL handling, whole-table and empty-input aggregates, ROLLUP, two-column GROUP BY, parallel on/off |
| `spill_work_mem` | 22 | 22 | 300×300 / 150×300 joins and 20-group aggregates with `work_mem = 64kB` (PG) vs `2048` bytes (YSBASE) — INNER/FULL/LEFT/RIGHT counts and row samples, spilled aggregates, filtered HAVING, restore to 4 MB |

### 3.3 Benchmark `[MEASURED]`

`benchmarks/parallel_spill.matrix` (release AOT build, best of 5 runs, 2 runs shown; Windows 11, 20 logical CPUs):

| Benchmark | Run 1 | Run 2 | Notes |
| :--- | ---: | ---: | :--- |
| `scan_filter_serial` (30k rows, batch path, parallel 0) | 45 ms | 49 ms | 2,900 rows out |
| `scan_filter_parallel4` (same, 4 workers) | 27 ms | 36 ms | **~1.4–1.7x faster** than serial |
| `hash_agg_serial` (30k rows, 10 groups, parallel 0) | 236 ms | 281 ms | |
| `hash_agg_parallel4` (same, 4 workers) | 380 ms | 428 ms | **slower at this scale** — worker spawn/merge overhead exceeds the 30k-row scan cost; reported honestly, no speedup claim |
| `hash_agg_500g_mem4M` (30k rows, 500 groups) | 184 ms | 209 ms | in-memory |
| `hash_agg_500g_spill8K` (same, `work_mem=8 KiB`) | 1,625 ms | 2,178 ms | ~9–10x slower, stays within work_mem |
| `hash_join_mem4M` (3,000×3,000, 300 keys → 30k rows) | 139 ms | 150 ms | in-memory hash join |
| `hash_join_parallel2` (same, 2 workers) | 174 ms | 172 ms | **slower at this scale** — spawn overhead; no speedup claim |
| `hash_join_spill8K` (same, `work_mem=8 KiB`) | 2,885 ms | 2,845 ms | ~19–20x slower, stays within work_mem |
| `nested_loop_300x300` (90k pairs, non-equi) | 783 ms | 771 ms | reference: nested loop costs ~0.9 ms per 100 candidate pairs; hash join does 9M candidate pairs → 30k output in ~140 ms |

### 3.4 CI gate `[VERIFIED]`

See `docs/benchmarks/ci/2026-12-27-m4-t4-r2/ci_gate_report.md` — **overall PASS, 8/8 gates**: platform boundary PASS, engine build PASS, **26/26 AOT suites passed**, fuzz smoke PASS, harness smoke PASS, static gate PASS (max complexity 196, 0 blocking), coverage PASS (**src 51.83% / core 75.82% / sql 83.83%**), 7 driver checks PASS.

## 4. Documented divergences and limits

| Item | Behaviour | Rationale / note |
| :--- | :--- | :--- |
| Result materialisation | result rows are still held in memory; `work_mem` bounds hash-join / hash-aggregate operator state only | matches PostgreSQL's meaning of `work_mem`; scan/filter/projection loops no longer fail with `53200` on large intermediate results |
| Parallel scope | batch scan, in-memory hash-join probe and partial hash aggregate only; spill paths, sorts, nested-loop joins, DML and index scans are single-threaded | threshold 512 rows; `max_parallel_workers_per_gather` default 2, cap 8 |
| Parallel overhead | parallel aggregate and parallel join probe are slower than serial at 30k rows (task spawn + merge) | measured and reported; parallel scan shows 1.4–1.7x speedup; no blanket speedup claim |
| Spill ordering | in-memory hash join preserves nested-loop order; spilled/chunked join output order is partition-dependent | without `ORDER BY` SQL does not guarantee order; hash aggregate keeps first-seen order in all modes |
| Join keys | equi keys compare canonical string forms; `1` (int) vs `1.0` (float) keys do not match across types | executor values are untyped scalars; same-typed keys match |
| Pure non-equi joins | `ON a.x < b.x` without any equality key uses nested loops (no spill, no parallel probe) | residual predicates are supported only alongside at least one equi key |
| Aggregate support | `count/sum/avg/min/max`; `DISTINCT` aggregates are rejected deterministically with `0A000`; `AVG` returns float8 whereas PG returns numeric (excluded from differential); `ROLLUP`/`CUBE`/`GROUPING SETS` keep the in-memory path (no spill) | window-over-GROUP BY still `0A000` |
| ORDER BY aggregate expressions | `ORDER BY COUNT(*)` unsupported — alias the aggregate (`AS c ... ORDER BY c`) | pre-existing limitation; used in differential corpus with alias |
| Spill location | `$YSBASE_SPILL_DIR` → `$TEMP/ysbase_spill` → `/tmp/ysbase_spill`; files deleted after the query | temp files contain query rows in JSON-lines; no encryption at rest (temp dir permissions apply) |

## 5. Reproduce

```sh
spid3r run tests/test_sql_parallel_spill.matrix                     # SQL_M4_T4_TESTS_OK
python tools/pg_diff/parallel_spill.py                            # 79/79 matched PostgreSQL 16.16
spid3r build benchmarks/parallel_spill.matrix --release -o build/parallel_spill.exe && ./build/parallel_spill.exe
python tools/ci_gate.py --artifacts-dir docs/benchmarks/ci/2026-12-27-m4-t4-r2
```
