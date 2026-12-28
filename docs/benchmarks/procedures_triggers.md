# M4-T2 — Procedural, Trigger & Updatable-View Layer Report

**Date:** 27 Dec 2026
**Task:** m4-t2 — *Procedural and trigger layer: `CREATE FUNCTION`/`PROCEDURE` in a sandboxed Spid3r dialect with resource budgets, `BEFORE/AFTER/INSTEAD OF` triggers, views with `CHECK OPTION`.*
**Status:** DONE `[VERIFIED]` — unit suite passes, 112/112 PostgreSQL 16.16 differential steps match, CI gate PASS.

## 1. What was built

| Area | Implementation |
| :--- | :--- |
| Lexer / parser | `src/sql/lexer.matrix` (`FUNCTION`, `PROCEDURE`, `TRIGGER`, `RETURNS`, `LANGUAGE`, `SPID3R`, `CALL`, `EXECUTE`, `BEFORE`, `AFTER`, `INSTEAD`, `EACH`, `STATEMENT`, `WHILE`, `LET`, `RETURN`, `RAISE`, `NOTICE`, `EXCEPTION`, `OPTION`, `CASCADED`, `REPLACE`, dollar-quoted bodies); `src/sql/parser.matrix` — `parse_create_function`, `parse_create_trigger`, `parse_proc_block` / `parse_proc_stmt` / `parse_proc_body`, `CALL`, `DROP FUNCTION/PROCEDURE/TRIGGER`, `CREATE [OR REPLACE] VIEW ... WITH [LOCAL\|CASCADED] CHECK OPTION` |
| Catalog | `src/catalog/catalog.matrix` — function/procedure registry (`create_function`, `drop_function`, `get_function`), ordered trigger registry (`create_trigger`, `drop_trigger`, `triggers_for`), shared recursion counter (`proc_depth`/`inc`/`dec`), views carry `check_option`; introspection: `pg_catalog.pg_proc` (user functions/procedures, `prokind` `f`/`p`), `pg_catalog.pg_trigger` (`oid`, `tgrelid`, `tgname`, `tgenabled`), `pg_tables.hastriggers`, `information_schema.routines` |
| Executor | `src/exec/executor.matrix` — sandboxed interpreter (`ex_proc_run`, `ex_proc_tick`, `ex_proc_state_new`), invocation with budgets/depth (`ex_invoke_user_fn`, `ex_call_function`), trigger dispatcher (`ex_fire_triggers`), view DML router (`ex_exec_view_dml`), automatic view DML (`ex_view_auto_insert/update/delete`, `ex_view_check_row`), row triggers wired into the INSERT / UPDATE / DELETE paths, statement-level triggers, `CREATE/DROP FUNCTION|PROCEDURE|TRIGGER`, `CALL`, view `CHECK OPTION` plumbed through `create_view` |
| Runner / differential tooling | `tools/sql_batch_runner.matrix` (line-oriented batch SQL runner emitting JSON per statement), `tools/pg_diff/procedures_triggers.py` (YSBASE vs `postgres:16-alpine` differential driver) |
| Tests | `tests/test_sql_procedures_triggers.matrix` (`SQL_M4_T2_TESTS_OK`, 195 assertions), `tests/test_sql_parser_surface.matrix` (`SQL_PARSER_SURFACE_OK`, parser surface + error paths, 93.1% of `parser.matrix` lines in one suite) |

## 2. Sandboxed Spid3r dialect

Bodies are parsed at `CREATE` time (syntax errors surface at DDL, `42601`) and executed by a purpose-built interpreter — **no OS, file, network, or native calls exist in the dialect**.

```
LET x = expr;                 -- declare local
SET x = expr;                 -- assign local (also `x = expr`)
SET new.col = expr;           -- rewrite NEW row in BEFORE row triggers
IF cond { ... } ELSE { ... }  -- ELSE IF nests as ELSE { IF ... }
WHILE cond { ... }
RETURN [expr];
RAISE NOTICE expr;            -- collected, execution continues
RAISE EXCEPTION expr;         -- aborts with SQLSTATE P0001
INSERT / UPDATE / DELETE ...; -- SQL DML executed with the procedure env in scope
```

* Parameters and locals are visible inside embedded SQL (`INSERT INTO t VALUES (k, m)`), and `NEW`/`OLD` fields are visible as `new.col` / `old.col`.
* User functions are first-class scalar functions in expressions: `SELECT f(1) + f(2)`, nested calls, recursion, and calls from other bodies.
* `LANGUAGE spid3r` (or `sql`) is accepted; any other language → `0A000`.
* Functions/procedures are name-keyed (single signature per name, no argument-type overloading).

### Resource budgets (deterministic)

| Budget | Limit | SQLSTATE |
| :--- | :--- | :--- |
| Interpreter steps (per call) | `PROC_MAX_STEPS = 10,000` | `54001` |
| Wall-clock time (per call) | `PROC_MAX_MS = 5,000` (checked every 16 steps) | `57014` |
| Recursion depth (nested calls / trigger chains) | `PROC_MAX_DEPTH = 16` | `54001` |
| Query budget (`statement_timeout`, `work_mem`, cancel flag) | sampled every 16 steps via `budget.check_batch` | `57014` / `53200` |

Verified by `m4_spin` (infinite loop → `54001`), `m4_inf` (unbounded recursion → `54001`), `m4_trg_loop` (trigger recursion → `54001`), and bounded `m4_sum(100)` / `m4_countdown(10)` returning normally.

## 3. Triggers

* `CREATE TRIGGER name BEFORE|AFTER|INSTEAD OF ev [OR ev ...] ON relation [FOR EACH ROW|STATEMENT] [WHEN (cond)] EXECUTE FUNCTION|PROCEDURE fn()`; `DROP TRIGGER [IF EXISTS] name ON relation`.
* **Row triggers** fire per affected row: `BEFORE INSERT/UPDATE/DELETE` (may rewrite `NEW` or `RETURN NULL` to veto), `AFTER INSERT/UPDATE/DELETE` (see final row; `OLD` and `NEW` for UPDATE). `WHEN` is evaluated against `NEW`/`OLD` before the body runs.
* **Statement triggers** fire once per statement (even when 0 rows match), before/after row work; allowed on tables and views (PG16 parity).
* **INSTEAD OF row triggers** on views replace automatic view DML; the trigger return value is ignored (row always counted, PG16 parity).
* Triggers fire in creation order; multiple triggers per event/timing are supported.
* Trigger DDL validation matches PG16 SQLSTATEs: BEFORE/AFTER row trigger on a view → `42809`; INSTEAD OF on a table → `42809`; INSTEAD OF `FOR EACH STATEMENT` → `0A000`; missing function or procedure passed as trigger function → `42883`; trigger function with declared arguments → `42P13`; duplicate trigger → `42710`.

## 4. Views and CHECK OPTION

* `CREATE [OR REPLACE] VIEW v AS SELECT ... [WITH [LOCAL|CASCADED] CHECK OPTION]`.
* Simple single-table views (plain columns or `*`, optional WHERE) are automatically updatable:
  * `INSERT` maps view columns to base columns by name (including reordered projection lists), previews the base row with defaults, and rejects rows failing the view predicate with `44000`.
  * `UPDATE` only touches rows visible through the view, rejects moves out of the view with `44000`.
  * `DELETE` only deletes rows visible through the view.
  * Unknown view column → `42703`; non-updatable view (join/aggregate/DISTINCT/limit/nested view) without INSTEAD OF trigger → `55000`.
* Views with `INSTEAD OF` triggers route INSERT/UPDATE/DELETE through the trigger with `NEW`/`OLD` populated from the view's columns.

## 5. Verification evidence

### 5.1 Unit suite `[VERIFIED]`

`tests/test_sql_procedures_triggers.matrix` → `SQL_M4_T2_TESTS_OK` (195 assertions): scalar functions (coercion, `OR REPLACE`, arity, DDL-time body validation, language rejection, DROP), procedures (`CALL`, loops, IF/RAISE, kind mismatches), budgets, row/statement triggers (rewrite, veto, `WHEN`, creation order, old/new audit, update guard, delete veto, recursion guard, DDL errors, DROP), views (`CHECK OPTION` insert/update/delete, NULL predicate, reordered columns, narrow view `42703`, join view `55000`, replace/drop), INSTEAD OF triggers, catalog introspection, cached AST re-execution.

### 5.2 PostgreSQL 16 differential `[MEASURED]`

`python tools/pg_diff/procedures_triggers.py` against `postgres:16-alpine` (PostgreSQL 16.16): **112 / 112 steps matched, 0 diverged** (`docs/benchmarks/results/sql/m4_t2_pg16_diff.json`).

| Scenario | Steps | Matched | What is compared |
| :--- | ---: | ---: | :--- |
| `views_check_option` | 26 | 26 | view DDL, automatic INSERT/UPDATE/DELETE, `CHECK OPTION`/`LOCAL`, `44000`/`42703`/`55000`, result rows, command tags |
| `triggers_dml` | 62 | 62 | BEFORE/AFTER/INSTEAD OF row + statement triggers, `NEW` rewriting, veto, `WHEN`, audit rows, trigger DDL errors, DROP TRIGGER, statement triggers on views |
| `procedures_functions` | 24 | 24 | scalar function results, loop/IF logic, procedure side effects, `CALL`, `RAISE`, kind-mismatch `42809`, duplicate `42723`, `OR REPLACE`, DROP tags, error SQLSTATEs |

Trigger/procedure bodies are written in each engine's own dialect (Spid3r sandbox vs PL/pgSQL); all SQL-level DML/DDL, result rows, command tags and SQLSTATE codes are compared verbatim.

### 5.3 CI gate `[VERIFIED]`

See `docs/benchmarks/ci/2026-12-27-m4-t2-r2/ci_gate_report.md` — **overall PASS, 8/8 gates**: platform boundary PASS, engine build PASS, **24/24 AOT suites passed**, fuzz smoke PASS, harness smoke PASS, static gate PASS (max complexity 195, 0 blocking), coverage PASS (**src 49.72% / core 73.88% / sql 86.81%** — `test_sql_parser_surface` alone covers 93.1% of `parser.matrix` lines), 7 driver checks PASS. (The earlier `docs/benchmarks/ci/2026-12-27-m4-t2/` run is kept as history: it failed static complexity and sql coverage before the helper extraction and parser-surface suite.)

Parser hardening done alongside m4-t2 (found while building the parser-surface suite): `DATA` is now a lexer keyword so `ALTER COLUMN ... SET DATA TYPE` parses; `DROP TABLE/VIEW ... CASCADE|RESTRICT` is accepted; `execute_stmt` and `parse_one` were split into helpers to stay under the static-gate complexity ceiling (max 195, `execute_stmt` 189, `parse_one` 183).

## 6. Documented divergences and limits

| Item | Behaviour | Rationale / note |
| :--- | :--- | :--- |
| Body language | Sandboxed Spid3r dialect; `LANGUAGE plpgsql` → `0A000` | no arbitrary code execution in v1.x |
| No `SELECT ... INTO` / exception blocks / `FOR` loops | only `LET/SET/IF/WHILE/RETURN/RAISE` + DML | deterministic, bounded interpreter |
| No function overloading | one signature per function/procedure name | name-keyed catalog; PG overloads by argument types |
| No `void`/`trigger` pseudo-types | trigger functions declare a scalar `RETURNS` type; return value ignored except BEFORE-row `NULL` = veto | type registry has no pseudo-types |
| `MERGE` / `INSERT ... ON CONFLICT DO UPDATE` | do not fire row triggers | plain INSERT/UPDATE/DELETE paths are trigger-aware; documented gap |
| Statement atomicity on mid-statement trigger error | rows changed before the error remain unless inside explicit `BEGIN ... ROLLBACK` | engine-wide statement-atomicity gap (not trigger-specific) |
| `UPDATE OF column` trigger syntax | not parsed | only `INSERT`/`UPDATE`/`DELETE` events |
| `ALTER TRIGGER ... ENABLE/DISABLE` | not supported | drop/recreate |
| View auto-DML scope | single-level simple views only; nested views → `55000`; `RETURNING` on view UPDATE/DELETE and INSTEAD OF DML returns no rows | PG supports nested auto-updatable views and RETURNING through views |
| `pg_trigger` columns | minimal subset (`oid`, `tgrelid`, `tgname`, `tgenabled`) | introspection parity is column-subset only |
| `WHEN` on statement triggers | intended for row triggers (no `NEW`/`OLD` in scope) | PG restricts WHEN to row triggers |
| Trigger time budget | wall-clock 5 s per call → `57014` (step cap → `54001`) | deterministic step cap is the primary bound |

## 7. Reproduce

```sh
spid3r run tests/test_sql_procedures_triggers.matrix                 # SQL_M4_T2_TESTS_OK
python tools/pg_diff/procedures_triggers.py                        # 112/112 matched PostgreSQL 16.16
python tools/ci_gate.py --artifacts-dir docs/benchmarks/ci/2026-12-27-m4-t2-r2
```
