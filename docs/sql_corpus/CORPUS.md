# YSBASE SQL Logic / Conformance Corpus (M4-T8)

`tests/sql_corpus/*.slt` is a SQLite **sqllogictest-style** corpus that runs
against YSBASE's SQL engine and is published pass/fail by feature area with an
explicit known-diff list. It is integrated into the CI gate as the
`sql_corpus` gate.

## Format

```
# area: expressions
# baseline: pg16
# description: ...

# case: expr_arith_basic
query IIIII
SELECT 5 / 2, -5 / 2, 5 % 2, 2 + 3 * 4, 7 * 2 - 3
----
2	-2	1	14	11

# case: expr_div_zero
statement error 22012
SELECT 7 / 0

# case: dml_insert_multi
statement ok
INSERT INTO t (id, name) VALUES (1, 'a')
```

- `statement ok` — statement must succeed.
- `statement error <SQLSTATE>` — statement must fail with that 5-char SQLSTATE.
- `query <types> [rowsort]` — statement returns rows; `<types>` has one letter
  per column: `I` integer, `R` real (compared with 1e-6 relative tolerance),
  `T` text (exact), `B` boolean (`true`/`false`). Columns and rows are TAB
  separated; `NULL` is `NULL`; an empty text value is `(empty)`. `rowsort`
  compares rows as a multiset (for set operations / unordered results).
- Comments start with `#`. File-level directives: `# area:`, `# baseline:`,
  `# description:`. Per-case directives (before the record): `# case: <id>`
  (default id `<file>:<n>`), `# baseline: pg16|ysbase`, `# reason: ...`.
- One `.slt` file is one connection: statements in a file run in order against
  one fresh catalog/session.

## Baseline and known diffs

- `pg16` (default): the expected result is PostgreSQL 16.16 semantics.
  `tools/sql_corpus_pg_check.py` executes every `pg16` case against
  `postgres:16-alpine` (one psql session per file) and requires the corpus
  expectation to match PostgreSQL exactly (rows, tags, SQLSTATE); the result
  is published in `docs/sql_corpus/pg16_validation.json`.
- `ysbase`: YSBASE-native syntax or behaviour with no PostgreSQL 16 baseline
  (`MODE COLUMN`, IVFFlat/HNSW DDL, `LANGUAGE spid3r` routines/triggers,
  `CREATE EXTENSION` boundary, unsupported-feature SQLSTATEs). These cases are
  listed explicitly under `no_pg_baseline` with a reason — never silently
  skipped. They still run in the YSBASE corpus.
- **Known diffs** (`tests/sql_corpus/known_diffs.json`): cases whose corpus
  expectation is the PostgreSQL result but where YSBASE intentionally differs.
  A known-diff case still runs; it is reported as `known_diff` only when the
  actual result matches the documented YSBASE result in the entry. If it starts
  matching PostgreSQL instead it is reported as a **stale** known diff; if it
  matches neither it is a **fail**; an entry with no matching case is an
  **orphan**. Orphan entries and any fail make the gate FAIL.

There are no skipped cases: every case ends as `pass`, `known_diff` or `fail`.

## Running

```
python tools/sql_corpus_runner.py --spid3r ../spid3r/target/release/spid3r.exe
python tools/sql_corpus_pg_check.py          # requires Docker (postgres:16-alpine)
python tools/ci_gate.py --only corpus        # CI gate subset
```

Artifacts:

- `docs/sql_corpus/REPORT.md` / `latest.json` — pass/fail by area, known-diff
  list, stale/orphan entries, failure details.
- `docs/sql_corpus/pg16_validation.json` — PostgreSQL 16.16 validation of the
  `pg16`-baseline expectations and the explicit `no_pg_baseline` list.

## Feature areas

| File | Area |
| :--- | :--- |
| `expressions.slt` | arithmetic, NULL 3VL, comparisons, CASE, casts, string/coalesce |
| `aggregates.slt` | aggregates, GROUP BY/HAVING, ROLLUP/CUBE/GROUPING SETS |
| `joins.slt` | INNER/LEFT/RIGHT/FULL/CROSS, USING, self/non-equi, NULL keys, LATERAL |
| `subqueries.slt` | scalar/IN/EXISTS (incl. correlated), derived tables, CTEs, WITH RECURSIVE, ANY/ALL |
| `set_ops.slt` | UNION / UNION ALL, ordering and limits |
| `windows.slt` | ranking, partitions, frames, LAG/LEAD, FIRST/LAST/NTH_VALUE, NULL ordering |
| `dml.slt` | INSERT (VALUES / SELECT), UPDATE, DELETE, RETURNING, ON CONFLICT, TRUNCATE, defaults |
| `constraints.slt` | PK/UNIQUE/NOT NULL/CHECK/FK, UNIQUE indexes, generated columns |
| `ddl_views.slt` | ALTER TABLE, views with automatic DML, CHECK OPTION, DROP |
| `transactions.slt` | BEGIN/COMMIT/ROLLBACK, SAVEPOINT/RELEASE/ROLLBACK TO, isolation |
| `merge.slt` | MERGE matched/not-matched/DO NOTHING, double-match guard |
| `jsonb.slt` | jsonb operators/functions, JSONPath table function |
| `fts.slt` | tsvector/tsquery, to_tsvector/tsquery, `@@`, GIN index |
| `arrays.slt` | array literals/operators/functions, ANY/ALL, unnest, array_agg |
| `ranges.slt` | int4range/int8range/numrange operators and functions |
| `errors.slt` | SQLSTATE codes and the documented unsupported-feature boundary |
| `vector_geo.slt` | point/box (pg16), vector type + IVFFlat/HNSW, geodistance (ysbase) |
| `columnar.slt` | MODE COLUMN parity with row semantics (ysbase) |
| `procedural.slt` | LANGUAGE spid3r functions/procedures, triggers, budgets (ysbase) |

## Adding cases

1. Add the case to the matching `.slt` file (or a new file with `# area:`).
2. If it is PostgreSQL-compatible, leave `# baseline: pg16` and verify with
   `python tools/sql_corpus_pg_check.py`; fix the expectation until PG matches.
3. Run `python tools/sql_corpus_runner.py`. If YSBASE fails:
   - fix the engine if the feature is declared supported (add a regression case
     here), or
   - add an explicit `known_diffs.json` entry with the documented YSBASE result,
     severity and reason, and document the limit in
     `docs/SQL_COMPATIBILITY_MATRIX.md`.
4. Never delete or weaken a case just to make the gate pass; publish the gap.
