# M4-T5 — Columnar Table Mode (`MODE COLUMN`) & Benchmark Tier B5 Report

**Date:** 27 Dec 2026
**Task:** m4-t5 — *Columnar table mode (`MODE COLUMN`) with compressed columnar segments, min/max zone maps and late materialisation; benchmark tier B5 (TPC-H-derived subset).*
**Status:** DONE `[VERIFIED]` — unit suite passes, 23/23 PostgreSQL 16.16 differential steps match, CI gate PASS.

## 1. What was built

| Area | Files | Contents |
| :--- | :--- | :--- |
| Columnar segments | `src/storage/columnar.matrix` (new) | 1024-row segments; per-column text codec with escaping, **plain** or **RLE** encoding (whichever deflates smaller), compressed with `platform.deflate`; per-segment per-column **min/max zone maps** + null counts; `col_segment_prune` (range/equality/inequality/null zone pruning); `col_scan` with **late materialisation**: decode filter columns first → evaluate conjunct mask → decode projection columns only if rows survive → materialise only matching rows |
| TableStore | `src/catalog/catalog.matrix` | `MODE COLUMN` tables keep the MVCC row store as source of truth and maintain derived compressed columnar segments: `columnar_sync` (lazy rebuild when dirty or schema signature changed), dirty marking on INSERT/UPDATE/DELETE/rollback paths, `columnar_stats` (segments, rows, raw/compressed bytes, ratio, RLE/plain column counts, rebuilds, build_ms, scanned/pruned/decoded/materialized counters), `col_segments`, `columnar_note`, `columnar_reset_scan_stats`; TTL and PARTITION BY rejected for MODE COLUMN (`0A000`) |
| Parser / executor | `src/sql/parser.matrix`, `src/exec/executor.matrix` | `MODE COLUMN` accepted in `CREATE TABLE` (invalid modes → `42601`); columnar fast path in the vectorized batch scan: zone-map pruning + late materialisation + parallel segment scan over `spawn` workers (`workers_used`, `columnar: true` in result map); general single-table columnar scans (aggregates, expressions) and JOIN sources get **filter pushdown** (`ex_col_plan_for_table` → `__col_scan:<table>` hint) so segments/rows are pruned before joins; columnar pushdown keeps RLS-safe fallback to the row path. Also fixed aggregate `ORDER BY` on qualified columns (`ORDER BY t.col`) |
| Tests / tooling | `tests/test_sql_columnar.matrix` (new), `tools/pg_diff/columnar.py` (new), `benchmarks/columnar_olap.matrix` (new) | 107 assertions; PG16 differential (derived TPC-H subset); B5 benchmark (derived, not an official TPC result) |

## 2. How it works

* **Segments**: live rows are packed in insertion order into segments of `COL_SEG_ROWS = 1024` rows. Each column is encoded to text (NULL marker + escaped values), optionally run-length encoded when runs are shorter, deflated, and stored with its zone map (`min`, `max`, `nulls`, `has_mm`) and encoding name. Compression ratio in tests/benchmark is ~0.13–0.15 (≈7x smaller than raw column text).
* **Zone maps**: for every pushed conjunct `col op const` (op in `= != < <= > >=`) a segment is skipped when `[min, max]` (under the same comparator used by the filter) proves no row can match; all-NULL columns and comparisons against NULL prune the segment; `min == max == const` prunes `!=`.
* **Late materialisation**: `col_scan` decodes only the columns referenced by the filter plan, builds a row mask, and only when at least one row survives decodes the projected columns (skipping columns already decoded) and emits surviving rows. Verified by counters: `SELECT v FROM ct WHERE grp = 3` decodes 2 columns per scanned segment (6 for 3 segments) instead of 9; `SELECT id FROM ct WHERE id > 2500` prunes 2 of 3 segments and decodes 1 column; a no-match predicate prunes all segments with 0 decodes and 0 materialised rows.
* **Parallelism**: segments are split into contiguous ranges across `max_parallel_workers_per_gather` workers (same GUC as M4-T4), results merged in segment order (deterministic, identical to serial).
* **DML consistency**: any INSERT/UPDATE/DELETE (including ROLLBACK undo) marks the segment cache dirty; the next columnar scan rebuilds segments from the live rows. `ALTER TABLE ADD COLUMN` changes the column signature and triggers a rebuild. Constraints, PK uniqueness and transactions continue to run on the row store.
* **Pushdown**: single-table aggregate/expression queries and JOIN sources scan columnar tables through `colmod.col_scan` with the table's pushable WHERE conjuncts; simple projection/filter queries take the full late-materialisation fast path.

## 3. Verification evidence

### 3.1 Unit suite `[VERIFIED]`

`tests/test_sql_columnar.matrix` → `SQL_M4_T5_TESTS_OK` (107 assertions): MODE COLUMN DDL + `pg_tables.mode = 'COLUMN'`, TTL/PARTITION rejection, invalid mode `42601`; 3000-row parity against an identical `MODE CACHE` table across 17 queries (filters, ranges, ORDER BY/LIMIT/OFFSET, aggregates, HAVING, joins, expressions); compression stats (`segments=3`, `comp_bytes < raw_bytes`, ratio < 0.5, RLE columns selected); zone-map pruning + late-materialisation counters (decoded columns 6 vs 27, pruned 2/3, no-match 3/3 with 0 decodes); parallel vs serial identical rows and `workers_used`; NULL handling and all-NULL segment pruning; `= NULL` pruning; DML invalidation/rebuild + PK constraint + rollback; join filter pushdown parity with row mode and pruning evidence; ALTER TABLE ADD COLUMN; cached AST re-execution without rebuild.

### 3.2 PostgreSQL 16 differential `[MEASURED]`

`python tools/pg_diff/columnar.py` against `postgres:16-alpine` (PostgreSQL 16.16): **23 / 23 steps matched, 0 diverged** (`docs/benchmarks/results/sql/m4_t5_pg16_diff.json`) — `MODE COLUMN` lineitem/orders/customer tables (1,200 / 120 / 24 rows) run the derived TPC-H Q1/Q6/Q3 queries, filter/order/limit, GROUP BY/HAVING, expression projection and INSERT/UPDATE/DELETE invalidation sequences; results identical to PostgreSQL.

### 3.3 Benchmark tier B5 (derived TPC-H subset) `[MEASURED]`

**Label: derived TPC-H subset on synthetic data — NOT an official TPC result.** `benchmarks/columnar_olap.matrix` (release AOT, best of 5 runs; Windows 11, 20 logical CPUs; 30,000 lineitem rows, 3,000 orders, 300 customers; integer prices/discounts; ship dates clustered in row order like TPC-H):

| Query (derived) | Row mode (`MODE CACHE`) | Columnar (`MODE COLUMN`) | Columnar vs row |
| :--- | ---: | ---: | ---: |
| Q1-like pricing summary (`GROUP BY returnflag, linestatus`) | 1,014 ms | 1,457 ms | **0.70x (slower)** |
| Q6-like revenue scan (`shipdate` range + `discount` + `quantity`) | 1,010 ms | 186 ms | **5.43x faster** |
| Q3-like 3-table join (customer/orders/lineitem) | 1,858 ms | 1,632 ms | **1.14x faster** |

Columnar storage stats on the B5 lineitem table: 30 segments, 30,000 rows, raw column text **1,133,730 B** → compressed **149,804 B** (**ratio 0.132**, ≈7.6x), `plain_cols=300` (RLE not smaller for this synthetic data), segment build 1,595 ms (one-off lazy build after load). Q6 columnar scan: **7 / 30 segments scanned, 23 pruned by zone maps**, 70 column decodes (10 columns × 7 segments), 720 rows materialised out of 30,000.

Honest interpretation: columnar mode wins clearly when predicates prune segments or rows (Q6: 5.4x; Q3: modest 1.14x from lineitem filter pushdown). Q1's filter (`shipdate <= 1997-12-31`) matches ~80% of rows, so it still materialises most rows and pays column-decode/row-rebuild overhead — it is slower than the direct row scan. An earlier run with uniformly interleaved ship dates (no zone-map pruning, 0/30 pruned) showed Q6 columnar still 1.65x faster from filter-first decode and partial materialisation, and Q1/Q3 slower; clustering, not the columnar format alone, drives the large Q6 gain.

### 3.4 CI gate `[VERIFIED]`

See `docs/benchmarks/ci/2026-12-27-m4-t5/ci_gate_report.md` — **overall PASS, 8/8 gates**: platform boundary PASS, engine build PASS, **27/27 AOT suites passed**, fuzz smoke PASS, harness smoke PASS, static gate PASS (max complexity 199, 0 blocking), coverage PASS (**src 51.75% / core 76.01% / sql 83.85% / storage 65.83%**), 7 driver checks PASS.

## 4. Documented divergences and limits

| Item | Behaviour | Rationale / note |
| :--- | :--- | :--- |
| Storage model | `MODE COLUMN` keeps the MVCC row store as source of truth and maintains **derived** compressed columnar segments in memory; segments are rebuilt lazily (full rebuild) when DML/ALTER marks them dirty | preserves DML, constraints, MVCC/undo, triggers, indexes and pgwire behaviour unchanged; segments are not an on-disk columnar format |
| Rebuild cost | full rebuild of all segments on first scan after any write (no incremental segment append/compaction) | analytics-after-bulk-load pattern; benchmark build is one-off 1.6 s for 30k rows |
| Encodings | plain or RLE per column, then deflate; RLE only when its deflated size is smaller; no dictionary/bit-packing/delta encodings | RLE is exercised in unit tests (constant/low-cardinality columns); B5 synthetic data selects plain+deflate |
| Late materialisation scope | full column-subset decode only for plain column-list projections + conjunct filters; aggregate/expression queries and JOIN sources decode all columns for surviving segments/rows (still zone-pruned and filter-first at segment level) | keeps arbitrary expressions correct without per-column type tracking |
| Zone maps | min/max + null count per segment/column; pushdown only for `col op const` conjuncts (`= != < <= > >=`), no `IS NULL`/`OR`/`LIKE`/expression pushdown | deterministic pruning; `= NULL` prunes all segments |
| TTL / partitioning | `MODE COLUMN` with `TTL` or `PARTITION BY` rejected with `0A000` | columnar segments are rebuilt from live rows and are single-table |
| Parallel build | segment build is single-threaded; parallel scan over segments is supported | |
| Benchmark scope | B5 is a derived subset (Q1/Q6/Q3-inspired, simplified, synthetic data, integer money) and is explicitly **not** an official TPC-H/TPC-DS result | per masterplan §6 disclosure rule |
| ORDER BY qualified columns | aggregate queries now resolve `ORDER BY t.col` against output columns (fixed while building B5) | previously `42703` |

## 5. Reproduce

```sh
spid3r run tests/test_sql_columnar.matrix                     # SQL_M4_T5_TESTS_OK
python tools/pg_diff/columnar.py                            # 23/23 matched PostgreSQL 16.16
spid3r build benchmarks/columnar_olap.matrix --release -o build/columnar_olap.exe && ./build/columnar_olap.exe
python tools/ci_gate.py --artifacts-dir docs/benchmarks/ci/2026-12-27-m4-t5
```
