# M4-T8 — SQL Logic / Conformance Corpus

- **Date:** 2026-12-27
- **Task:** m4-t8 — "Integrate a SQL logic/conformance corpus (SQLite sqllogictest-style or equivalent) and publish pass/fail by feature area with known-diff list; no silent skips."
- **Status:** DONE `[VERIFIED]` (evidence below)

## 1. What was delivered

| Artifact | Purpose |
| :--- | :--- |
| `tests/sql_corpus/*.slt` | 19 feature-area files, **459 cases** in sqllogictest-style format (`statement ok`, `statement error <SQLSTATE>`, `query <types> [rowsort]`) |
| `tests/sql_corpus/known_diffs.json` | Explicit known-diff list (2 entries) with severity, PostgreSQL result, documented YSBASE result, reason and reference |
| `tools/sql_logic_runner.matrix` | Spidr executor for the corpus: reads JSONL statements, runs one fresh catalog/session per file, prints JSON results (runtime exceptions reported as `XX000`, never abort a file) |
| `tools/sql_corpus_runner.py` | Parses `.slt`, runs YSBASE, compares, applies known diffs, writes `docs/sql_corpus/REPORT.md` + `latest.json`, gate verdict |
| `tools/sql_corpus_pg_check.py` | Validates every `pg16`-baseline expectation against PostgreSQL 16.16 (one psql session per file, marker-delimited) → `docs/sql_corpus/pg16_validation.json` |
| `tools/ci_gate.py` | New `sql_corpus` gate (9 gates total); `--only corpus` runs just the corpus |
| `docs/sql_corpus/CORPUS.md` | Format, baseline/known-diff policy, running, adding cases |

**No silent skips:** every case ends as `pass`, `known_diff` or `fail`. There is no skip status. `baseline: ysbase` cases (native features with no PostgreSQL baseline) still run in the YSBASE corpus and are listed individually under `no_pg_baseline` with a reason in the PG validation JSON. Orphan known-diff entries fail the gate; stale entries are reported.

## 2. Results `[MEASURED]`

YSBASE corpus (`tools/sql_corpus_runner.py`):

- **459 cases — 457 pass, 2 known_diff, 0 fail**
- Strict pass rate (pass / all): **99.56%**
- Declared pass rate (pass / (all − known_diff)): **100.00%**
- Stale known diffs: 0; orphan known diffs: 0

| Area | Cases | Pass | Known diff | Fail |
| :--- | ---: | ---: | ---: | ---: |
| aggregates | 25 | 25 | 0 | 0 |
| arrays | 16 | 16 | 0 | 0 |
| columnar | 17 | 17 | 0 | 0 |
| constraints | 33 | 33 | 0 | 0 |
| ddl_views | 38 | 38 | 0 | 0 |
| dml | 27 | 27 | 0 | 0 |
| errors | 21 | 20 | 1 | 0 |
| expressions | 34 | 33 | 1 | 0 |
| fts | 18 | 18 | 0 | 0 |
| joins | 25 | 25 | 0 | 0 |
| jsonb | 18 | 18 | 0 | 0 |
| merge | 13 | 13 | 0 | 0 |
| procedural | 36 | 36 | 0 | 0 |
| ranges | 12 | 12 | 0 | 0 |
| set_ops | 11 | 11 | 0 | 0 |
| subqueries | 28 | 28 | 0 | 0 |
| transactions | 32 | 32 | 0 | 0 |
| vector_geo | 35 | 35 | 0 | 0 |
| windows | 20 | 20 | 0 | 0 |

PostgreSQL 16.16 reference validation (`tools/sql_corpus_pg_check.py`):

- **373 / 373 `pg16`-baseline cases matched, 0 diverged**
- 86 cases marked `baseline: ysbase` (native vector/columnar/procedural features and the unsupported-feature boundary), listed individually under `no_pg_baseline` with reasons.

### Known diffs (explicit, `tests/sql_corpus/known_diffs.json`)

| Case | Severity | PostgreSQL 16 | YSBASE | Reason |
| :--- | :---: | :--- | :--- | :--- |
| `expr_cast_float_to_int` | P3 | `CAST(3.9 AS INT)` → `4` | `3` (truncates toward zero) | implementation-defined cast rounding in `types.coerce_value`; documented in the matrix |
| `err_unknown_function` | P3 | `42883` undefined_function | `0A000` | YSBASE reports functions outside the supported subset as unsupported (`0A000`), documented in the matrix §3 |

No known wrong-result P0/P1/P2 defects remain in the corpus.

## 3. Defects found by the corpus and fixed during M4-T8 `[VERIFIED]`

1. **`ILIKE` was case-sensitive** — parser dropped the ILIKE flag; the AST now carries `ilike` and matching lowercases both sides (`expressions:expr_ilike`).
2. **`UNION` ignored trailing `ORDER BY` / `LIMIT` / `OFFSET`** — the tail was parsed into the right-hand SELECT instead of the union; parser/executor now attach and apply it to the combined result (`set_ops:set_union_order_limit`).
3. **`INSERT ... SELECT` unsupported (42601)** — parser accepts `SELECT` after the column list; executor materialises the SELECT rows through the normal constraint/default/generated/RETURNING path (`dml:dml_insert_select`).
4. **Correlated subqueries failed with 42703** — `EXISTS`/`IN`/scalar subquery evaluation now passes the current row environment as `__outer_env` (same mechanism LATERAL uses), so outer column references resolve (`subqueries:subq_correlated_exists`).
5. **`CREATE UNIQUE INDEX` was not enforced on later INSERT/UPDATE** — `TableStore.check_unique_for_row` now checks secondary unique indexes (btree and key-map) and returns `23505` (`constraints:con_unique_index_reject`, `con_unique_index_update_reject`).
6. **Duplicate column names in `CREATE TABLE` were accepted** — now rejected with `42701` (`errors:err_duplicate_column`).
7. **`NULL IN (...)` / `NOT IN` ignored three-valued logic** — returns `NULL` when the value or an unmatched list element is `NULL`, for both IN lists and IN subqueries (`expressions:expr_in_null`, `subqueries:subq_not_in_null_blocks`).

Refactors for the static gate: extracted `ex_exec_role_ddl` and `ex_insert_vrows` from `execute_stmt` (complexity 205 → 199 max, gate PASS).

## 4. CI evidence

- CI gate run `docs/benchmarks/ci/2026-12-27-m4-t8/`: **9/9 gates PASS** — 29/29 AOT suites, static PASS (0 diagnostics, max complexity 199, 316 strict-types advisory), coverage src 60.32% / core 80.04% (sql 83.78%, storage 70.65%, txn 69.08%, crypto 87.92%, repl 81.15%, backup 93.86%), `sql_corpus` gate PASS (459 cases, 457 pass, 2 known_diff, 0 fail, strict 99.56%, declared 100.00%), 7 driver checks. See `ci_gate_report.md` in that directory.
- Corpus artifacts: `docs/sql_corpus/REPORT.md`, `docs/sql_corpus/latest.json`, `docs/sql_corpus/pg16_validation.json`.

## 5. Documented limits and notes

- The corpus is authored for YSBASE's declared SQL:2023 subset; it is not the full SQLite sqllogictest suite. Every `pg16` expectation is independently validated against PostgreSQL 16.16.
- 86 cases have no PostgreSQL baseline by construction: native vector/IVFFlat/HNSW, `point`/`box`/`geodistance` extensions, `MODE COLUMN`, `LANGUAGE spid3r` routines/triggers, `CREATE EXTENSION`/`plpgsql`/`geometry`/`daterange`/`DISTINCT` aggregate/`INTERSECT` boundary cases. They are listed explicitly, not skipped.
- `INTERSECT` / `EXCEPT` remain outside the declared subset (syntax `42601`), `COUNT(DISTINCT ...)` remains `0A000`, unknown functions remain `0A000` (known diff vs PG `42883`), and `CAST(float AS int)` truncates (known diff vs PG rounding).
- Stateful PostgreSQL validation runs one psql session per corpus file (BEGIN/SAVEPOINT/ROLLBACK sequences are preserved); YSBASE validation runs one fresh catalog/session per file in `tools/sql_logic_runner.matrix`.
