# ADR-002: Durability Modes (`STRICT` / `TURBO` / `CACHE`) & WAL Group Commit

- **Status:** Accepted (Phase 0 Spike S2 verified)
- **Date:** 2026-12-26

## Context
Synchronous per-transaction `fsync` limits write throughput to a few hundred commits/sec on desktop NVMe. Yet hybrid cache + relational workloads need both RPO-0 ACID tables and Redis-speed ephemeral tables in one schema.

## Decision
Support three explicit per-table durability modes:
1. **`STRICT` (default):** Append to shard WAL and wait for durable group-commit `file_fdatasync`/`file_fsync` (and sync standby ack when configured in Phase 6) before returning commit success. **RPO 0.**
2. **`TURBO`:** Append to shard WAL and ack immediately; flush/sync on a `1–5 ms` background group epoch timer. High throughput with bounded small-window crash exposure.
3. **`CACHE` (`UNLOGGED`):** RAM-only hot tier (`list<int>`/`list<float>` + off-heap `IoBuf` slab) with native row `TTL` and bounded LRU eviction. Zero WAL writes; lost on restart.

### WAL Binary Record Format (`160 B` fixed header + payload for Spike S2; length-prefixed in Phase 2)
```text
[0..8]      u64  lsn (LE)
[8..16]     u64  commit_seq (LE)
[16..20]    u32  record_type (LE; 1 = PUT, 2 = DEL, 3 = COMMIT, 4 = CHECKPOINT)
[20..24]    u32  payload_len (LE)
[24..24+N]  u8[] payload bytes
[end-4..end] u32 crc32c over preceding bytes (LE)
```
WAL batches are assembled in a reusable off-heap `IoBuf` (zero GC allocations) before issuing a single sequential write + flush + sync.

## Evidence (Phase 0 Spike S2 — `build/spike_s2_wal.exe`, desktop NVMe, `100` rounds/batch)
| Sync Call | Batch `1` | Batch `16` | Batch `64` | Batch `256` | Speedup (`256` vs `1`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `file_fsync` | `360 commits/s` (`2,776 us/sync`) | `5,760 commits/s` (`2,777 us/sync`) | `31,797 commits/s` (`2,012 us/sync`) | **`196,332 commits/s`** (`1,303 us/sync`) | **`545.4x`** |
| `file_fdatasync` | `815 commits/s` (`1,225 us/sync`) | `13,125 commits/s` (`1,219 us/sync`) | `48,593 commits/s` (`1,317 us/sync`) | **`188,871 commits/s`** (`1,355 us/sync`) | **`231.7x`** |

- All `8` passes verified every record LSN and `crc32c` on readback (`crc_verify=OK`).
- Gate threshold (`>= 10x`) exceeded by **54.5x** (`545.4x` measured).

## Consequences
- Group-commit makes `STRICT` RPO-0 durability practical at tens to hundreds of thousands of commits/sec per NVMe shard.
- At batch size `1–64`, `file_fdatasync` is **1.5x–2.3x faster** than `file_fsync` on this host (`815` vs `360` commits/s at batch 1) and is the preferred Stage 1/2 WAL sync primitive; at batch `256`, both saturate around `~1.3 ms/sync` (`~190k commits/s`).
