<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/ysbase-logo-dark.svg">
    <img alt="YSBASE — Memory-First Hybrid SQL Engine" src="assets/ysbase-logo.svg" width="440">
  </picture>
</p>

<p align="center">
  A memory-first hybrid relational database engine built in <a href="https://github.com/needyamin/spid3r">Spid3r</a> &mdash; sub-millisecond hot lookups, shard-per-core MVCC, and durable group-commit storage.
</p>

---

## About YSBASE

YSBASE puts hot cache tables, atomic counters, and ACID relational tables behind one engine — replacing separate Redis and PostgreSQL stacks for workloads that need both speed and consistency. It compiles to a standalone native binary with zero third-party C dependencies on desktop hosts today, with a clean platform boundary ready for YamOS (`x86_64-unknown-yamos`).

- **Zero-GC hot tier:** Flat typed columns (`list<int>`, `list<float>`, packed null bitsets) paired with ping-pong off-heap `IoBuf`/`ArenaSlice` varlen slabs.
- **Fast indexes:** Open-addressed Robin-Hood hash index (`O(1)` PK/unique lookups, backward-shift delete) and composite slot-based B+Tree (`ASC`/`DESC` range scans).
- **Per-table durability modes:** Designed for `STRICT` (sync WAL, RPO 0), `TURBO` (group-async flush), and `CACHE` (RAM + hierarchical TTL wheel + bounded LRU eviction) in one schema.
- **Shard-per-core MVCC:** `u64 commit_seq` snapshots (`READ COMMITTED` / `REPEATABLE READ`), dead-version reclamation, lock-free atomic counters, and a deadlock-free 2PC coordinator using canonical shard-lock ordering.
- **YSBASE Studio desktop Console:** Built-in zero-CDN SQL workbench, schema/data browser, visual table designer, Security Center, and live Monitor (light/dark/system themes) over `pgwire v3` — available as both a standalone web server (`ysbase-console.exe`) and a single-file desktop app (`ysbase-console-desktop.exe` using `window.spid3r.invoke` IPC).
- **Strict portability boundary:** Every OS, file, network, TLS, poller, clock, and CSPRNG call lives inside `src/platform/`, enforced by CI lint.

---

## Quick Start

Requires **Spid3r v1.7.5+**. *(If `spid3r` on your `PATH` is older, invoke the v1.7.5 binary directly, e.g. `..\spid3r\target\release\spid3r.exe`.)*

### Build & Run

```powershell
# Build database server & Console
spid3r build src/main.matrix --release -o build/ysbased.exe
spid3r build src/console/main.matrix --release -o build/ysbase-console.exe

# Optional native desktop Console wrapper (single-file bundle via spid3r-gui)
spid3r gui src/console/desktop.matrix --dry-run
spid3r bundle src/console/desktop.matrix --target desktop --single-file --stub <spid3r-gui.exe> -o build/ysbase-console-desktop.exe

# Run
.\build\ysbased.exe version
.\build\ysbased.exe status
.\build\ysbased.exe serve --listen 127.0.0.1:5432
.\build\ysbase-console.exe --listen 127.0.0.1:8080 --db 127.0.0.1:5432
.\build\ysbase-console-desktop.exe   # connects to 127.0.0.1:5432 via desktop IPC
```

Default dev Console accounts (role-mapped, owner/superuser logins blocked; default passwords match usernames): `admin`/`admin` (`ys_admin`), `editor`/`editor` (`ys_editor`), `analyst`/`analyst` (`ys_readonly`). Override passwords via `--admin-pass` / `--editor-pass` / `--analyst-pass` or `YSBASE_CONSOLE_*_PASS`. Non-loopback binds require `--tls-cert <pkcs12_path>`.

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
assets/                  # Permanent brand logo assets (SVG, PNG, multi-size ICO)
src/
├── main.matrix          # CLI entrypoint (version, status, serve, verify, help)
├── platform/            # Sole OS/I/O boundary (mod, host, yamos_adapter, shm_ring, memctrl, sec_anchors)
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
├── console/             # YSBASE Studio Console (zero-backdoor pgwire v3 web + desktop IPC UI, ui/ui_css/ui_js)
├── auth/                # TLS 1.3 policy, SCRAM-SHA-256, enrollment keys, RBAC
├── crypto/              # KeyRing (0600 ACL + HKDF), AES-256-GCM page/WAL enc, rotation, envelope & blind index
├── audit/               # SQL fingerprinting, SHA-256 hash chain, Ed25519 Merkle checkpoints
├── repl/                # WAL streaming (sync/async), WitnessLease fencing_epoch, promote & rebuild
├── backup/              # Encrypted full/incremental backup, WAL archiver, append-only receiver, PITR
├── ops/                 # Admission control (53300/53200), Prometheus metrics, slow-query log, watermarks
tests/                   # Differential suites (tree / vm / AOT) + 6-target fuzz corpus
benchmarks/              # Micro-benchmark spikes (S1–S3), 50M soak, vs PG16/Redis & OLTP soak
docs/adr/                # Architecture decision records (ADR-001 through ADR-004)
tools/                   # Boundary linter & external RSS soak monitor
```

---

## Progress & Measured Benchmarks

**Status:** Core engine, SQL v1.0 (**6/6 live external drivers PASS over TLS 1.3 / loopback**), `--data-dir` CRC32C SQL WAL persistence, YSBASE Studio Console, enterprise security/RLS/audit, HA replication & PITR, partitioning & backpressure, 3-way **YSBASE + Redis 7 + PostgreSQL 16** benchmarks, and Stage-2 YamOS integration (`build/ysbased.elf` 10.18 MB w/ `SEC-B`, **15/15** test suites + FastPath bench on booted YamOS QEMU) are verified. Literal 24-hour wall-clock soak/fuzz runs, bare-metal NVMe benchmarks, and YamWeb mbedTLS `hostfwd` load testing remain open (see [implementation_plan.html](implementation_plan.html), [PHASE7_BENCHMARK_REPORT.md](docs/benchmarks/PHASE7_BENCHMARK_REPORT.md) & [PHASE8_YAMOS_QEMU_REPORT.md](docs/benchmarks/PHASE8_YAMOS_QEMU_REPORT.md)).

| Suite | Key Measured Result |
| :--- | :--- |
| **Spike S1** — Robin-Hood + `IoBuf` (`10M` ops) | `47.4M–50.6M ops/s` pure · `6.29M–6.35M ops/s` + slab (`p50 177–185 ns`, `p99 291–491 ns`, `0` GC pauses) |
| **Spike S2** — Group-commit WAL (`160 B` + `crc32c`) | `file_fsync`: `360` (`b1`) → **`196,332 commits/s`** (`b256`, **`545.4x`**) · `crc_verify=OK` |
| **Spike S3** — Cold-page `deflate` (`16 KiB` pages) | JSON: `204 B` (`80.3x`, **`663.5 MB/s`** decomp) · Random: `SKIP_RAW` · `1 MiB` chunks (`< 16 MiB` limit) |
| **In-Memory 50M Soak** (`4` shards, `MODE_CACHE`) | **`380,802 ops/s`** · `4.88M` LRU evictions · `1,016` slab compactions · `0` GC pauses · **`-0.05 MiB` RSS drift** (`14.62 MiB` peak) |
| **Kill-9 Crash Recovery & Verify** | `wal_storm`, `checkpoint_storm`, `compact_storm`: **`0` lost `STRICT` txns** (`0–6 ms` replay) · cold lookup = exact **`1 × 16 KiB`** page · bit-flips caught by `ysbased verify` |
| **FastPath vs Full SQL** | Full SQL: `10,742 ops/s` (`p50 93.8 us`) · **FastPath: `547,511 ops/s` (`p50 1.9 us`)** → **`49.0x` lower p50, `51.0x` higher throughput** |
| **Console E2E** | Zero backdoor imports (`9` files) · strict CSP (`unsafe-inline` denied, zero CDN/inline styles) · `HttpOnly; SameSite=Strict` + CSRF + `429` lockout · non-loopback TLS guard · `ys_readonly`/`ys_editor`/`ys_admin` isolation · desktop IPC Studio workbench (gutter, formatter, snippets, visual table designer, Security & Monitor dashboards) → **`PASS`** |
| **Security, RLS, Crypto & Audit** | TLS 1.3 (`28000`) · RFC 7677 `SCRAM-SHA-256` (`28P01`) · `NOLOGIN` owner + conn cap (`53300`) · `PUBLIC` default-deny + column grants (`42501`) · **zero cross-tenant RLS leaks** (SELECT/FastPath/JOIN/view/subquery/UPDATE/DELETE/unset) · live AES-256-GCM key rotation (`v1→v2→v3`) · crypto-shred · **1-byte audit tamper caught** by Ed25519 Merkle → **`PASS`** |
| **HA Failover, Backup & PITR** | Live TCP WAL streaming (sync ACK **RPO 0**, async lag) · partition drill + `promote` (**`rto_ms 3–6 ms`**, **`57P03 FENCED`**, 0 split-brain) · rebuild-as-standby exact checksum · encrypted full + inc + WAL archive + PITR (`--to-lsn`/`--to-time`) · 1-byte tamper rejected · append-only receiver (`401`/`201`/`409`/`403`) → **`PASS`** |
| **Partitioning, Overload, Fuzz & Bench** | `RANGE`/`HASH` + `EXPLAIN` pruning + instant file-drop + `FORCE RLS` · 5× burst (`80` vs cap `16`): **`ok=16, shed_53300=64, other=0`** · `/metrics` scrape-only (`405` on write) · 6-target fuzz (`60,000` ops, caught & fixed `wr_read_cstr` UTF-8 crash) · 15s OLTP soak (`458k` ops, `0` RLS leaks, `0` CRC errors) · embedded `CACHE` **`1.20M–1.63M ops/s`** (`0.3–0.4 us` p50), `STRICT_B64` **`40.9k ops/s`** vs PG16 `pgbench_tpcb_rw` `529.8 ops/s` vs Redis 7 `AOF_SYNC` `299.0 ops/s` (see [PHASE7_BENCHMARK_REPORT.md](docs/benchmarks/PHASE7_BENCHMARK_REPORT.md)) → **`PASS`** *(24h soak/fuzz pending)* |

### Capabilities

- [x] **Portability & Spikes** — `src/platform/` adapter, boundary linter, and feasibility spikes (S1–S4)
- [x] **Hot Tier & MVCC** — Zero-GC `MemTable`/`VarSlab`, Robin-Hood & B+Tree indexes, TTL/LRU/atomics, MVCC, shards, 2PC
- [x] **Durable Storage** — Group-commit WAL, `sql_wal` `--data-dir` durability, `16 KiB` / `2 MiB` paged segments, Bloom filters, `PageCache`, `MANIFEST`, crash recovery & `ysbased verify`
- [x] **SQL & `pgwire v3`** — 0-planner FastPath (`49x` p50), SQL v1.0, Catalog, Planner, Budgets, **6/6 live external drivers PASS over TLS 1.3**
- [x] **Studio Console** — `ysbase-console.exe` + `ysbase-console-desktop.exe` (strictly over `pgwire v3` + desktop IPC)
- [x] **Enterprise Security** — TLS 1.3, SCRAM-SHA-256, RBAC, `FORCE RLS`, AES-256-GCM rotation, Ed25519 audit chain
- [x] **HA & Recovery** — WAL streaming, fencing epoch, failover/rebuild, encrypted backups, append-only receiver & PITR
- [~] **Scale & Benchmarks** — Partitioning, backpressure, scrape-only metrics, 6-target fuzz & 3-way benchmarks (**YSBASE + Redis 7 + PostgreSQL 16** live in [PHASE7_BENCHMARK_REPORT.md](docs/benchmarks/PHASE7_BENCHMARK_REPORT.md)) *(literal 24h soak/fuzz pending)*
- [~] **YamOS Stage 2** — `yamos_adapter`, `shm_ring`, `memctrl`, `sec_anchors`, `sql_wal`, `build/ysbased.elf` 10.18 MB + `SEC-B` Ed25519 pinning, dual-signed `ysbased.ypkg`, `yamd`/`ypkg3`, `pg16d` migrator, **[15/15 suites + FastPath bench on booted YamOS QEMU](docs/benchmarks/PHASE8_YAMOS_QEMU_REPORT.md)** *(24h soak / bare-metal NVMe / YamWeb mbedTLS load pending)*

---

## Documentation

- [Developer Documentation](docs/dev.html) — Full offline portal (architecture, benchmarks, SQL, security, CLI & roadmap)
- [Implementation Plan](implementation_plan.html) — Interactive checklist-driven plan and audit
- [Benchmark Report](docs/benchmarks/PHASE7_BENCHMARK_REPORT.md) — YSBASE vs Redis 7 vs PostgreSQL 16 numbers & honest win/loss matrix
- [ADR-001](docs/adr/ADR-001-storage-page-format.md) — Storage page & segment format (`16 KiB` / `2 MiB`)
- [ADR-002](docs/adr/ADR-002-durability-modes.md) — Durability modes (`STRICT` / `TURBO` / `CACHE`) & WAL group commit
- [ADR-003](docs/adr/ADR-003-sql-subset-v1.md) — SQL subset v1.0 & driver compatibility contract
- [ADR-004](docs/adr/ADR-004-stage2-yamos-pal-gaps.md) — Stage 1 portable primitives vs Stage 2 YamOS PAL gaps

---

## Repository Boundary

See [AGENTS.md](AGENTS.md). 100% of YSBASE lives inside this repository — Spid3r remains a general-purpose programming language, and all OS-specific calls stay isolated behind `src/platform/`.
