# YSBASE SQL Logic / Conformance Corpus Report

- **Generated:** 2026-12-28T19:52:49Z
- **Corpus:** `tests/sql_corpus/*.slt` (20 files)
- **Cases:** 488 — **pass 486**, **known_diff 2**, **fail 0**
- **Strict pass rate** (pass / all cases): **99.59%**
- **Declared pass rate** (pass / (all - known_diff)): **100.00%**
- **Known-diff list:** `tests/sql_corpus/known_diffs.json` — orphan entries: 0, stale entries: 0

## Pass / fail by feature area

| Area | Cases | Pass | Known diff | Fail |
| :--- | ---: | ---: | ---: | ---: |
| `aggregates` | 25 | 25 | 0 | 0 |
| `arrays` | 16 | 16 | 0 | 0 |
| `columnar` | 17 | 17 | 0 | 0 |
| `constraints` | 33 | 33 | 0 | 0 |
| `ddl_views` | 38 | 38 | 0 | 0 |
| `dml` | 27 | 27 | 0 | 0 |
| `errors` | 18 | 17 | 1 | 0 |
| `expressions` | 34 | 33 | 1 | 0 |
| `fts` | 18 | 18 | 0 | 0 |
| `joins` | 25 | 25 | 0 | 0 |
| `jsonb` | 18 | 18 | 0 | 0 |
| `merge` | 13 | 13 | 0 | 0 |
| `phase3_enterprise` | 32 | 32 | 0 | 0 |
| `procedural` | 36 | 36 | 0 | 0 |
| `ranges` | 12 | 12 | 0 | 0 |
| `set_ops` | 11 | 11 | 0 | 0 |
| `subqueries` | 28 | 28 | 0 | 0 |
| `transactions` | 32 | 32 | 0 | 0 |
| `vector_geo` | 35 | 35 | 0 | 0 |
| `windows` | 20 | 20 | 0 | 0 |

## Known diffs (explicit, intentional divergences from the reference)

| Case | Area | Severity | Summary | Ref |
| :--- | :--- | :---: | :--- | :--- |
| `err_unknown_function` | `errors` | P3 | Unknown / unsupported functions return 0A000 (unsupported) instead of PostgreSQL 42883 (undefined_function) | docs/SQL_COMPATIBILITY_MATRIX.md |
| `expr_cast_float_to_int` | `expressions` | P3 | CAST(approximate numeric AS integer) truncates toward zero; PostgreSQL rounds to nearest | docs/SQL_COMPATIBILITY_MATRIX.md |

## Failures

_None._
