# M5-T1 — Deterministic Simulation Harness (storage, transactions, replication)

- **Date:** 2026-12-28
- **Task:** m5-t1 — "Deterministic simulation harness for storage, transactions and replication: virtual clock, virtual disk with programmable faults, seeded scheduler, replayable failure traces."
- **Status:** DONE `[VERIFIED]` (evidence below)

## 1. What was delivered

| Artifact | Purpose |
| :--- | :--- |
| `src/platform/sim.matrix` | Deterministic simulation backend behind the existing platform abstraction: virtual clock (`mono_ms/us/ns`, wall clock + skew, I/O delay, slow fsync), virtual disk (per-path `data` live buffer + `stable` durable buffer + pending-write log), programmable faults, FNV-1a 32-bit trace + snapshot digests |
| `src/platform/mod.matrix` | Routes 29 platform calls to `sim` when `sim.sim_active()` is true; host behaviour is unchanged when simulation is off |
| `src/sim/rng.matrix` | Seeded Park–Miller LCG (`SimRng`) for schedules, workload choices and `csprng_*` in simulation |
| `src/sim/sched.matrix` | Seeded cooperative scheduler (`SeededScheduler`: `add`/`remove`/`pick`) |
| `src/sim/harness.matrix` | Four seeded scenarios (`storage`, `fault`, `txn`, `repl`) plus `sim_run` dispatcher and `sim_replay_check` |
| `tools/reliability/sim_worker.matrix` | AOT runner: reads a JSONL command script, prints one JSON line per command (used by the evidence tool and for ad-hoc reproducers) |
| `tools/reliability/sim_runner.py` | Evidence runner: baseline trace discovery, crash sweep, fault matrix, txn scheduler, replication failover, trace replay; writes `docs/benchmarks/results/reliability/m5_t1_sim.json`, `m5_t1_crash_sweep.jsonl`, `traces/*.log`; prints `M5_T1_SIM_OK` |
| `tests/test_sim_deterministic.matrix` | AOT test suite (8 groups) covering clock, faults, scheduler, crash sweep, fault matrix, txn conservation, failover, replay; prints `M5_T1_TESTS_OK` |
| `tools/gates/sim_gate.py` | Gate checker over the simulator report + AOT suite; writes `m5_t1_gate.json`; prints `M5_T1_GATE_OK` |
| `src/storage/manifest.matrix`, `src/storage/wal.matrix`, `src/storage/engine.matrix`, `src/storage/sql_wal.matrix` | Defects found by the simulator and fixed (see §4) |
| `src/txn/shard.matrix`, `src/txn/coordinator.matrix` | Defect #4 found via CI coverage flake and fixed: shard mutex locking was a silent no-op (see §4) |

## 2. Design

### 2.1 Virtual clock
- `mono_ms/us/ns` start at `base_ms` and only advance when the simulation advances them: every disk op adds `io_delay_ms` (default 1), `fdatasync`/`fsync` adds `slow_fsync_ms`, and `sim_advance_ms` is explicit.
- Wall clock (`unix_time_ms/s`) = base + elapsed + `skew_ms`; skew never affects monotonic time.
- Seeded `SimRng` backs `sim_rng_next/below` and `csprng_*` in simulation, so every byte and every scheduling choice is reproducible.

### 2.2 Virtual disk and faults
- Each file holds a **live** buffer (what the process sees) and a **stable** buffer (what survives power loss); writes/truncates update live and append to a pending-write log; `fdatasync`/`fsync` copy live→stable and clear the pending log.
- Crash modes: `power` reverts live to stable and re-applies a torn prefix of pending writes; `kill` keeps the page cache (live survives). Creates, deletes and renames are immediately durable.
- Programmable faults, keyed by 1-based disk-op index (or path/offset): `crash_at`, write/fsync/truncate `eio`, `read_eio` (`pread`/`read`/`read_bytes`), `enospc` (single op), `enospc_cap` (disk capacity with overwrite-aware net-growth accounting), `short_write(op, n)`, `torn_write(op, n)` (writes `n` bytes then crashes), `bitrot(path, offset, mask)`, `slow_fsync(ms)`, clock `skew`.
- Every disk op is traced as `op|now_ms|kind|detail`; the trace digest is FNV-1a 32-bit over the trace, and the snapshot digest covers final file contents and dirs.

### 2.3 Scenarios
- **storage**: `STRICT` engine on `simdb`, `ops` puts with optional checkpoints, optional crash at `crash_at`, reboot, reopen, verify all acked rows and `verify_data_dir`.
- **fault**: same workload under one fault kind; for non-bitrot cases it reboots, reopens, and (for read faults) requires fail-closed then successful retry after clearing the fault; bitrot requires CRC detection (`bitrot_caught`), failed verification and 0 recovered rows; `slow_fsync` requires the virtual clock to reflect the stall.
- **txn**: 6 accounts × 100 on 2 shards (`STRICT`), `sessions` sessions each doing `txns_per` seeded transfers under per-transaction RC/RR, 2PC across shards, optional crash step (in-flight txns rolled back) and optional injected prepare failure on shard 0; invariant: total = 600, no negative balance, no stuck active txns.
- **repl**: primary + standby + witness lease; standby applies replicated WAL via the engine's replication hook while the link is up and buffers when partitioned; after `partition_after` writes the primary must be refused (`57P03`), the standby is promoted to epoch 2, the partition heals, a stale primary write must still be fenced, RPO on the promoted standby must be 0, and the old primary is rebuilt as standby with parity.

## 3. Results `[MEASURED]`

Run: `python tools/reliability/sim_runner.py` on Windows 11 (AMD64, 20 logical CPUs), 2026-12-28, 6.56 s.

| Group | Result |
| :--- | :--- |
| Baseline trace | ok, 23 workload disk ops, 74 trace events, trace digest `3297788576`, snapshot digest `2833392932` |
| Crash sweep | **196/196** — `wal_only` 26 crash points × {power, kill} = 52; `checkpoint` 72 crash points × {power, kill} = 144 |
| Fault matrix | **16/16** cases pass with expected outcome (see below) |
| Seeded txn scheduler | **12/12** — 8 seeds (conservation 600/600 each) + crash at steps 3/7/11 + injected shard-0 prepare failures; 17 duplicate-run determinism checks all digest-equal |
| Replication failover | **5/5** — 4 seeds with partition after op 4 (acked 3, refused 5, split-brain 0, fenced, epoch 2, standby 3 rows = rebuilt 3 rows) + no-partition control (acked 6, refused 0) |
| Trace replay | **8/8** archived traces reproduce trace digest + snapshot digest + ok flag |

Fault matrix cases (`[MEASURED]`): `eio` at manifest pwrite/fsync/truncate and at WAL first/mid/last pwrite and first fsync; `read_eio` at manifest slot-0 pread and WAL header/record preads (all fail closed, then recover all 4 acked rows after retry); `enospc` at WAL pwrite and disk cap; `short_write`; `torn_write` at first/mid WAL pwrite; `bitrot` in WAL (CRC caught, verify fails, 0 rows); `slow_fsync` (clock delta 112 ms ≥ 4 × 25 ms). All non-bitrot cases: 0 lost acked rows, 0 corrupt acked rows, `verify_ok=true`.

Gate: `python tools/gates/sim_gate.py` → `M5_T1_GATE_OK` (sim report + AOT suite `M5_T1_TESTS_OK`).
Static gate: `python tools/static_gate.py` → `gate=PASS`, max complexity 199, 0 blocking diagnostics.
CI gate: `python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/2026-12-28-m5-t1` → **9/9 PASS** — 31/31 AOT suites (including `tests/test_sim_deterministic.matrix`), static gate PASS (max complexity 199, 0 blocking), coverage 31/31 suites with src 61.49% / core 80.17% (storage 70.86%, txn 71.52%, sql 83.78%, crypto 87.92%, repl 81.35%, backup 93.86%; new `sim` module 90.45%, `platform` 75.15%), sql_corpus PASS (459 cases: 457 pass / 2 known diffs / 0 fail), fuzz smoke + harness smoke PASS, 7/7 driver checks PASS. (The first CI attempt failed only the coverage gate on the flaky pre-existing `test_mvcc_and_shards` suite; that exposed defect #4, fixed before the green rerun.)

## 4. Defects found and fixed during M5-T1 `[VERIFIED]`

1. **Non-atomic initial MANIFEST creation.** A crash during first-time MANIFEST creation (crash sweep `wal_only` op 4–6) left the data directory unopenable (`manifest_corrupt`). Fixed in `src/storage/manifest.matrix`: the first manifest write now goes to `MANIFEST.tmp` (with checked `truncate`), `fdatasync`, `rename` and `dir_fsync`; later writes keep the in-place dual-slot path.
2. **WAL read I/O error treated as torn tail.** A `read_eio` on the WAL header/record during recovery was classified as a truncated tail, so recovery truncated the WAL and lost all 4 acked rows (`lost_acked=4`). Fixed in `src/storage/wal.matrix` (`wal_scan` now reports `io_error` separately from `truncated_tail`) and `src/storage/engine.matrix` (`storage_engine_open` refuses recovery with `wal_scan_io_error` instead of truncating). After clearing the fault and retrying, all 4 rows recover.
3. **SQL WAL fail-open on read I/O error.** `src/storage/sql_wal.matrix` `sql_wal_open` treated `file_pread` errors as end-of-log; it now fails closed with the read error. Short reads still mark `truncated_tail`.

Workload correction (not a YSBASE defect): the first draft of the txn scenario read the destination balance at phase 0 and staged the credit at phase 1; under READ COMMITTED that is a stale read-modify-write and totals drifted (602/599/598). The workload now re-reads the destination balance in the same step that stages the credit (atomic read-modify-write; RR still rejects changed heads via `serialization_failure`), and all seeds conserve 600/600.

4. **2PC shard locking was a silent no-op (concurrent staging race).** The first full CI run failed the coverage gate on the pre-existing `tests/test_mvcc_and_shards.matrix` (flaky ~10–50% under `--coverage` timing, ~1/10 under normal VM): `test_cross_shard_2pc_and_deadlock_freedom` failed at `assert_eq(wa.join() + wb.join(), 2)` because one spawned worker's cross-shard `co.commit` returned `prepare_validation_failed_shard_*`. Diagnosis with a probe: the staged slots had `xmin(ns) == 0` — another transaction's rollback had freed the same slots, i.e. `alloc_slot` handed the same slot to two concurrent transactions. Root cause: **Spid3r releases mutex guards when the acquiring function or block scope ends** (`MutexGuardToken` swept at call boundaries), so YSBASE's `Shard.lock_shard()` helper — and the coordinator's `lock_shards_canonical` loop, and `atomic_incr`/`atomic_cas` — acquired the lock and lost it as soon as the helper returned; `mvcc_stage_put`/`mvcc_get_slot`/`mvcc_stage_delete` mutated shared table/index state (`alloc_slot`, `_pk_index.put`, LRU, TTL wheel) with no effective lock. Fixed by acquiring the mutex directly in each function frame (`let _lk = self._lock_mu.lock(); ... unlock`) for the MVCC ops, atomics and single-shard commit/rollback, and by rewriting the coordinator's multi-shard locking as a recursive `_commit_locked`/`_rollback_locked` chain where each frame locks one shard and holds it across the recursive call (all shards held for the whole prepare/commit body). Verified: `stage_put` now blocks 80 ms behind a held shard lock (was 0 ms), concurrent 2PC probe 12/12 clean under coverage (was ~50% failing), `test_mvcc_and_shards.matrix` 10/10 clean under coverage. The Spid3r guard-scope behavior is logged in `C:\Users\needyamin\OneDrive\Desktop\spid3r\bugs.html` as **OBS-003** `[P1] OPEN` with a minimal reproducer.

## 5. Limits / non-claims `[NON-CLAIM]`

- This is an in-process deterministic simulation of clock, disk and scheduler, not real OS power loss or kernel kill; real `kill -9` / chaos runs are m5-t3.
- Fault matrix injects one fault per run; multi-fault combinations and long randomized fault schedules are not claimed here.
- Linearizability / Elle anomaly checking is m5-t2, not this task; the txn scenario checks a bank conservation invariant only.
- No 24 h / 30-day soak claim (m5-t4 / m5-g1); no Jepsen or RTO/RPO certification claim (m5-g2).
- Trace and snapshot digests are FNV-1a 32-bit and detect accidental divergence, not adversarial collisions.

## 6. Reproduce

```bash
python tools/reliability/sim_runner.py            # -> M5_T1_SIM_OK, writes docs/benchmarks/results/reliability/*
python tools/gates/sim_gate.py            # -> M5_T1_GATE_OK
spid3r build tests/test_sim_deterministic.matrix --release -o build/ci/test_sim_deterministic.exe
build/ci/test_sim_deterministic.exe               # -> M5_T1_TESTS_OK
python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/2026-12-28-m5-t1
```

## 7. Update after M5-T3 engine fixes (28 Dec 2026)

Two engine fixes made during M5-T3 changed storage traces: `checkpoint` now keeps the previous WAL for the alternate MANIFEST slot (and retires only WALs older than the previous generation), and `dir_fsync` errors are propagated by `checkpoint`/`manifest_write`. Consequences for this task's evidence, re-run on the updated engine:

- checkpoint sweep workload trace: 72 -> 71 disk ops (no-op delete of a non-existent `wal_0.wal` is skipped); crash sweep **194/194** (52 + 142) all pass with 0 lost/corrupt acked rows; fault matrix 16/16, txn 12/12, repl 5/5, replay 8/8, 17 determinism checks; baseline trace digests changed (regenerated in `m5_t1_sim.json`).
- `tools/gates/sim_gate.py` now derives the expected sweep run count from the report (`sum(baseline_ops * modes)` per workload, >= 194) instead of the old fixed 196 constant; gate passes (`M5_T1_GATE_OK`).
