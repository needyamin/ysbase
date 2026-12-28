# M4-G2 — Analytics & Procedural Differential Gate (PostgreSQL 16)

- **Date:** 2026-12-28
- **Gate:** M4-G2 — "Window, recursive CTE, trigger and procedure workloads match PostgreSQL 16 results on the differential corpus, with every intentional divergence documented."
- **Verdict:** **MET** `[VERIFIED]` (198/198 differential steps matched PostgreSQL 16.16; 6 intentional divergences documented)
- **Differential corpus:** `tools/pg_diff/analytics_gate.py` → `docs/benchmarks/results/sql/m4_g2_pg16_diff.json`
- **Gate checker:** `tools/gates/sql_analytics_gate.py` → `docs/benchmarks/results/sql/m4_g2_gate.json` (`M4_G2_GATE_OK`)

## Criterion 1 — Workloads match PostgreSQL 16 `[MEASURED]`

The same logical workload runs on YSBASE (`tools/sql_batch_runner.matrix`, AOT built, one fresh catalog/session per scenario) and on PostgreSQL 16.16 (`postgres:16-alpine`, one fresh database per scenario, `psql -v VERBOSITY=verbose -v ON_ERROR_STOP=1`). Every step compares result rows (including NULLs and row order), command tags and — for failing steps — SQLSTATE codes. Procedural/trigger bodies are written in each engine's own dialect (sandboxed Spid3r for YSBASE, PL/pgSQL/SQL for PostgreSQL); all SQL-level DDL/DML, results, tags and SQLSTATEs must be identical.

| Workload area | Steps | Matched | Diverged | Coverage |
| :--- | ---: | ---: | ---: | :--- |
| `window_workloads` | 29 | **29** | 0 | `ROW_NUMBER`/`RANK`/`DENSE_RANK` with ties and NULLS FIRST/LAST, `SUM`/`COUNT`/`AVG`/`MIN`/`MAX` over partitions, default peer-aware `RANGE` frame, `ROWS` frames (1–2 PRECEDING/FOLLOWING, CURRENT ROW, UNBOUNDED), `LAG`/`LEAD` with offsets/defaults, `FIRST_VALUE`/`LAST_VALUE`/`NTH_VALUE`, expressions as window arguments, two windows per query, `ORDER BY` window alias, aggregate over window subquery, filter/limit/offset before/after windows, join + window, empty input |
| `recursive_cte_workloads` | 28 | **28** | 0 | `UNION ALL` and `UNION` dedup, descending recursion, factorial/fibonacci/string growth, org hierarchy with depth/path/level, cyclic graph reachability (dedup) and bounded walks, weighted walks with cost bound, min-hops aggregate, column alias list, mixed non-recursive + recursive CTEs, recursive joined with base table, aggregate/limit/offset/group-by over recursive result, outer and recursive-term filters, multiple anchors, recursive CTE in derived table, CTE referenced twice |
| `trigger_workloads` | 87 | **87** | 0 | BEFORE INSERT normalization/default/validation (multi-trigger, created out of name order), AFTER INSERT row/statement audit + stats counters, `WHEN` condition, nested trigger (ledger insert → stats update), BEFORE UPDATE guard (`RAISE EXCEPTION`), AFTER UPDATE row/statement, BEFORE DELETE veto, AFTER DELETE row/statement, multi-row INSERT/UPDATE with mid-statement failure (atomic), 0-row statement triggers, INSTEAD OF INSERT/UPDATE/DELETE on a view (incl. base-table trigger veto), trigger DDL SQLSTATE parity (42710, 42809, 0A000, 42883, 42704), DROP TRIGGER |
| `procedure_workloads` | 54 | **54** | 0 | SQL/PL/pgSQL-style functions (arithmetic, NULL args, `WHILE` loops, `IF`/`ELSE`, nested calls, recursion), table-reading/table-writing functions, procedures with DML and loops, `CALL`, `RAISE NOTICE`, `RAISE EXCEPTION` (`P0001`), mid-procedure failure rollback (statement atomicity), functions used in SELECT/WHERE/UPDATE, duplicate/replace/drop DDL, error SQLSTATEs (42883, 42809, 0A000, 42723), infinite recursion (54001 on both engines) |
| **Total** | **198** | **198** | **0** | `all_matched = true` |

Reproduce: `python tools/pg_diff/analytics_gate.py` (requires Docker with `postgres:16-alpine`; rebuilds `build/sql_batch_runner.exe` when any `src/**/*.matrix` is newer).

### Defects found by the differential corpus and fixed in M4-G2 `[VERIFIED]`

1. **Statement-level atomicity was missing** (`src/exec/executor.matrix`): a statement that failed part-way (BEFORE/AFTER trigger `RAISE EXCEPTION` on row 2 of a multi-row INSERT/UPDATE, or a procedure that inserts then raises) left earlier row changes of that statement committed in autocommit mode, and CDC records from a failed statement could be appended. PostgreSQL makes every statement atomic. Fix: `execute_stmt` is now a thin wrapper around `ex_execute_stmt_core`; the outer statement runs with `in_tx=true` so every mutation path records undo entries and buffers CDC records (`ex_cdc_emit`), then on success the wrapper commits (flushes CDC, clears undo) and on error reverts to the statement mark (`ex_undo_to` + `ex_stmt_trim_cdc`). Works in autocommit and inside explicit transactions (prior transaction work survives; the failed statement's partial changes do not; DDL remains non-transactional).
2. **Trigger firing order was creation order** (`src/catalog/catalog.matrix`): PostgreSQL 16 fires same-event triggers in alphabetical order by trigger name. `triggers_for` now returns matching triggers sorted by name (insertion sort). Covered by the `acc_b1_norm` / `acc_b2_tag` / `acc_b3_tag` chain created out of alphabetical order: PostgreSQL and YSBASE both produce status `openAB`.
3. **Recursive CTE as the left side of a JOIN crashed** (`index 2 out of bounds for length 2`): `ex_apply_joins` appended join columns in place to the FROM source's `cols` array, which for a recursive CTE aliases the shared working-table `cols` array; after iteration 1 the CTE column list grew while working rows did not. Fix: `ex_apply_joins` copies the source column list into `cols_out` before appending join columns.
4. **Recursive CTE with several non-recursive arms looped forever**: the parser builds nested UNION nodes; the old handler split only the top-level `left`/`right`, so `SELECT 1 UNION ALL SELECT 5 UNION ALL SELECT n + 1 ...` treated a constant arm as the recursive term. Fix: `ex_union_flatten` flattens all UNION arms and `ex_sel_refs_table` classifies the arm that reads the CTE table as the recursive term; the remaining arms form the anchor (with CTE column aliases applied, including the no-recursive-reference plain-UNION fallback).

Regression suite: `tests/test_sql_analytics_gate.matrix` (`SQL_M4_G2_TESTS_OK`) covers statement atomicity for INSERT/UPDATE/CALL, explicit-transaction statement rollback, CDC records discarded on failed statements, alphabetical trigger firing order, multi-anchor recursive CTEs (`UNION ALL` and `UNION`), recursive CTE on the left side of a JOIN and cached-AST re-execution.

## Criterion 2 — Every intentional divergence documented `[VERIFIED]`

`tests/sql_known_divergences.json` (schema `ysbase.m4_g2_divergences/1`, checked by `tools/gates/sql_analytics_gate.py`):

| ID | Area | Severity | Divergence | Corpus handling |
| :--- | :--- | :---: | :--- | :--- |
| M4G2-DIV-01 | `procedural_dialect` | P3 | Sandboxed Spid3r procedural dialect (`LANGUAGE spid3r`, `RETURNS INT` trigger functions, `RETURN NULL` veto) instead of PL/pgSQL/SQL; `LANGUAGE plpgsql` → `0A000` | Per-engine bodies; SQL-level results/tags/SQLSTATEs match 198/198 |
| M4G2-DIV-02 | `resource_budgets` | P3 | Deterministic budgets: 10,000 steps → `54001`, 5,000 ms → `57014`, recursion depth 16 → `54001`; PostgreSQL runs unbounded | Infinite recursion matches PostgreSQL `54001` in the corpus; step/time budgets are not comparable |
| M4G2-DIV-03 | `unsupported_analytics` | P3 | `0A000` for `NTILE`, `PERCENT_RANK`, `CUME_DIST`, `GROUPS` frames, `RANGE` numeric offsets, frame `EXCLUDE`, window functions over GROUP BY/aggregate queries | Only the supported surface is in the matched corpus; unsupported probes listed in `docs/SQL_COMPATIBILITY_MATRIX.md` |
| M4G2-DIV-04 | `function_overloading` | P3 | Routines are keyed by name only; overload by parameter type rejected `42723` | Distinct names in corpus; duplicate-name parity (`42723`) is matched |
| M4G2-DIV-05 | `error_reporting` | P3 | Errors compared by SQLSTATE (message text is YSBASE-specific); `RAISE NOTICE` payload not compared (PG sends it on the notice channel) | Failing steps compare SQLSTATE; NOTICE steps compare tag and rows |
| M4G2-DIV-06 | `recursive_type_checking` | P3 | Recursive CTE arms are not required to have identical column types (dynamic value-shape typing); PostgreSQL raises `42804` for int vs bigint | Corpus anchors explicitly typed (`CAST(... AS INT8)`) so every query is valid PostgreSQL |

No open P0/P1 divergence exists; all six entries are intentional, bounded P3 policies.

## Gate summary artifact

`docs/benchmarks/results/sql/m4_g2_gate.json` (generated by `tools/gates/sql_analytics_gate.py`):

```json
{
  "gate": "M4-G2",
  "overall": "PASS",
  "checks": [
    {"name": "differential_corpus", "pass": true, "detail": "scenarios=4/4 missing=[] steps=198 matched=198 diverged=0 all_matched=True min_steps=150"},
    {"name": "divergences_documented", "pass": true, "detail": "entries=6 areas=['error_reporting', 'function_overloading', 'procedural_dialect', 'recursive_type_checking', 'resource_budgets', 'unsupported_analytics'] missing_areas=[] problems=0"}
  ]
}
```

## CI evidence

- CI gate run `docs/benchmarks/ci/2026-12-28-m4-g2/`: **9/9 gates PASS** — 30/30 AOT suites (including new `tests/test_sql_analytics_gate.matrix`), fuzz smoke, harness smoke, static PASS (0 diagnostics, max complexity 199, 316 strict-types advisory), coverage src 60.41% / core 80.04% / sql 83.78% / storage 70.65% / txn 69.08% / crypto 87.92% / repl 81.15% / backup 93.86%, `sql_corpus` gate PASS (459 cases, 457 pass, 2 known_diff, 0 fail, strict 99.56%, declared 100.00%), 7 driver checks. See `ci_gate_report.md`.

## Notes and limits

- The matched corpus covers the declared SQL:2023 analytics subset and the sandboxed procedural/trigger layer; the `0A000` surface listed in `docs/SQL_COMPATIBILITY_MATRIX.md` (window over GROUP BY, `GROUPS`, `RANGE` numeric offsets, `EXCLUDE`, `NTILE`/`PERCENT_RANK`/`CUME_DIST`, `LANGUAGE plpgsql`, overloads) is intentionally out of scope and rejected deterministically.
- Statement-level atomicity now covers DML and query side effects (including triggers, procedures/functions and CDC buffering); DDL inside an explicit transaction is still not rolled back (engine-wide pre-existing limit).
- Statement execution now records undo entries for the duration of each statement (cleared on success), a small memory/CPU cost in autocommit mode; no benchmark claim is made for this overhead.
- Recursive CTE bounds remain deterministic: 10,000 iterations / 1,000,000 rows → `54001` (PostgreSQL has no such bound; a non-terminating recursive query is stopped by cancellation).
- No ISO/FIPS/CC certification or official TPC result is claimed.
