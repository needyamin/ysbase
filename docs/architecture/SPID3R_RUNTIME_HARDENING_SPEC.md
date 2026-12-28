# Spid3r Runtime Hardening Specification (Cross-Repo Contract)

This document defines the runtime hardening contract coordinated between
**YSBASE** and the independent **Spid3r** programming language repository
(`C:\Users\needyamin\OneDrive\Desktop\spid3r`).

## 1. GC Pause Target (`< 1 ms` under 100 GiB Heap)

- **Target:** Worst-case stop-the-world (STW) pause `< 1,000 us` (`1 ms`)
  under sustained write workloads on multi-GB / 100 GiB heaps.
- **Required Runtime Design (Spid3r repo):**
  - Off-heap zero-GC `IoBuf` / `ArenaSlice` storage for buffer pool pages,
    WAL buffers, and network frame I/O so large data sets never enter the GC heap.
  - Incremental SATB + 512 B card-table YamGC marking (`collect_full`) with
    bounded root-scanning slices per safepoint.
- **YSBASE Side (`src/ops/mem_governor.matrix`):**
  - Enforces deterministic per-subsystem accounting (`buffer_pool`,
    `query_work_mem`, `raft_log`, `wal_buf`, `connections`) with explicit
    `ArenaLease` acquire/release tracking and `check_gc_pause_sla()` asserting
    `gc_stats().max_stw_us < 1000`.

## 2. Known Open Spid3r Defects Tracked in `spid3r/bugs.html`

- **`BUG-003` (`[P1]` OPEN):** Fresh `ArenaSlice`-holding class instance passed
  to `execute_stmt` SELECT path retained under AOT. *YSBASE workaround:*
  pooled per-session `QueryBudget` re-armed per statement.
- **`OBS-004` (`[P1]` UNCONFIRMED):** ~2 YamGC cells retained per table-reading
  SELECT execution under AOT.
- **`BUG-004` (`[P1]` OPEN):** `json_parse()` UTF-8 char-boundary panic on
  malformed non-ASCII JSON (`src/stdlib/mod.rs:5815:30`). *YSBASE workaround:*
  ASCII pre-check in `src/repl/raft.matrix` and `src/storage/columnar_disk.matrix`.

## 3. Hard Cgroup v2 / OS OOM Safety

- `memory.high` maps to `PRESSURE_WARN`/`PRESSURE_HIGH` (`25%–50%` page cache
  shrink + TTL sweep + explicit `gc_collect()`).
- `memory.max` hard guard maps to `PRESSURE_CRITICAL` (`75%` shrink +
  `madvise` drop + SQLSTATE `53200: out_of_memory` refusal on new arena leases)
  before the kernel OOM killer can terminate `ysbased`.
