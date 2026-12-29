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

## 2. Spid3r Defect Status (`spid3r/bugs.html`, Verified 29 Dec 2026)

- **`BUG-003` (`[P1]` FIXED in v1.7.5):** Refcounted `Arc<UpvalueSlot>` closure environments; `tests/test_spid3r_fixes.matrix` AOT run of 1,000 fresh `QueryBudget` (64 KiB arena) `SELECT 1` calls stayed flat (`live_cells 224 -> 229`, `delta=5`). Per-session budget pooling is retained for allocation efficiency.
- **`OBS-004` (`[P1]` FIXED in v1.7.5):** Same `Arc<UpvalueSlot>` root cause; `tests/test_spid3r_fixes.matrix` AOT run of 1,500 table-reading `SELECT`s stayed flat (`live_cells 229 -> 238`, `delta=9`).
- **`BUG-004` (`[P1]` FIXED in v1.7.5):** `json_parse()` validates opening `"` before slicing UTF-8. YSBASE ASCII pre-checks removed from `src/repl/raft.matrix` and `src/storage/columnar_disk.matrix`; malformed UTF-8 JSON returns a catchable error and valid UTF-8 JSON parses cleanly.
- **`BUG-002`, `BUG-005`, `OBS-001`, `OBS-003` (`FIXED` in v1.7.5):** All verified in YSBASE (`tests/test_spid3r_fixes.matrix`, bit-identical same-filename `ysbased.exe` AOT rebuilds). `OBS-002` (native-tls server mTLS / session resumption) remains `OPEN` upstream and fail-closed in YSBASE.

## 3. Hard Cgroup v2 / OS OOM Safety

- `memory.high` maps to `PRESSURE_WARN`/`PRESSURE_HIGH` (`25%–50%` page cache
  shrink + TTL sweep + explicit `gc_collect()`).
- `memory.max` hard guard maps to `PRESSURE_CRITICAL` (`75%` shrink +
  `madvise` drop + SQLSTATE `53200: out_of_memory` refusal on new arena leases)
  before the kernel OOM killer can terminate `ysbased`.
