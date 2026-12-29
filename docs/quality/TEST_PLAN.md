# YSBASE Test Plan (ISO/IEC/IEEE 29119-2 / -3 aligned)

- **Document ID:** YS-QA-TP-001 · **Version:** 1.0 (M1) · **Date:** 2026-12-26 · **Owner:** QA / engine lead
- **Standard alignment:** ISO/IEC/IEEE 29119-1:2022 (concepts), 29119-2:2021 (test processes), 29119-3:2021 (test documentation), 29119-4:2021 (test techniques).
- **Scope:** every test activity used to accept a YSBASE release candidate: 15 AOT suites, 6-driver matrix, fuzz, soak, benchmark harness, static analysis, coverage, and platform (YamOS) suites.
- **Non-claim:** alignment is an engineering mapping; no external 29119 certification is claimed.

## 1. Test policy and objectives

1. Never fake a pass or hide a failure (`|| true` is forbidden in gates).
2. Every release candidate passes the §4.2 gate matrix in `masterplan.html` for the phase being closed.
3. Every performance claim has a harness-v2 artifact and manifest (`masterplan.html` §6); every quality claim links to evidence.
4. Unsupported SQL and protocol features fail deterministically (`SQLSTATE 0A000`), never silently.
5. Defects are recorded with severity P0–P3 (see `DEFECT_PROCESS.md`); regression tests are required for every fix.

## 2. Test levels and types

| Level / type | Purpose | Assets | Engine / environment | Entry criterion |
| :--- | :--- | :--- | :--- | :--- |
| Unit / component | Verify MemTable, indexes, MVCC, WAL, page format, SQL lexer/parser/executor, crypto, audit | `tests/test_robin_hood.matrix`, `test_memtier_and_indexes`, `test_mvcc_and_shards`, `test_storage_durability`, `test_storage_verify`, `test_sql_engine`, `test_phase5_crypto_audit` | AOT (release) primary; tree + VM differential | Build passes; boundary lint clean |
| Integration / system | Verify security/RLS, HA failover, backup/PITR, partitioning, overload admission, pgwire driver | `test_phase5_security_rls`, `test_phase6_ha_failover`, `test_phase6_backup_pitr`, `test_phase7_partition_ops`, `test_pgwire_db_driver`, `test_phase8_yamos_contracts` | AOT on Windows host; YamOS QEMU for Stage 2 | Core engine tests pass |
| Differential | Detect divergence between tree, VM and AOT engines | every `tests/test_*.matrix` run via `spid3r run --engine tree`, `--engine vm`, and AOT binary | three engines | Suite compiles on all engines |
| Protocol / driver acceptance | Prove external clients work over `pgwire v3` + TLS 1.3 | `tools/run_driver_matrix.py` (Spid3r `db.matrix`, `psycopg`, `node-postgres`, `psql`, `pgx v5`, JDBC 42.7.5) | live `ysbased serve` + Docker peers | Engine built; driver caches present |
| Fuzz | Find crashes / unhandled errors in pgwire, SQL, planner, WAL, page, Bloom (and RESP3 after M3) | `tests/test_protocol_fuzz.matrix`, `tools/reliability/protocol_fuzz_runner.py`, `tests/fuzz_corpus/` | AOT binary; 6 targets | Suite built |
| Chaos / crash | Prove durability under kill -9, ENOSPC, EIO, torn pages, partitions, clock skew | `tests/crash_worker.matrix`, `tools/e2e/crash_recovery_e2e.py`; full matrix lands in M5 | AOT + real filesystem | Storage tests pass |
| Soak | Detect leaks, drift and tail-latency regressions | `tools/reliability/soak_oltp_runner.py`, `benchmarks/soak_50m_ops.matrix`; 30-day gate is M5 | AOT, external RSS monitor | Short soak passes |
| Performance | Reproduce and compare throughput / latency under §6 fairness rules | `benchmarks/harness.py`, `compare_engines.py`, `co_latency.matrix` | pinned logical CPU 0; same host / transport / durability | Harness v2 gate passes |
| Static analysis | Catch semantic/lint issues, secrets, dependency drift, complexity hotspots | `tools/static_gate.py` | Spid3r check/lints, repo scan | — |
| Coverage | Measure line coverage of core modules | `tools/coverage_report.py` (VM `--coverage`) | Spid3r VM engine | Suites pass |
| Migration | Prove SQLite→YSBASE cutover | `tools/migrate_pg16d_to_ysbase.py --self-test` | AOT | — |
| Supply chain | SBOM, checksums, provenance, signature verification | `tools/release_supply_chain.py` | host tools | Release binaries built |

## 3. Environments

| Environment | Details | Used for |
| :--- | :--- | :--- |
| Windows 11 host (Stage 1) | Intel Core Ultra 7 265K, 20 logical CPUs, 31.5 GB RAM, Windows 11 build 26300, Spid3r 1.7.5 (YamLLVM 23.1.1), rustc 1.99.1 | AOT suites, driver matrix, harness v2, static gate, coverage |
| Linux CI runner | `ubuntu-latest`, Python 3.13, Rust 1.99.1, Docker | CI workflow job (authored; first remote run awaits push) |
| Windows CI runner | `windows-latest`, Python 3.13, Rust 1.99.1, Docker | CI workflow job (local clean-runner equivalent PASS) |
| YamOS Stage 2 (QEMU) | `x86_64-unknown-yamos`, `q35`, Haswell, `-smp 4 -m 1024M` | 15/15 suites + FastPath bench (`docs/benchmarks/yamos_qemu.md`) |
| Benchmark peers | Docker `postgres:16-alpine`, `redis:7-alpine` (digests in `docs/baseline/v0.1.0-baseline.json`) | PHASE7 comparison only; same-transport parity gates are M2/M3 |

## 4. Entry, suspension and exit criteria

**Entry criteria (any gate run):**
- Working tree builds with the pinned Spid3r version (`1.7.5`).
- Platform-boundary lint passes (0 violations).
- Test data directories are clean (`bench_tmp/p7_*` removed before benchmark runs).

**Suspension criteria:**
- Build failure, missing toolchain/driver cache, or an environment fault that makes results incomparable (recorded as `SKIPPED`/`FAIL` in the gate report, never as `PASS`).
- Any P0 defect (data loss, corruption, security breach) suspends the release train until fixed and regression-tested.

**Exit criteria for a release candidate (M1-applicable subset of masterplan §4.2):**
1. `python tools/check_platform_boundary.py` → 0 violations.
2. From-source AOT build of engine + all `tests/test_*.matrix` passes (15/15 at baseline).
3. Driver matrix: 6/6 drivers (7 checks) PASS over TLS 1.3 / loopback.
4. Fuzzing: 24 h continuous with 0 unhandled panics — **M5 gate** (smoke only at M1).
5. Soak: 30 days with drift gates — **M5 gate** (short soak only at M1).
6. Benchmark evidence: harness-v2 gate PASS (7/7 rows) + raw JSON for every changed performance claim.
7. Security & supply chain: static gate PASS (0 regular diagnostics, 0 secret findings, 0 third-party packages); SPDX SBOM + checksums + provenance generated.
8. Documentation: ADRs, README, `docs/dev.html`, `masterplan.html` checkboxes and phase record updated honestly.
9. Upgrade path: restart/persistence verification on the release candidate; upgrade-from-previous-release test becomes mandatory from v0.2.0.

## 5. Test techniques (ISO/IEC/IEEE 29119-4)

| Technique | Where applied |
| :--- | :--- |
| Equivalence partitioning / boundary value | SQL types, numeric limits, TTL boundaries, 1 MiB pgwire frame cap, segment/page boundaries, partition ranges |
| Differential testing | tree vs VM vs AOT engines; YSBASE SQL results vs PostgreSQL 16 on the differential corpus (M4) |
| Fault injection | kill -9 at commit/WAL/checkpoint, bit-flip via `verify`, corrupted backup/PITR, tampered audit chain |
| Property-based / metamorphic | SQL expression identities, RLS tenant isolation invariants, WAL replay determinism (extended in M5) |
| Seeded random fuzzing | 6-target fuzzer with saved corpus (`tests/fuzz_corpus/`), regression seeds |
| Model-based / state enumeration | MVCC snapshot visibility matrix, 2PC lock-order deadlock freedom |
| Static analysis | `spid3r check --strict-types`, lints, complexity heuristic, secret/dependency scans |
| Measurement / statistics | harness v2: 5 runs, median/min/max, pinned CPU, HdrHistogram + coordinated-omission correction, fsync-calibrated model |

## 6. Test documentation set (ISO/IEC/IEEE 29119-3)

| Document | Template / location | Produced when |
| :--- | :--- | :--- |
| Test plan | this file (`docs/quality/TEST_PLAN.md`) | M1, revised per phase |
| Test design / case / procedure specification | `docs/quality/templates/TEST_REPORT_TEMPLATE.md` (embedded case table) | per release |
| Test report | `docs/quality/templates/TEST_REPORT_TEMPLATE.md` → `docs/quality/QUALITY_REPORT.md` + `docs/benchmarks/ci/<id>/ci_gate_report.md` | every gate run / release |
| Incident report | `docs/quality/templates/INCIDENT_REPORT_TEMPLATE.md` | every P0/P1 defect; P2/P3 at triage |
| Postmortem | `docs/quality/templates/POSTMORTEM_TEMPLATE.md` | after every P0/P1 incident |
| Coverage report | `docs/quality/COVERAGE.md` (generated) | every gate run |
| Static analysis report | `docs/quality/STATIC_ANALYSIS.md` (generated) | every gate run |
| Benchmark report | `docs/benchmarks/harness_report.md` (generated) | every harness run |

## 7. Roles, independence and traceability

- **Author / executor:** engine lead and contributors; CI runs the same commands on clean runners from a fresh clone.
- **Independence:** release-candidate verification must run from a fresh clone (CI or clean-runner script), not from a warm developer tree; external penetration test (M6) and third-party benchmark replication (scripts published) provide independent evidence.
- **Traceability:** every masterplan phase task maps to a gate; every gate maps to a report artifact in `docs/benchmarks/` or `docs/quality/`.
- **Defect handling:** see `docs/quality/DEFECT_PROCESS.md`; Spid3r language/tooling issues are logged in `C:\Users\needyamin\OneDrive\Desktop\spid3r\bugs.html` per the standing owner rule.

## 8. Risks to the test programme

| Risk | Mitigation |
| :--- | :--- |
| Host bimodality (P/E cores, fsync 1.16↔2.9 ms) skews benchmarks | CPU pinning (`--cpu 0`), 5 runs, fsync-calibrated model, raw artifacts preserved |
| VM coverage misses spawned-task code (Spid3r BUG-001) | **Resolved (Spid3r v1.7.5, 29 Dec 2026):** `wire` is now gated in `tools/coverage_report.py` (`≥38%`, measured `42.96%` with spawned tasks recorded) |
| Long-duration fuzz/soak never scheduled | Explicit M5 gates; artifacts required before checking boxes |
| Docker-dependent driver matrix skipped in some environments | Gate reports `SKIPPED` explicitly; CI installs Docker caches; `--require-drivers` fails instead of skipping |
| Coverage thresholds too low at baseline | Treated as regression floors; ratcheted each phase with rationale in the phase record |
