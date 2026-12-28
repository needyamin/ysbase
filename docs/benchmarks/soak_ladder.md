# M5-T4 — Soak Ladder (24 h → 72 h → 7 d → 30 d at 2× peak load)

- **Date:** 2026-12-28
- **Task:** m5-t4 — "Soak ladder 24 h → 72 h → 7 d → 30 days at 2× peak load, with automated gates on RSS drift, GC pause, fd/thread counts, disk growth and tail-latency regression."
- **Status:** PARTIAL / **GAP PUBLISHED** `[MEASURED]` harness, calibration and smoke rung; `[TARGET]` ladder rungs 24 h / 72 h / 7 d / 30 d not yet executed (literal wall-clock runs). `tools/gates/soak_gate.py` returns **`M5_T4_LADDER_PENDING`** (not `M5_T4_GATE_OK`); m5-t4 stays unchecked in `masterplan.html`, M5-G1 stays unchecked.

## 1. What was delivered

| Artifact | Purpose |
| :--- | :--- |
| `src/ops/soak.matrix` | Soak primitives + declared workload: `SoakHist` two-level latency histogram (exact 1 µs buckets ≤ 1023 µs, 64 log-linear sub-buckets per octave above, width ≤ 1.6 %), `soak_pace_advance` open-loop slot pacing with bounded lag and shed accounting, `soak_eval_gates` automated gate evaluator, `soak_ladder_status` ladder verdict (PENDING / FAIL / OK), `SoakEnv` declared soak mix + fresh-reopen verification |
| `tools/reliability/soak_worker.matrix` | AOT worker: `calibrate` (closed-loop peak P) and `soak` (open-loop paced run at 2×P, per-window JSONL stats, end-of-run checkpoint + `verify_data_dir` + fresh reopen value check) |
| `tools/reliability/soak_gate_worker.matrix` | AOT gate evaluator CLI (`rung <evidence.json>` / `ladder <rungs.json>`) so the gate logic is the same code the tests exercise |
| `tools/reliability/soak_runner.py` | Runner: builds worker + gate evaluator, `calibrate`, `rung --stage smoke|24h|72h|7d|30d`; OS sampler (RSS, handles/fds, threads, data-dir bytes); writes `docs/benchmarks/results/reliability/m5_t4_calibration.json` and `docs/benchmarks/results/reliability/soak/<stage>.json` (+ `<stage>_samples.jsonl`) |
| `tools/gates/soak_gate.py` | Gate checker over calibration + AOT suite + all rung evidence (re-evaluates every rung with the AOT evaluator and requires the stored verdict to match); writes `docs/benchmarks/results/reliability/m5_t4_gate.json` |
| `tests/test_soak_stability.matrix` | AOT suite (6 groups): histogram accuracy, pacing/shed accounting, gate positive case + exact threshold boundaries, gate negative controls (each gate trips on its own fault), ladder status (PENDING/FAIL/OK, short or non-contiguous rungs), mini soak of `SoakEnv` under the simulation backend; prints `M5_T4_TESTS_OK` |

## 2. Design

### 2.1 Declared soak mix (`m5_soak_oltp_v1`)
Deterministic in the served-op index `k` (one in-flight op, no concurrency):
- `k % 100 < 80` — durable `STRICT` `StorageEngine.put` (pk = `k % keyspace`, val = `k*37 + 13`);
- `k % 100 < 99` — verified `get` (pk = `(k*7 + 3) % keyspace`, exact-value check);
- `k % 100 == 99` — SQL `SELECT v FROM soak_docs` under `ENABLE` + `FORCE ROW LEVEL SECURITY` on a 4-way hash-partitioned table (tenant `acme` must see exactly 1 row);
- every `ckpt_ms`: `checkpoint(false)` + `compact(commit_seq, compact_bytes, false)`.

End of every run: final checkpoint, close, read-only `verify_data_dir`, fresh `storage_engine_open`, exact-value check of every written key (`lost_strict` must be 0).

### 2.2 Reference peak P and 2× offered load
`calibrate` runs the mix closed-loop for 30 s (`keyspace=4096`, `ckpt_ms=10000`, `compact_bytes=8 MiB`) and records the measured peak service rate P. The ladder rung then offers **2 × P** open-loop: slots are scheduled at `1/(2P)`; if the single in-flight worker is behind schedule, missed slots are **shed** (counted, never queued), and latency is measured from the scheduled slot (coordinated-omission-corrected) alongside pure service time. Shedding is therefore expected at 2×P — the point of the ladder is that the served subset stays flat and error-free, not that every offered slot is served.

### 2.3 Automated gates (evaluated per rung by `soak_eval_gates`)
| Gate | Threshold | Baseline → final |
| :--- | :--- | :--- |
| errors / CRC / lost STRICT / verify | all 0 / `verify_ok` | whole run |
| RSS drift | ≤ 1 % | median of samples in [10 %, 20 %) → median of last 10 % (warm-up excluded) |
| GC pause | max STW ≤ 50 ms | max `gc_max_stw_us` over windows; minor/full counts reported |
| fd / thread counts | delta ≤ +2 each | median of [10 %, 20 %) → median of last 10 % |
| post-checkpoint disk growth | ≤ 1 % | checkpoint records after discarding the first 20 % (keyspace fill + compaction warm-up), first 10 % → last 10 % |
| tail latency | p99 regression ≤ 10 % | decile 1 (10–20 %) → decile 9 (90–100 %) |
| served throughput | regression ≤ 10 % | decile 1 → decile 9 |

### 2.4 Ladder semantics
`soak_ladder_status`: a stage absent, or with `duration_s + 1 < required_s`, is **PENDING**; a completed rung (`24h` 86,400 s → `72h` 259,200 s → `7d` 604,800 s → `30d` 2,592,000 s) whose gates or contiguity failed is **FAIL**; the ladder is **OK** only when all four rungs are complete, contiguous and pass. Each rung is one contiguous worker process; `tools/gates/soak_gate.py` re-evaluates every rung from its stored samples/windows/deciles with the AOT evaluator and refuses a mismatching stored verdict. `smoke` (240 s, compressed timings: 2 s window, 2 s sample, 2 s checkpoint) is a harness check, not a ladder rung.

## 3. Results `[MEASURED]`

Host: Windows 11 (AMD64, Intel64 Family 6 Model 198, 20 logical CPUs), Python 3.13.14, 2026-12-28.

### 3.1 Calibration (`m5_t4_calibration.json`, 11:20:44Z)
| Metric | Value |
| :--- | :--- |
| Closed-loop peak **P** | **906.46 ops/s** (27,280 ops in 30.095 s) |
| Offered ladder load **2 × P** | **1,812.92 ops/s** |
| Latency p50 / p99 / p99.9 / max | 1,344 / 1,968 / 3,744 / 10,413 µs |
| Mix | 21,840 puts, 5,168 gets, 272 SQL RLS checks, 3 checkpoints, 2 compactions |
| Errors / verify | 0 errors; `verify_ok`, 14 pages / 4,097 rows checked, 4,096/4,096 keys matched, `lost_strict=0` |
| GC | 0 minor, 0 full, max STW 0 µs |

### 3.2 Smoke rung (`soak/smoke.json`, 11:29:00Z → 11:33:00Z, 240.064 s)
| Metric | Value | Gate |
| :--- | :--- | :--- |
| Served / shed slots | 188,852 / 246,239 (56.6 % shed) | — (by design at 2×P) |
| Mix | 151,092 puts, 35,872 gets, 1,888 SQL RLS checks, 120 checkpoints, 119 compactions | — |
| Errors / CRC / lost STRICT / verify | 0 / 0 / 0 / `verify_ok` (14 pages, 4,097 rows, 4,096/4,096 matched) | PASS |
| RSS drift | 46,580 → 46,884 KiB (**+0.653 %**, peak 47,460 KiB) | PASS (≤ 1 %) |
| GC pause | max STW 0.0 ms; 0 minor / 0 full collections | PASS (≤ 50 ms) |
| fds / threads | 237 → 230 (Δ −7) / 4 → 1 (Δ −3) | PASS (Δ ≤ +2) |
| Post-checkpoint disk | 358,264 → 358,264 B (**0.000 %**, peak 359,720 B; 96 checkpoints used) | PASS (≤ 1 %) |
| p99 latency | 4,224 → 3,360 µs (**−20.45 %**) | PASS (≤ +10 %) |
| Served throughput | 755.4 → 788.0 ops/s (**−4.31 %** regression) | PASS (≤ +10 %) |

Deciles (10 equal-time slices, served ops / ops per s / p50 / p99 / p99.9 / max µs, all 0 errors):

| d | ops | ops/s | p50 | p99 | p99.9 | max |
| :-: | --: | --: | --: | --: | --: | --: |
| 0 | 19,473 | 810.5 | 2,336 | 3,936 | 45,056 | 70,458 |
| 1 | 18,140 | 755.4 | 2,528 | 4,224 | 68,608 | 113,111 |
| 2 | 18,940 | 789.1 | 2,432 | 3,456 | 68,608 | 74,846 |
| 3 | 18,949 | 789.5 | 2,400 | 3,520 | 68,608 | 89,557 |
| 4 | 18,704 | 779.1 | 2,464 | 3,488 | 69,632 | 77,864 |
| 5 | 18,932 | 788.7 | 2,400 | 3,488 | 69,632 | 78,558 |
| 6 | 19,005 | 791.7 | 2,400 | 3,328 | 67,584 | 82,234 |
| 7 | 18,778 | 782.3 | 2,432 | 3,424 | 69,632 | 87,937 |
| 8 | 19,014 | 792.4 | 2,400 | 3,616 | 69,632 | 78,435 |
| 9 | 18,917 | 788.0 | 2,432 | 3,360 | 70,656 | 74,172 |

### 3.3 Gate verdict (`m5_t4_gate.json`)
```
PASS calibration: peak=906.46 ops/s offered=1812.92 ops/s (2x) p99=1968 us errors=0
PASS aot_test_m5_t4: rc=0 exe=test_soak_stability.exe output=M5_T4_TESTS_OK
smoke: verdict=PASS duration_s=240.064 contiguous=True failed_gates=[]
24h: missing (required_s=86400)
72h: missing (required_s=259200)
7d: missing (required_s=604800)
30d: missing (required_s=2592000)
ladder verdict=PENDING passed=[] pending=['24h', '72h', '7d', '30d'] failed=[]
overall=PENDING
M5_T4_LADDER_PENDING
```

CI: `docs/benchmarks/ci/2026-12-28-m5-t4/` **9/9 PASS** — 34/34 AOT suites (incl. `test_m5_t4`), static gate PASS (0 blocking, max complexity 199), coverage 34/34 suites src 64.11 % / core 80.34 %, sql_corpus PASS (459/457/2/0), 7/7 driver checks, fuzz + harness smoke PASS.

## 4. Issue found and fixed during bring-up
- **Soak harness bug (not an engine defect):** the SQL RLS check originally held one `QueryBudget` for the whole run; `QueryBudget` stamps its start time at construction, so after `stmt_timeout_ms` (5 s) every statement failed (first 120 s run: 719/962 SQL checks timed out). The check now re-arms the session's pooled budget per statement (`session.exec_budget()`). Allocating a fresh budget per statement leaks under AOT — already tracked as Spid3r **BUG-003** in `spid3r/bugs.html`; no Spid3r source change.

## 5. Gap published `[TARGET]`
The ladder rungs **24 h, 72 h, 7 d and 30 d** have not been run — they require literal contiguous wall-clock runs (86,400 s / 259,200 s / 604,800 s / 2,592,000 s) on the calibrated host, which this session cannot provide. Accordingly:
- **M5-T4 stays unchecked** in `masterplan.html`; **M5-G1 (30-day soak) stays unchecked**;
- no long-duration stability, leak-freedom or tail-latency claim is made beyond the 240 s smoke rung above;
- to complete: on the same host re-run `python tools/reliability/soak_runner.py calibrate` if the host/build changed, then `python tools/reliability/soak_runner.py rung --stage 24h`, `--stage 72h`, `--stage 7d`, `--stage 30d` (each one contiguous worker run; evidence lands in `docs/benchmarks/results/reliability/soak/<stage>.json`), then `python tools/gates/soak_gate.py` → flips to `M5_T4_GATE_OK` only when all four rungs are complete, contiguous and pass every gate. Rungs must not be merged or shortened; a short evidence file is classified PENDING, never PASS.

Claim labels: calibration and smoke figures `[MEASURED]` on the host above; ladder rungs `[TARGET]` pending; no M5-G1 claim; no ISO/FIPS/CC or official TPC claim.
