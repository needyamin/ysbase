# M5-T3 — Chaos Matrix (expected outcome per fault)

- **Date:** 2026-12-28
- **Task:** m5-t3 — "Chaos matrix with expected outcome per fault: kill -9 at every commit/WAL/checkpoint step, ENOSPC, EIO, short write, torn page, bit rot, network partition, asymmetric delay, clock skew, slow fsync, memory pressure/OOM."
- **Status:** DONE `[VERIFIED]` (evidence below)

## 1. What was delivered

| Artifact | Purpose |
| :--- | :--- |
| `src/sim/chaos.matrix` | Deterministic chaos scenarios on the durable `StorageEngine` + witness lease + memctrl: `wal_put`, `engine_cp` (checkpoint / manifest / compact), `engine_read` (segment page read), `lease_skew`, `memctrl`; reports pre-recovery verify, post-recovery verify, recovered/lost/corrupt rows, error fields, crash flag |
| `tools/reliability/chaos_driver.matrix` | AOT JSONL runner for the simulation scenarios (fault target op indices are discovered from baseline traces) |
| `tools/reliability/chaos_worker.matrix` | Real-process chaos worker: `steps` (commit/WAL/checkpoint/compact sequence with `STEP` markers), `storm` (continuous STRICT puts with WAL/checkpoint/compact variants), `recover` (fresh-process verification of every acked row + `verify_data_dir`), `sql_mem` (in-process work_mem OOM) |
| `tools/reliability/chaos_net_worker.matrix` | Real-TCP replication worker: live `ReplPrimary` + sync `ReplStandby` driven by a JSON command file (connect through proxy, put, checksum, witness partition, stop stream, promote, open new primary, stale probe, verify) |
| `tools/reliability/chaos_runner.py` | Evidence runner: discovers fault targets from baseline traces, runs the 66-row chaos matrix with declared expected outcomes, 32 real kill -9 kills (14 step boundaries + 18 mid-operation storm rounds), TCP proxy partition/asymmetric-delay scenarios, memory-pressure tests; writes `docs/benchmarks/results/reliability/m5_t3_chaos.json`; prints `M5_T3_CHAOS_OK` |
| `tests/test_chaos_faults.matrix` | AOT test suite (5 groups): WAL faults, checkpoint faults (incl. `dir_fsync`), bit rot + lossless manifest fallback (WAL retention), segment read faults, lease skew + memctrl; prints `M5_T3_TESTS_OK` |
| `tools/gates/chaos_gate.py` | Gate checker over the report, all required matrix rows, failover/kill-9/OOM invariants and the AOT suite; writes `m5_t3_gate.json`; prints `M5_T3_GATE_OK` |
| `src/storage/engine.matrix`, `src/storage/manifest.matrix` | Defects found by the matrix and fixed: WAL retention for the alternate manifest slot (lossless manifest bit-rot fallback), `dir_fsync` errors surfaced by `checkpoint`/`manifest_write` |
| `tools/gates/sim_gate.py`, `docs/benchmarks/results/reliability/m5_t1_*.json` | M5-T1 evidence refreshed after the engine change (crash sweep 194/194; gate derives the expected sweep count from the report) |

## 2. Design

### 2.1 Declarative expected outcome per fault
Every matrix row declares its expected outcome as a field/operator map, evaluated against the observed result:
exact equality (default), `__nonempty`, `__contains`, `__list_contains`, `__min`, `__max`, `__in`. A row passes only when every declared expectation matches; the report stores expected, observed, pass and mismatches per row.

### 2.2 Disk faults (deterministic simulation backend)
- Workloads run on the virtual disk/clock (`src/platform/sim.matrix`): `wal_put` (manifest creation + 4 STRICT puts), `engine_cp` (3 puts → checkpoint → 2 puts → checkpoint → get), `engine_read` (4 puts → checkpoint → close → reopen → get).
- Fault target op indices are discovered from baseline traces by attributing `pwrite`/`pread`/`fdatasync` ops to file paths via the `open`/`fd` sequence: WAL pwrites/fdatasyncs, manifest create pwrite/fdatasync, checkpoint segment page/footer pwrites and fdatasync, checkpoint manifest pwrites/fdatasyncs, checkpoint `dir_fsync`, second-checkpoint segment/manifest ops, and the segment page `pread` during `get`.
- Fault kinds: `enospc` (single op), `enospc_cap` (disk capacity), `eio` (write/fsync/dir_fsync), `read_eio` (segment page read), `short_write`, `torn_write` (writes a prefix then crashes), `bitrot` (flip a bit in WAL record, segment page or newest MANIFEST slot), `slow_fsync`.
- Each scenario performs a **pre-recovery read-only `verify_data_dir`** (catches bit rot and torn debris before the recovery open repairs a torn tail) and a **post-recovery verify** after reopen, then checks every acknowledged row for exact values (`lost_acked`, `corrupt_acked`).

### 2.3 Real kill -9
- **Step sweep:** the worker runs a 15-step sequence (open, put1..put3, checkpoint, put4..put5, compress checkpoint, put6..put7, compact, put8, checkpoint, put9, close). Before each step it prints `STEP <k> <name>` and sleeps 30 ms; the harness kills the real OS process (`TerminateProcess` / `SIGKILL`) when it sees `STEP k` (killed while running), for every k = 1..14, plus a no-kill control. The ack file records `pk,val` only after `put()` returned ok (STRICT). Recovery runs in a fresh process and verifies every acked row and the data directory.
- **Mid-operation storm:** 3 scenarios (`wal_storm`, `checkpoint_storm` with checkpoint every 15 puts, `compact_storm` with checkpoint every 12 puts + compaction + compress every 60) × 6 rounds on the same data directory; the harness waits for a threshold of `ACKED` lines, sleeps a varying delay (0–4 ms) and kills; each round runs fresh-process recovery over all ack lines accumulated so far. The next round starts at `max_pk + 1`.

### 2.4 Network partition and asymmetric delay (real TCP)
- `ReplPrimary` streams WAL over loopback TCP to a synchronous `ReplStandby`; the standby connects through a Python TCP proxy that can blackhole all bytes (partition) or delay one direction.
- **Partition scenario:** 5 baseline puts (sync ACK, checksum equal) → proxy blackhole → put 6 fails with `sync standby ACK timeout` (in-doubt, not acked) → witness partitions `primary-1` → put 7 refused `57P03 FENCED` → stream stopped → `promote_standby` to epoch 2 (real-time RTO measured) → new primary writes 8, 9 → stale primary reopen write refused `57P03` → RPO check of rows 1..5 and 8..9 → verify both directories.
- **Asymmetric delay scenarios:** 3 baseline puts, then 3 puts with 120 ms delay on the primary→standby data path, and separately 3 puts with 120 ms delay on the standby→primary ACK path; all puts must succeed with checksum equality and measured added latency.

### 2.5 Clock skew, memory pressure
- **Clock skew:** witness lease renewal/expiry with wall-clock skew +30 s then −30 s while the monotonic clock is unchanged: renewal and write lease succeed under skew, the lease expires on monotonic advance, renewal succeeds again after negative skew, and a stale epoch (2) is refused `57P03`.
- **Memory pressure/OOM:** `memctrl` policy levels (normal/warn/high/critical → shrink 0/25/50/75 %, TTL sweep, GC, madvise drop; PSI memory escalation and IO stall flag); SQL `work_mem=1024` `UPDATE` of 100 rows → SQLSTATE `53200` in-process and over real pgwire against `ysbased serve`, with statement rollback verified by `SUM(v)` and successful retry after restoring `work_mem`.

## 3. Results `[MEASURED]`

Run: `python tools/reliability/chaos_runner.py` on Windows 11 (AMD64, 20 logical CPUs), 2026-12-28, 10.91 s.

**Summary:** **66/66 rows passed, 7/7 groups** — disk faults 26/26, real kill -9 32 kills (14/14 step boundaries + 18/18 storm rounds), network 3/3, clock skew 1, memory pressure 3.

### 3.1 Disk faults and clock/memory policy rows

| Row | Scenario | Fault target | Expected outcome (checked fields) | Observed (key fields) | Pass |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `enospc_wal_pwrite` | wal_put | enospc {"fault_op": 12} | put_err__nonempty=non-empty, acked=0, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=0, put_err=sim_enospc: injected ENOSPC at op 12, fail_closed_retry=False, recovered_rows=0, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `eio_wal_pwrite` | wal_put | eio {"fault_op": 12} | put_err__nonempty=non-empty, acked=0, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=0, put_err=sim_eio: injected EIO at op 12 (chaosdb/wal_, fail_closed_retry=False, recovered_rows=0, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `eio_wal_fsync` | wal_put | eio {"fault_op": 14} | put_err__nonempty=non-empty, acked=0, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=0, put_err=sim_eio: injected EIO at op 14 (fdatasync), fail_closed_retry=False, recovered_rows=1, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `short_write_wal` | wal_put | short_write {"fault_op": 15, "fault_arg": 7} | put_err__contains=contains wal_short_write, acked=1, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=1, put_err=wal_short_write, fail_closed_retry=False, recovered_rows=1, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=False, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `torn_write_wal` | wal_put | torn_write {"fault_op": 15, "fault_arg": 11} | crashed=True, put_err__nonempty=non-empty, acked=1, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err= | acked=1, put_err=sim_torn: torn write at op 15, fail_closed_retry=False, recovered_rows=1, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=False, verify_ok=True, bitrot_caught=False, crashed=True | PASS |
| `enospc_disk_cap` | wal_put | enospc_cap {"fault_arg": 600} | open_err__nonempty=non-empty, fail_closed_retry=True, lost_acked=0, corrupt_acked=0, verify_ok=True | acked=0, open_err=manifest_write_failed, fail_closed_retry=True, recovered_rows=0, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=False, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `slow_fsync_put` | wal_put | slow_fsync {"fault_arg": 25} | acked=4, lost_acked=0, corrupt_acked=0, verify_ok=True, retry_put_ok=True | acked=4, fail_closed_retry=False, recovered_rows=4, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `eio_manifest_create` | wal_put | eio {"fault_op": 4} | open_err__nonempty=non-empty, reopen_err=, lost_acked=0, corrupt_acked=0, verify_ok=True, retry_put_ok=True | acked=0, open_err=manifest_write_failed, fail_closed_retry=False, recovered_rows=0, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=False, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `bitrot_wal_record1` | wal_put | bitrot {"bitrot_path": "chaosdb/wal_1.wal", "bitrot_off": 16} | bitrot_caught=True, verify_pre_ok=False, verify_pre_errors__list_contains=list∋wal_crc_mismatch, recovered_rows=0, lost_acked=4, corrupt_acked=0, verify_ok=True | acked=4, fail_closed_retry=False, recovered_rows=0, lost_acked=4, corrupt_acked=0, retry_put_ok=False, verify_pre_ok=False, verify_ok=True, bitrot_caught=True, crashed=False | PASS |
| `bitrot_wal_record3` | wal_put | bitrot {"bitrot_path": "chaosdb/wal_1.wal", "bitrot_off": 224} | bitrot_caught=True, verify_pre_ok=False, verify_pre_errors__list_contains=list∋wal_crc_mismatch, recovered_rows=2, lost_acked=2, corrupt_acked=0, verify_ok=True | acked=4, fail_closed_retry=False, recovered_rows=2, lost_acked=2, corrupt_acked=0, retry_put_ok=False, verify_pre_ok=False, verify_ok=True, bitrot_caught=True, crashed=False | PASS |
| `enospc_checkpoint_seg_page` | engine_cp | enospc {"fault_op": 22} | cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=3, cp1_err=segment_page_write_failed, fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `eio_checkpoint_seg_page` | engine_cp | eio {"fault_op": 22} | cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=3, cp1_err=segment_page_write_failed, fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `eio_checkpoint_seg_fsync` | engine_cp | eio {"fault_op": 27} | cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=3, cp1_err=sim_eio: injected EIO at op 27 (fdatasync), fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `short_write_checkpoint_seg` | engine_cp | short_write {"fault_op": 22, "fault_arg": 100} | cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=3, cp1_err=segment_page_write_failed, fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `torn_page_checkpoint_seg` | engine_cp | torn_write {"fault_op": 22, "fault_arg": 4096} | crashed=True, cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err= | acked=3, cp1_err=segment_page_write_failed, fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=True | PASS |
| `eio_checkpoint_manifest_pwrite` | engine_cp | eio {"fault_op": 36} | cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=3, cp1_err=manifest_write_failed, fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `enospc_checkpoint_manifest` | engine_cp | enospc {"fault_op": 36} | cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=3, cp1_err=manifest_write_failed, fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `torn_write_manifest_slot` | engine_cp | torn_write {"fault_op": 36, "fault_arg": 1000} | crashed=True, cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err= | acked=3, cp1_err=manifest_write_failed, fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=True | PASS |
| `eio_checkpoint_manifest_fsync` | engine_cp | eio {"fault_op": 38} | cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=3, cp1_err=sim_eio: injected EIO at op 38 (fdatasync), fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `eio_checkpoint_dir_fsync` | engine_cp | eio {"fault_op": 34} | cp1_err__nonempty=non-empty, acked=3, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=3, cp1_err=sim_eio: injected EIO at op 34 (dir_fsync), fail_closed_retry=False, recovered_rows=3, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `eio_checkpoint2_seg` | engine_cp | eio {"fault_op": 50} | cp2_err__nonempty=non-empty, acked=5, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=5, cp2_err=segment_page_write_failed, fail_closed_retry=False, recovered_rows=5, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `enospc_checkpoint2_manifest` | engine_cp | enospc {"fault_op": 64} | cp2_err__nonempty=non-empty, acked=5, lost_acked=0, corrupt_acked=0, verify_ok=True, reopen_err=, retry_put_ok=True | acked=5, cp2_err=manifest_write_failed, fail_closed_retry=False, recovered_rows=5, lost_acked=0, corrupt_acked=0, retry_put_ok=True, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `bitrot_segment_page` | engine_cp | bitrot {"bitrot_path": "chaosdb/seg_1.seg", "bitrot_off": 200} | bitrot_caught=True, verify_pre_ok=False, verify_pre_errors__list_contains=list∋page_crc_mismatch, verify_ok=False, recovered_rows=2, lost_acked=3, corrupt_acked=0 | acked=5, fail_closed_retry=False, recovered_rows=2, lost_acked=3, corrupt_acked=0, retry_put_ok=False, verify_pre_ok=False, verify_ok=False, bitrot_caught=True, crashed=False | PASS |
| `bitrot_manifest_newest_slot` | engine_cp | bitrot {"bitrot_path": "chaosdb/MANIFEST", "bitrot_off": 100} | recovered_rows=5, lost_acked=0, corrupt_acked=0, verify_pre_ok=True, verify_pre_warnings__list_contains=list∋manifest_slot_0_invalid_or_empty, verify_ok=True | acked=5, fail_closed_retry=False, recovered_rows=5, lost_acked=0, corrupt_acked=0, retry_put_ok=False, verify_pre_ok=True, verify_ok=True, bitrot_caught=False, crashed=False | PASS |
| `read_eio_segment_page` | engine_read | read_eio {"fault_op": 96} | get1_err__nonempty=non-empty, get1_val=-1, get4_val=407, verify_ok=True, reopen_err= | acked=4, get1_err=segment_page_read_failed, get4_val=407, verify_pre_ok=True, verify_ok=True, bitrot_caught=False | PASS |
| `bitrot_segment_read` | engine_read | bitrot {"bitrot_path": "chaosdb/seg_1.seg", "bitrot_off": 200} | get1_err__contains=contains page_crc_mismatch, get4_err__contains=contains page_crc_mismatch, get1_val=-1, bitrot_caught=True, verify_pre_ok=False, verify_ok=False | acked=4, get1_err=page_crc_mismatch, get4_val=-1, verify_pre_ok=False, verify_ok=False, bitrot_caught=True | PASS |

| Row | Group | Fault | Expected outcome | Observed (key fields) | Pass |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `lease_skew` | clock_skew | lease_skew | renew_pos_ok=True, lease_pos_ok=True, expired_refused=True, renew_neg_ok=True, stale_epoch_refused=True, mono_delta_pos=0, wall_delta_pos=30000, wall_delta_neg__max=<=-1 | mono_delta_pos=0, wall_delta_pos=30000, wall_delta_neg=-58500, renew_pos_ok=True, lease_pos_ok=True, expired_refused=True, renew_neg_ok=True, stale_epoch_refused=True | PASS |
| `memctrl_policy` | memory_pressure | memctrl | shrink_normal=0, shrink_warn=25, shrink_high=50, shrink_critical=75, warn_sweep_ttl=True, high_force_gc=True, critical_madvise=True, psi_mem_level=3, psi_mem_shrink=75, psi_io_stall=True | shrink_normal=0, shrink_warn=25, shrink_high=50, shrink_critical=75, warn_sweep_ttl=True, high_force_gc=True, critical_madvise=True, psi_mem_level=3, psi_mem_shrink=75, psi_io_stall=True | PASS |
| `net_partition_failover` | network_partition | blackhole partition + witness fencing + promote | connected=True, baseline_puts_ok=5, baseline_equal=True, baseline_rows=5, in_doubt_refused=True, fenced_refused=True, promo_ok=True, new_epoch=2, rto_ms__min=>=0, rto_ms__max=<=30000, new_primary_ok=True, new_writes_ok=2, new_rows_readable=2, rpo_lost=0, stale_refused=True, split_brain_writes=0, verify_ok=True | baseline_puts_ok=5, baseline_equal=True, in_doubt_refused=True, in_doubt_wait_ms=1504, fenced_refused=True, promo_ok=True, new_epoch=2, rto_ms=7, new_writes_ok=2, rpo_lost=0, stale_refused=True, split_brain_writes=0, verify_ok=True | PASS |
| `net_asym_delay_data` | asymmetric_delay | primary->standby data path delayed 120 ms | connected=True, baseline_ok=3, delayed_ok=3, rows=6, checksum_equal=True, delayed_min_ms__min=>=90, added_min_ms__min=>=60 | baseline_max_ms=24, delayed_min_ms=143, added_min_ms=119, rows=6, checksum_equal=True | PASS |
| `net_asym_delay_ack` | asymmetric_delay | standby->primary ACK path delayed 120 ms | connected=True, baseline_ok=3, delayed_ok=3, rows=6, checksum_equal=True, delayed_min_ms__min=>=90, added_min_ms__min=>=60 | baseline_max_ms=24, delayed_min_ms=145, added_min_ms=121, rows=6, checksum_equal=True | PASS |
| `sql_work_mem_oom_inproc` | memory_pressure | work_mem=1024 UPDATE 100 rows (in-process) | ok=True, oom_code=53200, rolled_back=True, retry_ok=True, sum_before=1000, sum_after_oom=1000, sum_after_retry=1100 | oom_code=53200, sum_before=1000, sum_after_oom=1000, rolled_back=True, retry_ok=True, sum_after_retry=1100 | PASS |
| `serve_work_mem_oom` | memory_pressure | SET work_mem=1024 + UPDATE 100 rows (real process) | ddl_ok=True, insert_errs=0, oom_code=53200, rolled_back=True, retry_ok=True, sum_after_retry=1100, server_alive=True | oom_code=53200, sum_before=1000, sum_after_oom=1000, rolled_back=True, retry_ok=True, sum_after_retry=1100, server_alive=True | PASS |

### 3.2 Real kill -9 at every commit/WAL/checkpoint step boundary

| Kill point | Killed while running | Acked rows before kill | Recovered verified | Recovered rows | Lost | Corrupt | Replay ms | Verify | Pass |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- |
| 1 | True | 0 | 0 | 0 | 0 | 0 | 2 | True | PASS |
| 2 | True | 1 | 1 | 1 | 0 | 0 | 1 | True | PASS |
| 3 | True | 2 | 2 | 2 | 0 | 0 | 2 | True | PASS |
| 4 | True | 3 | 3 | 3 | 0 | 0 | 2 | True | PASS |
| 5 | True | 3 | 3 | 3 | 0 | 0 | 1 | True | PASS |
| 6 | True | 4 | 4 | 4 | 0 | 0 | 2 | True | PASS |
| 7 | True | 5 | 5 | 5 | 0 | 0 | 2 | True | PASS |
| 8 | True | 5 | 5 | 5 | 0 | 0 | 1 | True | PASS |
| 9 | True | 6 | 6 | 6 | 0 | 0 | 2 | True | PASS |
| 10 | True | 7 | 7 | 7 | 0 | 0 | 2 | True | PASS |
| 11 | True | 7 | 7 | 7 | 0 | 0 | 2 | True | PASS |
| 12 | True | 8 | 8 | 8 | 0 | 0 | 1 | True | PASS |
| 13 | True | 8 | 8 | 8 | 0 | 0 | 2 | True | PASS |
| 14 | True | 9 | 9 | 9 | 0 | 0 | 1 | True | PASS |

### 3.3 Real kill -9 mid-operation storm rounds

| Scenario | Round | Kill delay (ms) | Ack rows in file | Verified | Recovered rows | Lost | Corrupt | Replay ms | Truncated tail | Pass |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- |
| wal_storm | 1 | 0.0 | 10 | 10 | 11 | 0 | 0 | 2 | False | PASS |
| wal_storm | 2 | 0.5 | 20 | 20 | 21 | 0 | 0 | 2 | False | PASS |
| wal_storm | 3 | 1.0 | 31 | 31 | 32 | 0 | 0 | 2 | False | PASS |
| wal_storm | 4 | 2.0 | 42 | 42 | 43 | 0 | 0 | 6 | False | PASS |
| wal_storm | 5 | 3.0 | 54 | 54 | 55 | 0 | 0 | 6 | False | PASS |
| wal_storm | 6 | 4.0 | 67 | 67 | 68 | 0 | 0 | 6 | False | PASS |
| checkpoint_storm | 1 | 0.0 | 15 | 15 | 16 | 0 | 0 | 2 | False | PASS |
| checkpoint_storm | 2 | 0.5 | 30 | 30 | 31 | 0 | 0 | 1 | False | PASS |
| checkpoint_storm | 3 | 1.0 | 45 | 45 | 46 | 0 | 0 | 2 | False | PASS |
| checkpoint_storm | 4 | 2.0 | 60 | 60 | 61 | 0 | 0 | 2 | False | PASS |
| checkpoint_storm | 5 | 3.0 | 76 | 76 | 77 | 0 | 0 | 2 | False | PASS |
| checkpoint_storm | 6 | 4.0 | 92 | 92 | 93 | 0 | 0 | 3 | False | PASS |
| compact_storm | 1 | 0.0 | 25 | 25 | 26 | 0 | 0 | 1 | False | PASS |
| compact_storm | 2 | 0.5 | 50 | 50 | 51 | 0 | 0 | 2 | False | PASS |
| compact_storm | 3 | 1.0 | 75 | 75 | 76 | 0 | 0 | 1 | False | PASS |
| compact_storm | 4 | 2.0 | 100 | 100 | 101 | 0 | 0 | 5 | False | PASS |
| compact_storm | 5 | 3.0 | 126 | 126 | 127 | 0 | 0 | 2 | False | PASS |
| compact_storm | 6 | 4.0 | 152 | 152 | 153 | 0 | 0 | 1 | False | PASS |

**Gate:** `python tools/gates/chaos_gate.py` → `M5_T3_GATE_OK` (report invariants + all required rows + AOT suite `M5_T3_TESTS_OK`).
**Static gate:** `python tools/static_gate.py` → `gate=PASS`, 0 blocking diagnostics, max complexity 199.
**CI gate:** `python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/2026-12-28-m5-t3` → **9/9 PASS** — 33/33 AOT suites (including `tests/test_chaos_faults.matrix`), static gate PASS (max complexity 199, 0 blocking), coverage 33/33 suites src 63.63% / core 80.34%, sql_corpus PASS (459 cases: 457 pass / 2 known diffs / 0 fail), fuzz smoke + harness smoke PASS, 7/7 driver checks PASS.

## 4. Defects found and fixed during M5-T3 `[VERIFIED]`

1. **Newest-MANIFEST-slot bit rot silently lost the last checkpoint's rows** (`src/storage/engine.matrix`). The dual-slot manifest relies on the alternate slot as a fallback, but `checkpoint` deleted the previous WAL (`wal_{old_wal_seq}`) immediately after writing the new manifest. When the newest slot later bit-rotted, `manifest_load` fell back to the previous generation, whose referenced WAL file no longer existed: `wal_scan` on a missing file returns an empty record list, so recovery succeeded with the rows flushed at the last checkpoint missing (probe: 5 acked rows → 3 recovered, `verify` reported only a warning). **Fix:** `checkpoint` keeps `wal_{old_wal_seq}` (the previous manifest slot's recovery WAL) and retires only `wal_{old_wal_seq - 1}` (older than the previous generation), so at most two WAL files exist; the fallback slot now recovers all 5 rows losslessly (`bitrot_manifest_newest_slot` row: `recovered_rows=5, lost_acked=0`, warning `manifest_slot_0_invalid_or_empty`, `verify_ok=true`).
2. **`dir_fsync` errors were silently ignored** in `StorageEngine.checkpoint` and `manifest_write` (`src/storage/engine.matrix`, `src/storage/manifest.matrix`). An EIO on the directory fsync after writing a segment or the manifest still returned success, so the directory entry durability was not guaranteed on power loss. **Fix:** both now propagate `dir_fsync` errors (`eio_checkpoint_dir_fsync` row: `cp1_err="sim_eio: injected EIO at op 34 (dir_fsync)"`, 3 acked rows recovered, verify ok).

Because the WAL-retention fix removes a no-op delete of a non-existent `wal_0.wal` from checkpoint traces, the M5-T1 evidence was re-run: checkpoint workload trace 72 → 71 ops, crash sweep **194/194** (all pass), fault matrix 16/16, txn 12/12, repl 5/5, replay 8/8; `tools/gates/sim_gate.py` now derives the expected sweep run count from the report (every disk op × `{power, kill}`) instead of a fixed 196 constant.

## 5. Limits / non-claims `[NON-CLAIM]`

- Disk faults (ENOSPC, EIO, short write, torn page, bit rot, slow fsync, read EIO, capacity cap) use the deterministic simulation backend (virtual disk/clock), not physical disk fault injection; the real-process rows exercise the real OS process and real filesystem only for kill -9.
- Kill -9 step sweep kills at workload step boundaries (the worker pauses 30 ms after printing `STEP k` so the kill lands before the step executes); mid-operation kills are the 18 randomized-delay storm rounds, not an exhaustive sweep of every internal WAL instruction (deterministic torn/torn-page rows cover mid-write states in the simulator).
- Network partition/asymmetric delay use a user-space TCP proxy on loopback (blackhole and per-direction delay), not kernel `netem` or multi-host networks. Promotion uses the operator path `promote_standby`; the measured 7 ms is a loopback promote, not the automated witness-driven failover RTO ≤ 30 s required by M5-G2 (still open).
- Clock skew is applied to the simulation clock at the lease API level; the host system clock is not modified.
- Memory pressure covers the cooperative `memctrl` policy, SQL `work_mem` budget OOM (SQLSTATE 53200) in-process and over real pgwire with rollback and retry; it does not test the host/cgroup OOM killer or YamOS PSI integration (M7/YamOS scope).
- Kill -9 rows cover the durable `StorageEngine` commit/WAL/checkpoint/compact path, not a `ysbased serve` server process.
- No 24 h fuzz, 30-day soak or certification claim (m5-t4, m5-t5, M5-G1).

## 6. Reproduce

```bash
python tools/reliability/chaos_runner.py            # -> M5_T3_CHAOS_OK, writes docs/benchmarks/results/reliability/m5_t3_chaos.json
python tools/gates/chaos_gate.py           # -> M5_T3_GATE_OK
spid3r build tests/test_chaos_faults.matrix --release -o build/ci/test_chaos_faults.exe
build/ci/test_chaos_faults.exe              # -> M5_T3_TESTS_OK
python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/2026-12-28-m5-t3
```
