# M4-T3 — JSON Path, Full-Text Search & Array/Range Types Report

**Date:** 27 Dec 2026
**Task:** m4-t3 — *JSON path (`jsonb_path_query`), full-text search (`tsvector`/`tsquery` with an inverted index), array and range types with the matching operators.*
**Status:** DONE `[VERIFIED]` — unit suite passes, 144/144 PostgreSQL 16.16 differential steps match, CI gate PASS.

## 1. What was built

| Area | Files | Contents |
| :--- | :--- | :--- |
| JSON / JSONPath | `src/sql/jsonpath.matrix` (new) | JSONB canonical text output (PG key order: length then bytewise, `", "`/`": "` separators), `->` `->>` `#>` `#>>` `@>` `<@` `?` `?|` `?&` `\|\|` `-` `@@` `@?`; `jsonb_typeof`, `jsonb_array_length`, `jsonb_build_object`, `jsonb_build_array`, `to_jsonb`, `jsonb_extract_path[_text]`, `jsonb_path_exists`, `jsonb_path_match`, `jsonb_path_query_array`, `jsonb_path_query_first`; JSONPath engine (`$`, `.key`, `."quoted"`, `.*`, `[*]`, `[n]`, `[last]`, `[last-n]`, `[a to b]`, `**`, `? (filter)` with `== != <> < <= > >=`, `&&`, `\|\|`, `!`, `exists(...)`, lax array auto-unwrap) |
| Full-text search | `src/sql/fts.matrix` (new), `src/index/gin.matrix` (new) | `tsvector` / `tsquery` types and literal casts; `to_tsvector`, `to_tsquery`, `plainto_tsquery`, `phraseto_tsquery`; `@@` with `&`, `\|`, `!`, `<->`, parentheses; PG-compatible canonical text (`'cat':2 'mat':6 …`, `'a' & 'b' \| 'c'`, `( 'a' \| 'b' ) & 'c'`); GIN inverted index (`lexeme -> sorted posting list`) built and maintained on INSERT/UPDATE/DELETE |
| Arrays | `src/sql/arrays.matrix` (new) | 1-D `int[]`/`text[]` literals with PG quoting rules, `ARRAY[...]`, `@>` `<@` `&&` `\|\|`, 1-based subscript `a[i]`, `op ANY/ALL (array)`, `unnest` (FROM), `array_length`, `array_upper`, `array_lower`, `array_position`, `array_append`, `array_prepend`, `array_cat`, `array_remove`, `cardinality`, `array_dims`, `array_to_string`, `string_to_array` |
| Ranges | `src/sql/ranges.matrix` (new) | `int4range` / `int8range` (discrete, canonical `[lo,hi)`) and `numrange` (continuous) types, constructors `int4range(lo,hi[,bounds])` etc., `@>` `<@` `&&` `<<` `>>` `&<` `&>` `-|-` `+` `*` `-`, `lower`, `upper`, `isempty`, `lower_inc`, `upper_inc`, `lower_inf`, `upper_inf`, `range_merge` |
| Wiring | `src/sql/lexer.matrix`, `src/sql/parser.matrix`, `src/sql/types.matrix`, `src/catalog/catalog.matrix`, `src/exec/executor.matrix` | New operators (`-> ->> #> #>> @> <@ ? ?\| ?& && @@ @? -\|- << >> &< &>`) with PG precedence (tighter than comparisons, looser than `+`), `ANY` keyword, subscripts, `ARRAY[...]`, FROM/JOIN table functions, `CREATE INDEX ... USING GIN (col)`; type OIDs 3614/3615/3904/3906/3926; canonical coercion for jsonb/tsvector/tsquery/ranges/arrays; `pg_type` and `pg_indexes` (`USING <method>`) updates; executor operator dispatch, table functions (`jsonb_path_query`, `jsonb_array_elements[_text]`, `jsonb_object_keys`, `unnest`), and GIN index hint for `WHERE col @@ const_tsquery` |
| Tests / tooling | `tests/test_sql_json_fts_types.matrix` (new), `tools/pg_diff/json_fts_types.py` (new) | 270 assertions; PG16 differential driver (5 scenarios) |

## 2. JSON path

* `jsonb` values are stored in canonical text form; every cast/operation re-canonicalises with PostgreSQL jsonb rules: object keys sorted by `(length, bytewise)`, `", "` and `": "` separators, JSON string escaping.
* JSONPath supports `$`, `.key`, `."quoted"`, `.*`, `[*]`, `[n]`, `[last]`, `[last-n]`, `[lo to hi]`, `**` (recursive descent, root included), and filters `? (...)` with comparisons, `&&`, `||`, `!`, parentheses, `exists(path)`, and `@`-relative paths (`@.a.b`, `@[*]`, `@[n]`). Lax-mode array auto-unwrap matches PG (`$.a ? (...)` on an array tests each element).
* Set-returning functions (`jsonb_path_query`, `jsonb_array_elements`, `jsonb_array_elements_text`, `jsonb_object_keys`, `unnest`) are usable in `FROM`/`JOIN` with aliases; calling them in a scalar expression returns a deterministic `0A000`.
* Invalid JSON → `22P02`; invalid JSONPath syntax → `42601`; `jsonb_array_length` on non-array and deleting an object key by integer → `22023`.

## 3. Full-text search and inverted index

* Tokenisation implements the PostgreSQL **`simple`** configuration: lowercase maximal alphanumeric runs, no stemming, no stopwords. `to_tsvector('simple', text)` and `to_tsvector(text)` both use it.
* `tsvector` canonical form matches PG simple output (`'cat':2 'mat':6 'on':4 'sat':3 'the':1,5`); `tsquery` canonical form matches PG (`'cat' & 'sat'`, `!'cat'`, `'a' <-> 'b'`, `( 'a' | 'b' ) & 'c'`).
* `@@` evaluates `&` (position intersection), `|` (position union), `!` (document-level negation) and `<->` (adjacent positions); both `tsvector @@ tsquery` and `tsquery @@ tsvector` are accepted.
* **GIN inverted index**: `CREATE INDEX name ON table USING GIN (tsvector_col)` builds `lexeme -> sorted slot list` postings (non-tsvector column or unknown access method → `42704`). Postings are updated on INSERT, UPDATE, DELETE. For `WHERE ... AND col @@ const_tsquery` the executor asks the index for candidate slots (`&`/`<->` intersect postings, `|` unions; `!` falls back to a full scan) and loads only those rows; the full WHERE predicate still verifies phrase positions.
* Introspection: `pg_type` lists `tsvector`/`tsquery`/range OIDs; `pg_indexes.indexdef` reports `USING gin` / `USING btree` (PG format).

## 4. Arrays and ranges

* Arrays: 1-D only, PG literal syntax with backslash-escaped quoting; canonical output matches PG (`{a,"b c","d\"e","",NULL}`). `ANY`/`ALL` follow SQL three-valued NULL semantics (a NULL element yields NULL when no row satisfies the comparison).
* Ranges: `int4range`/`int8range` canonicalise to `[lo,hi)` (inclusive upper bound increments, exclusive lower bound increments, equal bounds → `empty`); `numrange` keeps bound flags. `lo > hi` → `22000`; non-contiguous union / split difference → `22000`; malformed literal → `22P02`. `lower`/`upper` are overloaded: range argument returns the bound, text argument returns lower/upper-cased text (value-shape dispatch).

## 5. Verification evidence

### 5.1 Unit suite `[VERIFIED]`

`tests/test_sql_json_fts_types.matrix` → `SQL_M4_T3_TESTS_OK` (270 assertions): jsonb canonicalisation and every operator/function, JSONPath queries/filters/errors/table functions, FTS formatting and matching, GIN index build/lookup/update/delete and executor queries, array operators/subscripts/ANY-ALL/functions/unnest, range constructors/operators/functions/errors, cached AST re-execution.

### 5.2 PostgreSQL 16 differential `[MEASURED]`

`python tools/pg_diff/json_fts_types.py` against `postgres:16-alpine` (PostgreSQL 16.16): **144 / 144 steps matched, 0 diverged** (`docs/benchmarks/results/sql/m4_t3_pg16_diff.json`).

| Scenario | Steps | Matched | What is compared |
| :--- | ---: | ---: | :--- |
| `jsonb_ops` | 33 | 33 | canonical output, `-> ->> #> #>> @> <@ ? ?| ?& \|\| -`, functions, `22P02`/`22023` |
| `jsonpath` | 23 | 23 | query/query_array/query_first/exists/match, filters, `**`, ranges, table functions, `42601` |
| `fts_gin` | 35 | 35 | `to_tsvector('simple', …)`, `to_tsquery`/`plainto`/`phraseto`, `@@`, GIN index queries after INSERT/UPDATE/DELETE, `42601` |
| `arrays` | 26 | 26 | literals/quoting, `@> <@ && \|\|`, subscripts, `ANY`/`ALL` NULL semantics, functions, `unnest`, `42809`/`42883` |
| `ranges` | 27 | 27 | constructors/casts/canonicalisation, all operators, bound functions, `22000`/`22P02` |

### 5.3 CI gate `[VERIFIED]`

See `docs/benchmarks/ci/2026-12-27-m4-t3-r2/ci_gate_report.md` — **overall PASS, 8/8 gates**: platform boundary PASS, engine build PASS, **25/25 AOT suites passed**, fuzz smoke PASS, harness smoke PASS, static gate PASS (max complexity 196, 0 blocking), coverage PASS (**src 52.29% / core 75.82%**), 7 driver checks PASS. (The earlier `docs/benchmarks/ci/2026-12-27-m4-t3/` run is kept as history: it failed the Python driver 0A000 probe, which still expected `to_tsvector` to be unsupported; the probe now uses `ts_rank`.)

## 6. Documented divergences and limits

| Item | Behaviour | Rationale / note |
| :--- | :--- | :--- |
| No static value types | operator dispatch uses value shape (JSON text vs `{...}` array vs numeric range); `'5'::jsonb \|\| '6'::jsonb` falls back to text concat `"56"`; plain text that looks like a range takes part in range ops | executor values are untyped Spidr scalars; canonical JSON uses `", "` so it never collides with numeric range text |
| JSONB numeric formatting | `1.50` normalises to `1.5`, exponent forms normalise; `1.0` prints `1.0` | values pass through Spidr `json_parse` floats |
| JSONPath subset | lax mode only (no `strict`/`lax` prefix), no `like_regex`, `.size()`, datetime methods, variables, or filters inside filters; set-returning `jsonb_path_query` only in `FROM` | deterministic 42601 for unsupported syntax |
| FTS configuration | only the `simple` tokenizer; 1-arg `to_tsvector(text)` uses `simple` (PG defaults to `english` with stemming/stopwords); `_`/`-` split tokens instead of PG's compound tokens; no weights `A-D`, no prefix `:*`, no `ts_rank`/`ts_headline` | `to_tsvector('simple', …)` matches PG exactly |
| FTS negation | `!` is evaluated at document level; phrase queries through GIN use posting intersection as a superset and the executor re-checks positions | correct results; `!` queries do a full scan |
| Arrays | 1-D only (multi-dim → `0A000`); integer-looking elements are treated as integers (text[] numeric strings included); no array slices | value-shape typing |
| Ranges | only `int4range`, `int8range`, `numrange`; `daterange`/`tsrange`/`tstzrange` → `0A000`; float bounds may drop trailing zeros | discrete date arithmetic out of scope for v1.x |

## 7. Reproduce

```sh
spid3r run tests/test_sql_json_fts_types.matrix                  # SQL_M4_T3_TESTS_OK
python tools/pg_diff/json_fts_types.py                         # 144/144 matched PostgreSQL 16.16
python tools/ci_gate.py --artifacts-dir docs/benchmarks/ci/2026-12-27-m4-t3
```
