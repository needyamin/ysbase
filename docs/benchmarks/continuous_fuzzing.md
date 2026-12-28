# M5-T5 — Continuous Fuzzing (6 targets, corpus management, ≥ 24 h per release)

- **Date:** 2026-12-28
- **Task:** m5-t5 — "Continuous fuzzing for pgwire, SQL parser/planner, WAL, 16 KiB page, Bloom filter and (after M3) RESP3, with corpus management and ≥ 24 h per release on CI hardware."
- **Status:** PARTIAL / **GAP PUBLISHED** `[MEASURED]` harness, 6 real-decoder targets, corpus management, CI smoke gate and a 543.75 s smoke rung; `[TARGET]` the **24 h contiguous release rung has not been run**. `tools/gates/fuzz_gate.py` returns **`M5_T5_RELEASE_PENDING`** (not `M5_T5_GATE_OK`); m5-t5 stays unchecked in `masterplan.html`.

## 1. What was delivered

| Artifact | Purpose |
| :--- | :--- |
| `src/ops/fuzz.matrix` | Fuzzing primitives + real-decoder target executors: `FuzzRng` (Park-Miller LCG, no 64-bit overflow), `fz_fnv1a_hex`, `fz_norm` (signature normaliser: digits → `#`, quoted text → `?`, non-ASCII-class → `?`, capped length), `fz_bucket` / `fz_lenbucket`, byte mutator `fz_mutate_bytes` and text mutator `fz_mutate_text`, CRC repair passes `fz_repair_wal` / `fz_repair_bloom` / `fz_repair_segment`, corpus index row codec, and `fuzz_exec_sql` / `fuzz_exec_wal` / `fuzz_exec_page` / `fuzz_exec_bloom` / `fuzz_exec_pgwire` / `fuzz_exec_resp` (each wrapped in try/catch: a caught runtime error is a `RUNTIME:` signature with `fault=true`, never a worker crash) |
| `tools/reliability/fuzz_seedgen.matrix` | AOT seed-corpus generator producing genuine artifacts per target with the real encoders (`WalWriter`, `segment_write`, `BloomFilter`, pgwire frontend message streams, RESP2/RESP3 command streams) + curated SQL statements |
| `tools/reliability/fuzz_worker.matrix` | AOT fuzz worker (one process per target): load seed + evolved corpus → replay every entry against its recorded signature → deterministic mutation loop → record outcome signatures → save inputs that produce a new signature as new corpus entries → archive runtime-fault inputs (`findings.tsv`) → per-iteration `current.bin`/`current.meta` for crash triage |
| `tools/reliability/fuzz_runner.py` | Runner: builds the worker, drives 6 workers concurrently, samples RSS / fds / threads per worker, applies the stage gates, merges new entries into `index.tsv` + `index.json` (sha256 manifest), archives crash/hang artifacts, writes stage evidence |
| `tools/gates/fuzz_gate.py` | Gate checker: runs the AOT suite, verifies corpus integrity (size + sha256 + manifest digest + no unindexed files), **recomputes** the smoke / 24 h gates from stored per-target results, requires the 24 h rung to be one contiguous run ≥ 86,400 s; writes `docs/benchmarks/results/reliability/m5_t5_gate.json` |
| `tests/test_fuzz_corpus.matrix` | AOT suite (6 groups, 604 lines): primitives, mutation engines, CRC repair + segment hardening, partition BETWEEN regression, real-decoder targets (incl. loopback pgwire/resp), mini-fuzz determinism; prints `M5_T5_TESTS_OK` |
| `tests/fuzz_corpus/` | Seed corpus (71 files): sql 40 (12 lines from `sql_seeds.txt` + 28 curated statements), wal 3, page 3, bloom 3, pgwire 10, resp 12 |
| `docs/benchmarks/results/reliability/fuzz/corpus/` | Evolved corpus: per-target `<fnv>.bin` + `index.tsv` (fnv, sig, sha256, size, origin, iter, stage) + `index.json` (schema `ysbase.m5_t5_corpus/1`, entries, bytes, manifest sha256) |
| `docs/benchmarks/results/reliability/fuzz/smoke.json` | Smoke-stage evidence (schema `ysbase.m5_t5_fuzz_stage/1`) |
| `docs/benchmarks/results/reliability/m5_t5_gate.json` | Gate verdict (`M5_T5_RELEASE_PENDING`) |
| `tools/ci_gate.py` (gate 10 `fuzz_m5`) | Runs a short 6-target smoke (60 iterations / 2 s per target, isolated artifact corpus) on every CI run — continuous fuzzing on every change; the 24 h rung is a release step |

## 2. Targets — what real code the mutated bytes reach

| Target | Real decoder path exercised | Input cap | CRC repair | Seed source |
| :--- | :--- | ---: | :--- | :--- |
| `sql` | `lexer.tokenize` → `parser.parse_sql` → `planner.plan_stmt` → `format_explain` → `part_prune` on a RANGE-partitioned catalog (`fz_ev(ts)` 2 partitions + `fz_t`) | 1 KiB | — (text mutation) | 40 statements (SELECT/CTE/window/join/DDL/TTL/partition/RLS/…), 12 taken from `tests/fuzz_corpus/sql_seeds.txt` |
| `wal` | `wal_scan(path, strict)` **and** `wal_scan(path, recovery)` on a real WAL file written per input | 4 KiB | `fz_repair_wal` (55 % of mutants) | 3 WAL segments produced by `WalWriter` (puts/commits/deletes/checkpoint) |
| `page` | `segment_open` → `scan_all_rows` → `lookup_pk` (9 probes) → `close` on a real 16 KiB-page segment file | 40 KiB | `fz_repair_segment` (60 % of mutants; trailer, page, inner-deflate, Bloom and footer CRCs) | 3 segments from `segment_write`: raw 1-page, raw 2-page, deflate-compressed |
| `bloom` | `bloom_deserialize` → `may_contain` (9 probes) | 4 KiB | `fz_repair_bloom` (55 %) | 3 filters from `BloomFilter` |
| `pgwire` | `wr_read_msg` (≤ 4 messages, header + body length validation) + `wr_read_cstr` over a loopback TCP pair | 1 KiB | — | 10 valid frontend streams: startup, Q, P/B/D/E/S, X, p, d/c/f, SSLRequest |
| `resp` | `RespConn.read_command` (≤ 4 commands) over a loopback TCP pair | 1 KiB | — | 12 RESP2/RESP3 streams: multibulk, inline, pipelined |

## 3. Design

### 3.1 Determinism and signatures
- Mutation stream: Park-Miller LCG seeded per worker (`seed + target index`), so every run is reproducible from `(seed, corpus)`.
- Byte mutator: bit flips, boundary byte/u32 writes, zero/fill runs, in-range copies, inserts, deletes, duplicates, truncation, dictionary token splices, swaps, byte inc/dec; text mutator for SQL (token + char level).
- Outcome signature: normalised, bounded string (`fz_norm`: digits → `#`, quoted strings → `?`, capped length) with coarse count buckets; the signature is a pure function of the input bytes and the decoder, so every corpus entry can be **replayed** and compared with its recorded signature (`replay_sig_diff` must be 0).
- Replay pass runs before fuzzing on every worker: seed corpus first, then evolved entries sorted by name; a signature mismatch is a gate failure.

### 3.2 Corpus management
- Two corpora: read-only seeds (`tests/fuzz_corpus/<target>/`) and the evolved corpus (`docs/benchmarks/results/reliability/fuzz/corpus/<target>/`).
- Retention rule: an input is stored iff its signature has not been seen in this run, it is non-empty, `seen_n < 4000` and `added < max_new` (per-run cap). Stored inputs are named by FNV-1a 32-bit hex (`<fnv>.bin`), so duplicates are impossible.
- `index.tsv` row: `fnv \t sig \t sha256 \t size \t origin \t iter \t stage`. `origin` is `seed:<file>`, `new:<fnv>` or `unindexed` (adopted by the runner if a worker died before flushing `new_entries.tsv`).
- `index.json`: schema, stage, per-target entries / bytes / manifest sha256 (sha256 over the sorted `fnv sha256` lines) — recomputed and checked by the gate; missing files, size/sha256 mismatches or unindexed files are integrity failures.
- Empty inputs (0 bytes) carry no bytes and are skipped by the corpus loader; the worker records their signature as seen without storing a dead corpus entry.
- Crash/hang triage: every iteration writes `current.bin` + `current.meta`; if a worker dies without evidence, the runner archives the last input under `crashes/<stage>_<target>_<sha12>.bin` and records the crash as a gate failure.

### 3.3 Loopback wire targets
`wr_read_msg` and `RespConn.read_command` read from a real socket, so the wire targets create a loopback TCP pair per input (client writes the mutated bytes and closes; server decoder reads ≤ 4 frames/commands). Under sustained pairing Windows ephemeral-port pressure is a harness condition, not a decoder outcome, and is handled in two layers:
1. `fz_loopback_pair` retries the whole pairing (120 × 25 ms) when `tcp_connect` fails;
2. the worker retries a `pair_err` input (900 × 100 ms) and counts `pair_waits`; only an exhausted retry counts as `pair_failures` (worker exits 1, target fails, gate recomputes `pair_failures == 0`).

### 3.4 Gates (recomputed by `tools/gates/fuzz_gate.py`, not trusted from the stored block)
| Gate | Threshold |
| :--- | :--- |
| per-target `ok` | worker exit 0, iterations > 0, `runtime_faults == 0`, `replay_sig_diff == 0`, `pair_failures == 0`, worker not killed |
| crashes / hangs | 0 workers died without evidence / 0 workers killed at the timeout |
| RSS bounded | `(drift ≤ 10 % or abs Δ ≤ 8 MiB) and (peak − baseline ≤ 16 MiB)` — the absolute tolerance covers allocator working-set oscillation of small workers (e.g. `resp`/`page` allocate transient buffers for mutated length fields up to the 8 MiB bulk cap) |
| corpus indexed / integrity | index.json present, every entry file exists with matching size + sha256, manifest digest matches, no unindexed files |
| 24 h rung | one contiguous run ≥ 86,400 s covering all 6 targets with the same gates |

Verdicts: `M5_T5_GATE_OK` (smoke + 24 h pass), `M5_T5_RELEASE_PENDING` (smoke passes, 24 h rung missing/short — gap published), `M5_T5_GATE_FAIL`.

## 4. Results `[MEASURED]`

Host: Windows 11 (AMD64, Intel64 Family 6 Model 198, 20 logical CPUs), Python 3.13.14, 2026-12-28.

### 4.1 Smoke rung (`fuzz/smoke.json`, 15:05:02Z → 15:14:06Z, 543.75 s, seed 20261228, max_new 160)
Parameters: `duration_s=540`, `max_iters=0`, `max_new=160`, 6 targets, 1 s sampling.

| Target | Iterations | ops/s | Replayed (seed + evolved) | Signatures | New sigs | Added | Pair waits | RSS baseline → final KiB (drift, abs Δ, peak Δ) | fds | threads | GC STW |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :---: | :---: | ---: |
| `sql` | 3,750,165 | 6,943.30 | 359 (40 + 319) | 497 | 160 | 160 | 0 | 31,516 → 32,004 (+1.548 %, +488, +580) | 85 → 85 | 1 → 1 | 0 ms |
| `wal` | 154,604 | 285.58 | 323 (3 + 320) | 367 | 44 | 44 | 0 | 15,032 → 15,400 (+2.448 %, +368, +712) | 86 → 86 | 1 → 2 | 0 ms |
| `page` | 155,005 | 286.35 | 293 (3 + 290) | 452 | 160 | 160 | 0 | 22,686 → 25,016 (+10.271 %, +2,330, +3,002) | 86 → 86 | 1 → 2 | 0 ms |
| `bloom` | 10,367,666 | 19,198.03 | 323 (3 + 320) | 483 | 160 | 160 | 0 | 14,848 → 15,044 (+1.320 %, +196, +372) | 85 → 85 | 1 → 2 | 0 ms |
| `pgwire` | 55,500 | 102.25 | 330 (10 + 320) | 481 | 160 | 160 | 69 | 15,552 → 15,872 (+2.058 %, +320, +2,404) | 97 → 98 | 2 → 3 | 0 ms |
| `resp` | 50,945 | 93.90 | 332 (12 + 320) | 484 | 160 | 160 | 65 | 19,068 → 24,164 (+26.725 %, +5,096, +5,144) | 97 → 98 | 2 → 3 | 0 ms |

**Totals:** 14,533,885 iterations, 0 runtime faults, 0 crashes, 0 hangs, 0 replay signature diffs, 134 loopback pair waits, 0 pair failures, 844 new corpus entries, 0 GC collections / 0 ms STW, wall 543.75 s (offered 540 s).

**Gate result:** all 9 gates PASS (`targets_complete`, `all_targets_ok`, `no_runtime_faults`, `no_crashes`, `no_hangs`, `no_replay_sig_diff`, `no_pair_failures`, `rss_bounded`, `corpus_indexed`) → `M5_T5_SMOKE_PASS`.

**Disclosure (RSS):** `page` (+10.271 %) and `resp` (+26.725 %) exceed the 10 % relative drift threshold and pass through the published absolute-tolerance rule (abs Δ ≤ 8 MiB and peak Δ ≤ 16 MiB; `resp` +5,096 KiB, `page` +2,330 KiB). The working set grows with transient allocations for mutated length fields (up to the 8 MiB bulk cap) and is returned to the allocator between inputs; no monotonic leak is claimed or observed beyond the gate rule.

### 4.2 Corpus after the smoke rung
| Target | Entries | Bytes |
| :--- | ---: | ---: |
| `sql` | 479 | 18,629 |
| `wal` | 364 | 103,689 |
| `page` | 450 | 1,268,052 |
| `bloom` | 480 | 22,817 |
| `pgwire` | 480 | 24,034 |
| `resp` | 480 | 14,736 |
| **total** | **2,733** | **1,451,957** |

Growth over the session: 0 → 160 entries per target (first 540 s smoke), 160 → 290–320 (second smoke after the wire-pair fix), then +844 entries in the final smoke. Corpus integrity re-verified by the gate (size + sha256 + manifest digest, 0 problems).

### 4.3 Gate checker (`docs/benchmarks/results/reliability/m5_t5_gate.json`)
| Check | Result | Detail |
| :--- | :---: | :--- |
| `aot_test_m5_t5` | PASS | `M5_T5_TESTS_OK` (6 groups) |
| `corpus_integrity` | PASS | entries=sql:479, wal:364, page:450, bloom:480, pgwire:480, resp:480 |
| `stage_smoke` | PASS | iters=14,533,885, faults=0, replay_diff=0, pair_fail=0, pair_waits=134, crashes=0, hangs=0 |
| `stage_24h` | FAIL (missing) | `24h.json` absent → **GAP** |
| **verdict** | **PENDING** | `M5_T5_RELEASE_PENDING` |

### 4.4 CI integration (`docs/benchmarks/ci/2026-12-28-m5-t5/`)
`python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/2026-12-28-m5-t5` → **10 / 10 PASS** (run `ci-gate-20261228T145840Z`):

- `platform_boundary` PASS (152 files, 0 violations), `engine_build` PASS, **`aot_tests` 35/35 suites PASS** (incl. `tests/test_fuzz_corpus.matrix`), `fuzz_smoke` PASS (Phase 7 fuzzer, 300 iterations / 2 s), **`fuzz_m5` PASS** (`M5_T5_SMOKE_PASS`, 6 targets × 60 iterations / 2 s, isolated artifact corpus), `harness_smoke` PASS (7 + 2 rows validated), `static_gate` PASS (0 diagnostics, 0 blocking, max complexity 199, 334 strict-types advisory), `coverage` PASS (35/35 suites; src 64.75 %, core 80.29 %; storage 71.56, txn 71.52, sql 83.70, wire 44.76 excluded per Spid3r BUG-001, crypto 87.92, repl 81.35, backup 93.86), `sql_corpus` PASS (459 cases: 457 pass / 2 known diffs / 0 fail), `driver_matrix` 7/7 PASS.

## 5. Defects found and fixed

The fuzzer found real defects in the first minutes of mutation; all are fixed and pinned by regression assertions in `tests/test_fuzz_corpus.matrix`.

| # | Defect | Fix | Evidence |
| :-: | :--- | :--- | :--- |
| 1 | **Partition pruning crash on `BETWEEN`** — `WHERE ts BETWEEN 10 AND 100` on a RANGE-partitioned table failed at plan time with `missing key 'neg'` (`src/catalog/partition.matrix` read `expr["neg"]`; the parser emits `"negated"`) | read `expr["negated"] == false` | `test_partition_between_regression` (BETWEEN, NOT BETWEEN, joined BETWEEN) |
| 2 | **Segment trailer entry out of bounds** — trailer CRC valid while an entry points outside the file or carries `len ≤ 0` / oversized length (`src/storage/segment.matrix`) | `segment_open` rejects with `segment_bounds_overflow` | hardening (a) |
| 3 | **Raw page length overrun** — trailer entry with valid CRC and raw flag but `plen ≠ 16 KiB` (e.g. 16,500) overran the 16 KiB destination buffer in `file_pread`; unknown flag with oversized length did the same | validate flag and length **before** `file_pread`: `page_unknown_flag`, `page_invalid_raw_size`, `page_bad_comp_header` | hardening (b) |
| 4 | **Bogus row count** — CRC-valid page with `row_count = 0x7FFFFFFF` made `scan_all_rows` / `lookup_pk` read past the 16 KiB page buffer | reject `row_count > SEG_MAX_ROWS_PER_PAGE` with `page_bad_row_count` | hardening (c) |
| 5 | **Parser INT tokens** — `MODULUS` / `REMAINDER` / `TTL` / `CONNECTION LIMIT` with a non-integer or out-of-range token raised a runtime error instead of a SQLSTATE error (`src/sql/parser.matrix`) | `pt_int_tok` returns SQLSTATE (`ERR_SYNTAX` "requires an integer" / `ERR_RANGE` "out of range") | `targets` asserts 10–33 |
| 6 | **TTL overflow** — `amount * factor` raised a runtime integer overflow for huge TTL literals (`src/sql/types.matrix`) | range check → SQLSTATE `ERR_RANGE` "TTL out of range" | `targets` asserts 28–31 |

Harness issues found and fixed during bring-up (not YSBASE engine defects):
- **Loopback pair exhaustion** — the first smoke run counted 93,686 / 140,102 (`pgwire`) and 97,326 / 140,919 (`resp`) iterations as `pair_err`, i.e. most wire iterations never reached the decoder. Fixed by the two-layer retry described in §3.3 and by counting `pair_failures` as a failing gate; the refreshed smoke has 134 pair waits and 0 pair failures, and every counted wire iteration exercised the real decoder.
- **Dead corpus entries** — a 0-byte SQL input (`811c9dc5`) was indexed but skipped by the loader on replay; the worker now records the signature without storing empty inputs, and the stray entry was removed from the index.
- **Static-gate regression** — the parser hardening pushed `parse_one` to complexity 201 (ceiling 200). Extracted `parse_grant_revoke` (GRANT/REVOKE block) into a method: `parse_one` 184, project max back to 199, gate PASS.
- **Flaky loopback unit test** — running `test_m5_t5` right after a 9-minute wire fuzz hit ephemeral-port pressure; fixed by the `fz_loopback_pair` retry.

## 6. How to run

```bash
# short harness check (any time; the CI gate runs a 60-iteration variant)
python tools/reliability/fuzz_runner.py run --stage smoke --duration-s 540 --max-new 160 --seed 20261228

# release rung: one contiguous 24 h run across all 6 targets (writes fuzz/24h.json)
python tools/reliability/fuzz_runner.py run --stage 24h

# gate verdict (M5_T5_RELEASE_PENDING until 24h.json exists, then M5_T5_GATE_OK)
python tools/gates/fuzz_gate.py
```

## 7. Gap and next step

- **Gap (`[TARGET]`, not yet measured):** the 24 h release rung has not been run. `docs/benchmarks/results/reliability/fuzz/24h.json` does not exist, so `tools/gates/fuzz_gate.py` reports `M5_T5_RELEASE_PENDING`; m5-t5 remains unchecked and no 24 h continuous-fuzzing claim is made.
- **Next step:** run `python tools/reliability/fuzz_runner.py run --stage 24h` on the CI host for one contiguous 86,400 s window (6 workers, 2,000 RSS samples per target, corpus growth bounded by `--max-new 128`), then re-run `tools/gates/fuzz_gate.py`. If the rung passes, the verdict flips to `M5_T5_GATE_OK` and m5-t5 can be checked.
- **Operational note for the 24 h rung:** the wire targets self-throttle under Windows ephemeral-port pressure through `pair_waits` (≈ 100 ops/s per wire target in the smoke run); a `pair_failures > 0` result means the retry budget (90 s per input) was exhausted and the rung fails closed — re-run or raise the retry budget in `tools/reliability/fuzz_worker.matrix`.

## 8. Claim labels

| Claim | Label |
| :--- | :--- |
| 6 targets exercise the real lexer/parser/planner/pruner, `wal_scan`, `segment_open`/`scan_all_rows`/`lookup_pk`, `bloom_deserialize`/`may_contain`, `wr_read_msg`/`wr_read_cstr`, `RespConn.read_command` | `[VERIFIED]` (code path in `src/ops/fuzz.matrix`, AOT `tests/test_fuzz_corpus.matrix`) |
| 543.75 s smoke: 14,533,885 iterations, 0 faults, 0 crashes, 0 hangs, 0 replay diffs, 0 pair failures, 9/9 gates | `[MEASURED]` (`fuzz/smoke.json`) |
| Corpus 2,733 entries / 1,451,957 bytes with sha256 manifest integrity | `[MEASURED]` (`fuzz/corpus/index.json`, gate `corpus_integrity`) |
| 6 real defects found and fixed by fuzzing | `[VERIFIED]` (regression assertions in `tests/test_fuzz_corpus.matrix`, CI 35/35) |
| CI 10/10 PASS incl. `fuzz_m5` gate | `[VERIFIED]` (`docs/benchmarks/ci/2026-12-28-m5-t5/`) |
| 24 h continuous run per release | `[TARGET]` — not run (gap published) |
| No claim of 24 h continuous fuzzing, of fuzzing the full SQL executor, or of wire fuzzing over TLS | `[NON-CLAIM]` |
