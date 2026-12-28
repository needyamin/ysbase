# YSBASE Architecture Description (ISO/IEC/IEEE 42010:2022 aligned)

- **Document ID:** YS-ARCH-001 · **Version:** 1.0 (M1) · **Date:** 2026-12-26 · **Owner:** Architecture lead
- **Standard alignment:** ISO/IEC/IEEE 42010:2022 — architecture description with identified stakeholders, concerns, viewpoints, views and architecture decisions. This is an engineering mapping, not a certification claim.
- **System of interest:** YSBASE 0.1.0 — memory-first hybrid relational database engine built on Spid3r 1.7.5, running on desktop hosts (Stage 1) and YamOS `x86_64-unknown-yamos` (Stage 2).

## 1. Architecture stakeholders and concerns

| Stakeholder | Concerns | Addressed by (viewpoint) |
| :--- | :--- | :--- |
| Project owner / product | scope, claim honesty, phase gates, no fabricated numbers | Quality & measurement, Evolution |
| Application developers | SQL surface, `pgwire v3` compatibility, error codes, drivers | Context, Module, Runtime |
| DBAs / operators | durability modes, WAL/backup/PITR, HA, metrics, capacity, upgrade path | Data/storage, Deployment, Runtime |
| Security & compliance | TLS 1.3, SCRAM, RBAC, `FORCE RLS`, encryption/rotation, audit chain, secrets | Security, Module |
| Performance engineers | tail latency, throughput, fair benchmarking, memory footprint | Quality & measurement, Runtime |
| Maintainers / contributors | modularity, testability, ADRs, coverage, static analysis | Module, Evolution |
| Platform / YamOS integrators | OS isolation boundary, YamRing/SHM/TPM/mbedTLS adapters, zero engine changes outside `src/platform/` | Deployment, Module, Evolution |

## 2. Architecture viewpoints and views

| Viewpoint | Concerns framed | View (artifact) | Where |
| :--- | :--- | :--- | :--- |
| **Context** | external clients, protocols, peers, repository boundaries | client/protocol context; 3-repo boundary (YSBASE / Spid3r / YamOS) | `docs/dev.html#architecture`, `AGENTS.md` |
| **Module / structure** | decomposition, dependencies, isolation | `src/` module map: `platform`, `memtier`, `index`, `txn`, `storage`, `sql`, `catalog`, `fastpath`, `plan`, `exec`, `wire`, `console`, `auth`, `crypto`, `audit`, `repl`, `backup`, `ops` | `README.md` Project Layout, §4 below |
| **Runtime** | request path, FastPath, shard routing, MVCC, group commit, HA streaming | layered runtime diagram | `masterplan.html` §7, `docs/dev.html` |
| **Data / storage** | page/segment format, WAL record format, durability modes, manifests, PITR | 16 KiB pages in 2 MiB segments, CRC-32C, Bloom + fence pointers, dual-slot MANIFEST | ADR-001, ADR-002, `docs/dev.html#storage` |
| **Deployment** | single binary, console, systemd/ypkg, YamOS ELF, containers/operator (M7) | binaries, ports, CLI, data dirs, platform adapter | `README.md`, ADR-004, `masterplan.html` §7 |
| **Security** | threat model, trust boundaries, keys, audit | TLS 1.3 policy, SCRAM-SHA-256, RBAC, RLS, AES-256-GCM envelope/rotation, Ed25519 audit chain | `docs/dev.html#security`, Phase 5 suites |
| **Quality & measurement** | quality model, test process, coverage, static analysis, benchmarks | 9-characteristic register, test plan, static/coverage reports, harness v2 | `docs/quality/*`, `docs/benchmarks/harness_report.md` |
| **Evolution** | phases, ADRs, compatibility, deprecation | M0–M8 master plan, release train, ADR register | `masterplan.html`, `docs/adr/` |

## 3. Architecture decisions register

| ADR | Decision | Status | File |
| :--- | :--- | :--- | :--- |
| ADR-001 | Storage page & segment format (`16 KiB` pages / `2 MiB` segments, CRC-32C, Bloom, DEFLATE, 1 MiB wire cap) | Accepted | `docs/adr/ADR-001-storage-page-format.md` |
| ADR-002 | Durability modes (`STRICT` / `TURBO` / `CACHE`) and WAL group commit | Accepted | `docs/adr/ADR-002-durability-modes.md` |
| ADR-003 | SQL subset v1.0 and 6-driver compatibility contract (`0A000` outside subset) | Accepted | `docs/adr/ADR-003-sql-subset-v1.md` |
| ADR-004 | Stage 1 portable primitives vs Stage 2 YamOS PAL gaps; `src/platform/` sole OS boundary | Accepted | `docs/adr/ADR-004-stage2-yamos-pal-gaps.md` |
| ADR-005 | Quality gates, claim labels and benchmark methodology (M0–M1) | Accepted | `docs/adr/ADR-005-quality-gates-and-benchmark-methodology.md` |

### ADR policy

1. **Every cross-module decision requires an ADR** before or with the change: storage format, transaction semantics, protocol framing, security/key handling, platform interface, benchmark/gate criteria, release process.
2. ADRs are immutable records: a changed decision is a new ADR that supersedes the old one (status updated to `Superseded by ADR-xxx`).
3. ADR template fields: ID, status, date, context, decision, evidence, consequences, alternatives considered.
4. Gate-affecting ADRs (e.g., M0-G1 amendment) must also be recorded in the `masterplan.html` phase record with owner approval.
5. The register above is the single index; `tools/quality_report.py` counts ADRs as a maintainability measure.

## 4. Module structure view (dependency rules)

```text
src/main.matrix (CLI)
  ├─ platform/        SOLE OS/hardware boundary (host, yamos_adapter, shm_ring, memctrl, sec_anchors)
  ├─ wire/            pgwire v3 framing + TCP server (depends on sql, exec, catalog, auth, ops, storage)
  ├─ sql/ lexer → parser → plan/ → exec/ (budgets, batch executor) → catalog/
  ├─ fastpath/        0-planner prepared PK micro-ops (uses index/, txn/, memtier/)
  ├─ txn/             shard-per-core MVCC, 2PC coordinator (uses memtier/, index/, storage/)
  ├─ storage/         WAL, segments/pages, Bloom, PageCache, MANIFEST, sql_wal, verify
  ├─ auth/ crypto/ audit/   TLS policy, SCRAM, RBAC, KeyRing, page/WAL encryption, audit chain
  ├─ repl/ backup/    WAL streaming, fencing, failover, backup, PITR, receiver
  ├─ ops/             admission control, Prometheus metrics, slow-query fingerprints, watermarks
  ├─ console/         Studio Console (web + desktop IPC) — strictly over pgwire v3 / IPC
  └─ memtier/ index/  flat columns, slabs, TTL/LRU, atomics, Robin-Hood hash, B+Tree
```

**Dependency rules (enforced by review + `tools/check_platform_boundary.py`):**
- Only `src/platform/` may call OS, file, socket, TLS, poller, clock, CSPRNG, ACL APIs.
- `src/` contains 100% of YSBASE; no YSBASE internals in Spid3r or YamOS; no third-party packages (`spid3r list` is empty).
- `wire/` and `console/` sit above the engine; storage/txn never import wire or console.
- YamOS-specific bindings live in `src/platform/yamos_adapter.matrix` (imports YamOS `yamos` module on that target only).

## 5. Architecture constraints and principles

- **Three-repository boundary:** YSBASE / Spid3r / YamOS stay independent (permanent owner rule).
- **Portability:** Spid3r portable stdlib only; OS-specific code behind `src/platform/`; Stage 1 Windows/Linux/macOS, Stage 2 YamOS.
- **Zero-GC hot path:** flat typed columns + off-heap `IoBuf`/`ArenaSlice`; no GC pauses in hot operations.
- **Fail-closed security:** non-loopback plaintext rejected (`28000`); RBAC default-deny; RLS forced; tamper-evident audit.
- **Per-table durability contract:** `STRICT` (RPO 0), `TURBO` (bounded window), `CACHE` (volatile).
- **Measurement honesty:** every claim labelled `[VERIFIED]` / `[MEASURED]` / `[TARGET]` / `[NON-CLAIM]`; benchmarks follow `masterplan.html` §6.
- **Deterministic failure for unsupported features:** `SQLSTATE 0A000`; no silent partial emulation.

## 6. Correspondence and traceability

| Concern | Requirement / gate | Architectural element | Verification |
| :--- | :--- | :--- | :--- |
| Durability | RPO 0 for `STRICT`; kill -9 loses 0 committed txns | `storage/wal`, `storage/engine`, `txn/shard` | `test_storage_durability`, `crash_recovery_e2e.py`, M5 chaos |
| SQL compatibility | declared SQL v1.0 + `pgwire v3`; `0A000` outside | `sql/`, `wire/`, `exec/`, `fastpath/` | `test_sql_engine`, driver matrix, M4 conformance corpus |
| Tenant isolation | zero cross-tenant leaks | `auth/rbac`, RLS in `plan/exec/fastpath` | `test_phase5_security_rls` |
| HA / DR | RPO 0 sync standby; fencing; PITR | `repl/`, `backup/` | `test_phase6_ha_failover`, `test_phase6_backup_pitr` |
| Platform independence | 0 engine changes outside `src/platform/` | `src/platform/` | boundary lint + PHASE8 YamOS suites |
| Quality evidence | 9-characteristic register + gates | `tools/ci_gate.py`, `static_gate.py`, `coverage_report.py`, harness v2 | `docs/quality/QUALITY_REPORT.md` |
