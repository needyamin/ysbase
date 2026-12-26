# YSBASE

A memory-first hybrid relational database engine built in [Spid3r](https://github.com/needyamin/spid3r) — designed for sub-millisecond hot lookups, shard-per-core MVCC, and durable group-commit storage.

---

## About YSBASE

YSBASE puts hot cache tables, atomic counters, and ACID relational tables behind one engine — replacing separate Redis and PostgreSQL stacks for workloads that need both speed and consistency. It compiles to a standalone native binary with zero third-party C dependencies on desktop hosts today, with a clean platform boundary ready for YamOS (`x86_64-unknown-yamos`).

- **Zero-GC hot tier:** Flat typed columns (`list<int>`, `list<float>`, packed null bitsets) paired with ping-pong off-heap `IoBuf`/`ArenaSlice` varlen slabs.
- **Fast indexes:** Open-addressed Robin-Hood hash index (`O(1)` PK/unique lookups, backward-shift delete) and composite slot-based B+Tree (`ASC`/`DESC` range scans).
- **Per-table durability modes:** Designed for `STRICT` (sync WAL, RPO 0), `TURBO` (group-async flush), and `CACHE` (RAM + hierarchical TTL wheel + bounded LRU eviction) in one schema.
- **Shard-per-core MVCC:** `u64 commit_seq` snapshots (`READ COMMITTED` / `REPEATABLE READ`), dead-version reclamation, lock-free atomic counters, and a deadlock-free 2PC coordinator using canonical shard-lock ordering.
- **Strict portability boundary:** Every OS, file, network, TLS, poller, clock, and CSPRNG call lives inside `src/platform/`, enforced by CI lint.

---

## Quick Start

Requires **Spid3r v1.7.5+**. *(If `spid3r` on your `PATH` is older, invoke the v1.7.5 binary directly, e.g. `..\spid3r\target\release\spid3r.exe`.)*

### Build & Run

```powershell
spid3r build src/main.matrix --release -o build/ysbased.exe
.\build\ysbased.exe version
.\build\ysbased.exe status
```

### Verify & Test

```powershell
# Enforce src/platform/ OS isolation boundary
python tools/check_platform_boundary.py --self-test
python tools/check_platform_boundary.py

# Validate project overlay config
spid3r config validate

# Run test suites across tree, vm, and AOT
spid3r run --engine tree tests/test_memtier_and_indexes.matrix
spid3r run --engine vm tests/test_memtier_and_indexes.matrix
spid3r build tests/test_memtier_and_indexes.matrix --release -o build/test_memtier_and_indexes.exe
.\build\test_memtier_and_indexes.exe
```

Run the remaining suites (`tests/test_platform_host.matrix`, `tests/test_robin_hood.matrix`, `tests/test_mvcc_and_shards.matrix`) the same way.

### Benchmarks & Soak

```powershell
spid3r build benchmarks/spike_s1_hash.matrix --release -o build/spike_s1_hash.exe
.\build\spike_s1_hash.exe

spid3r build benchmarks/spike_s2_wal.matrix --release -o build/spike_s2_wal.exe
.\build\spike_s2_wal.exe

spid3r build benchmarks/spike_s3_compress.matrix --release -o build/spike_s3_compress.exe
.\build\spike_s3_compress.exe

spid3r build benchmarks/soak_phase1_50m.matrix --release -o build/soak_phase1_50m.exe
python tools/run_phase1_soak.py
```

---

## Project Layout

```text
src/
├── main.matrix          # CLI entrypoint (version, status, serve, verify, help)
├── platform/            # Sole OS/I/O boundary (mod, host, yamos stub)
├── memtier/             # Flat typed MemTable, ping-pong VarSlab, TTL wheel, LRU, atomics
├── index/               # Robin-Hood hash index & composite slot-based B+Tree
├── txn/                 # MVCC manager, sharded engine, 2PC coordinator
├── storage/             # Group-commit WAL, 16 KiB/2 MiB segments, Bloom, PageCache, MANIFEST, verify
├── sql/                 # Lexer, parser, AST, types, uuidv7, SQLSTATE errors
├── catalog/             # TableStore, pg_catalog, information_schema, ys_* views
├── fastpath/            # 0-planner prepared PK micro-op compiler & executor
├── plan/                # Cost-based planner, plan cache, EXPLAIN
├── exec/                # QueryBudget (ArenaSlice/timeouts/work_mem) & batch executor
├── wire/                # pgwire v3 framing (1 MiB cap) & TCP server
└── ...                  # Stubs ready for Phases 4–8 (console, auth, crypto, audit, repl, backup, ops)
tests/                   # Differential suites (tree / vm / AOT)
benchmarks/              # Phase 0 spikes (S1–S3) & Phase 1 50M-op soak
docs/adr/                # Architecture decision records (ADR-001 through ADR-004)
tools/                   # Boundary linter & external RSS soak monitor
```

---

## Progress & Measured Benchmarks

**Status:** Phases **0–2** complete and gated · Phase **3** implemented (`p3-t1`–`p3-t8` & `p3-g2` PASS; `p3-g1` awaits external `psql`/`psycopg`/`pgx`/`pg`/JDBC binaries) · Phases **4–8** planned (see [implementation_plan.html](implementation_plan.html)).

| Suite | Key Measured Result |
| :--- | :--- |
| **Spike S1** — Robin-Hood + `IoBuf` (`10M` ops) | `47.4M–50.6M ops/s` pure · `6.29M–6.35M ops/s` + slab (`p50 177–185 ns`, `p99 291–491 ns`, `0` GC pauses) |
| **Spike S2** — Group-commit WAL (`160 B` + `crc32c`) | `file_fsync`: `360` (`b1`) → **`196,332 commits/s`** (`b256`, **`545.4x`**) · `crc_verify=OK` |
| **Spike S3** — Cold-page `deflate` (`16 KiB` pages) | JSON: `204 B` (`80.3x`, **`663.5 MB/s`** decomp) · Random: `SKIP_RAW` · `1 MiB` chunks (`< 16 MiB` limit) |
| **Phase 1 Soak** — `50M` ops (`4` shards, `MODE_CACHE`) | **`380,802 ops/s`** · `4.88M` LRU evictions · `1,016` slab compactions · `0` GC pauses · **`-0.05 MiB` RSS drift** (`14.62 MiB` peak) |
| **Phase 2 Kill-9 Crash & Verify** | `wal_storm`, `checkpoint_storm`, `compact_storm`: **`0` lost `STRICT` txns** (`0–6 ms` replay) · cold lookup = exact **`1 × 16 KiB`** page · bit-flips caught by `ysbased verify` |
| **Phase 3 FastPath vs Full SQL** | Full SQL: `10,742 ops/s` (`p50 93.8 us`) · **FastPath: `547,511 ops/s` (`p50 1.9 us`)** → **`49.0x` lower p50, `51.0x` higher throughput** |

### Roadmap

- [x] **Phase 0** — Bootstrap, `src/platform/` adapter, boundary linter, spikes S1–S4
- [x] **Phase 1** — Zero-GC `MemTable`/`VarSlab`, Robin-Hood & B+Tree indexes, TTL/LRU/atomics, MVCC, shards, 2PC
- [x] **Phase 2** — Group-commit WAL, `16 KiB` / `2 MiB` paged segments, Bloom filters, `PageCache`, `MANIFEST`, crash recovery & `ysbased verify`
- [~] **Phase 3** — `pgwire v3`, 0-planner FastPath (`49x` p50), SQL v1.0, Catalog, Planner & Budgets *(external drivers `psql`/`psycopg`/`pgx`/`pg`/JDBC pending install)*
- [ ] **Phase 4** — YSBASE Console UI (strictly over `pgwire v3`)
- [ ] **Phase 5** — TLS 1.3, SCRAM-SHA-256, RBAC, `FORCE RLS`, encryption, audit chain
- [ ] **Phase 6** — Replication, fencing, backup, PITR
- [ ] **Phase 7** — Partitioning, backpressure, fuzzing & benchmarks vs Redis / PostgreSQL
- [ ] **Phase 8** — YamOS Stage 2 adapter (`YamRing`, `HugePage SHM`, TPM 2.0, `pg16d` replacement)

---

## Documentation

- [Implementation Plan](implementation_plan.html) — Interactive checklist-driven plan and audit
- [ADR-001](docs/adr/ADR-001-storage-page-format.md) — Storage page & segment format (`16 KiB` / `2 MiB`)
- [ADR-002](docs/adr/ADR-002-durability-modes.md) — Durability modes (`STRICT` / `TURBO` / `CACHE`) & WAL group commit
- [ADR-003](docs/adr/ADR-003-sql-subset-v1.md) — SQL subset v1.0 & driver compatibility contract
- [ADR-004](docs/adr/ADR-004-stage2-yamos-pal-gaps.md) — Stage 1 portable primitives vs Stage 2 YamOS PAL gaps

---

## Repository Boundary

See [AGENTS.md](AGENTS.md). 100% of YSBASE lives inside this repository — Spid3r remains a general-purpose programming language, and all OS-specific calls stay isolated behind `src/platform/`.
