# YSBASE Quality Measurement Register (ISO/IEC 25010:2023 · ISO/IEC 25023-style measures)

- **Version:** 1.0 (M1 baseline) · **Date:** 2026-12-26 · **Owner:** YSBASE maintainers (project owner: Md. Yamin Hossain)
- **Model:** ISO/IEC 25010:2023 product quality model (9 characteristics) with measures defined in the style of ISO/IEC 25023:2016.
- **Honesty rule:** this register is an engineering measurement model. It is **not** a certification; ISO/IEC 25010 is not a certifiable management-system standard. No ISO, FIPS 140-3, Common Criteria or official TPC result is claimed.
- **Machine-generated snapshot:** `docs/quality/QUALITY_REPORT.md` (produced by `tools/quality_report.py`) carries the latest measured values; this register defines the measures, formulas, owners and thresholds.

## 1. Characteristic → measure register

| # | ISO/IEC 25010:2023 characteristic | Key sub-characteristics | YSBASE measure (ISO/IEC 25023-style) | Formula / unit | Owner | Threshold (M1) | Current (26 Dec 2026) | Status | Evidence |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| 1 | **Functional suitability** | completeness, correctness, appropriateness | Test-suite pass rate; driver-matrix pass rate; platform-boundary violations; wrong-result defects | `passed / total × 100` (%); count | QA / engine lead | 15/15 AOT suites; 6/6 drivers (7 checks); 0 boundary violations; 0 open P0/P1 | 15/15 AOT; 7/7 driver checks; 0 violations (92 files); 0 open P0/P1 | **PASS** (declared SQL v1.0 subset; conformance corpus is an M4 target ≥98%) | `docs/benchmarks/ci/20261226-local/ci_gate_report.md`, `docs/SQL_COMPATIBILITY_MATRIX.md` |
| 2 | **Performance efficiency** | time behaviour, resource utilisation, capacity | Harness v2 reproduction gate; tail latency (p50/p99 raw + CO-corrected); memory drift; binary size; cold start | ops/s; µs; MiB; ms | Performance lead | M0-G1 PASS 7/7; 0 errors/timeouts; soak drift ≤1% | M0-G1 PASS 7/7; `pk_get` 1.204M (+0.4%), `incr` 1.614M (−0.9%), `TURBO` +13.0%, `pk_get_cold` +7.9%, `partition` +2.2%; fsync model B64 +1.8%; binary 9.19 MiB; cold start 0.087 ms | **PASS** (in-process baseline; networked parity is M2/M3) | `docs/benchmarks/harness_report.md`, `docs/benchmarks/results/embedded/` |
| 3 | **Compatibility** | interoperability, coexistence | Driver/client matrix pass rate; declared protocol surface | `passed / total × 100` (%) | Wire lead | 6/6 pgwire drivers; RESP3 pending M3 | pgwire v3: 6/6 drivers (7 checks PASS); RESP3: not implemented | **PARTIAL** (M3 target) | `docs/benchmarks/ci/20261226-local/logs/driver_matrix.log`, `docs/SQL_COMPATIBILITY_MATRIX.md` |
| 4 | **Interaction capability** | operability, learnability, user error protection, user assistance | Console E2E pass; deterministic SQLSTATE coverage; docs completeness | pass count; % unsupported SQL returning deterministic `SQLSTATE` | Console lead | 4/4 E2E (documented); every unsupported SQL → `0A000` | 4/4 E2E PASS (documented); unsupported SQL → `0A000`; SQLSTATE + hints; Studio Console (web + desktop) | **PASS** (baseline; formal UX study not run) | `docs/dev.html#testing`, `docs/SQL_COMPATIBILITY_MATRIX.md`, `tools/e2e/console_e2e.py` |
| 5 | **Reliability** | faultlessness, availability, fault tolerance, recoverability | Lost committed txns (must be 0); crash-recovery replay time; failover RTO; soak drift; suite pass rate | count; ms; s; % | Reliability lead | 0 lost `STRICT` txns; RTO ≤30 s automated (target); 30-day soak (M5) | 0 lost `STRICT` txns (crash storms); local promote `rto_ms=3–7`; 50M-op soak −0.05 MiB drift; 15/15 suites | **PARTIAL** (30-day soak, Jepsen/Elle, automated failover are M5) | `docs/benchmarks/ci/20261226-local/ci_gate_report.md`, README measured table |
| 6 | **Security** | confidentiality, integrity, accountability, authenticity, non-repudiation | Security-suite pass; secret-scan findings; third-party packages; tamper detection; RLS leaks | count; count; count | Security lead | 0 security-suite failures; 0 secret findings; 0 third-party packages; 0 RLS leaks; external pen-test (M6) | TLS 1.3, SCRAM-SHA-256, RBAC, `FORCE RLS` 0 leaks, AES-256-GCM rotation, Ed25519 audit catches 1-byte tamper; secret scan 0 findings (1 allowlisted test canary); 0 third-party packages; audit ok | **PASS** (pen-test + ISO/IEC 27001 control matrix are M6) | `docs/quality/static_report.json`, Phase 5 suites, `docs/adr/ADR-004-stage2-yamos-pal-gaps.md` |
| 7 | **Maintainability** | modularity, analysability, modifiability, testability | Boundary violations; regular static diagnostics; strict-types advisory; max function complexity; core-module line coverage; canonical formatting | count; count; %; % | Maintainability lead | 0 boundary violations; 0 regular diagnostics; max complexity ≤200; core-module thresholds (storage ≥62, txn ≥62, sql ≥50, crypto ≥78, repl ≥50, backup ≥85) | 0 boundary violations (92 files); static gate PASS (97 checked, 1 platform-excluded); 227 strict-types advisory; max complexity 167, 11 functions >60; core coverage 62.31% (6/6 gated modules PASS; `wire` excluded — Spid3r BUG-001); formatting 15/73 advisory | **PASS** (thresholds are M1 floors; strict-types, hotspots, formatting are advisory backlog) | `docs/quality/STATIC_ANALYSIS.md`, `docs/quality/COVERAGE.md` |
| 8 | **Flexibility** | adaptability, scalability, installability, replaceability | Platforms passing identical suite; engine changes outside `src/platform/` | count; count | Platform lead | Windows + Linux + YamOS parity; 0 engine changes outside platform layer | Stage 1 desktop PASS (Windows); Stage 2 YamOS 15/15 suites in QEMU with 0 engine changes outside `src/platform/`; Linux job authored in CI (awaiting push); ARM64 pending M8 | **PARTIAL** (Linux CI run + ARM64 are M8) | `docs/benchmarks/yamos_qemu.md`, `.github/workflows/ci.yml` |
| 9 | **Safety** | fail-safe, operational constraint, risk identification | Overload shed correctness; budget enforcement; injected-corruption catch rate | counts; % | Reliability lead | 5× burst sheds only with `53300`, zero other errors; 100% injected corruption caught (M5) | 5× burst `ok=16, shed=64, other=0`; `verify` catches bit flips; `statement_timeout` / `lock_timeout` / `work_mem` budgets enforced | **PASS** (full corruption matrix + chaos in M5) | Phase 7 overload suite, `docs/benchmarks/ci/20261226-local/logs/` |

## 2. Measurement collection

| Tool | Produces | Command |
| :--- | :--- | :--- |
| `tools/ci_gate.py` | Boundary, from-source AOT build, 15 suites, fuzz smoke, harness smoke, static gate, coverage, driver matrix | `python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/<id>` |
| `tools/static_gate.py` | `docs/quality/static_report.json`, `docs/quality/STATIC_ANALYSIS.md` | `python tools/static_gate.py` |
| `tools/coverage_report.py` | `docs/quality/coverage_latest.json`, `docs/quality/coverage_history.jsonl`, `docs/quality/COVERAGE.md` | `python tools/coverage_report.py` |
| `benchmarks/harness.py` | `docs/benchmarks/harness_report.md`, `docs/benchmarks/results/embedded/*.json` | `python benchmarks/harness.py --suite all --runs 5` |
| `tools/quality_report.py` | `docs/quality/QUALITY_REPORT.md` (this register's measured snapshot + §4.2 gate matrix) | `python tools/quality_report.py` |
| `tools/release_supply_chain.py` | `docs/release/*` (SPDX SBOM, checksums, provenance, build instructions) | `python tools/release_supply_chain.py` |

## 3. Status legend

- **PASS** — every M1 threshold for the characteristic is met with evidence in the repository.
- **PARTIAL** — measured baseline exists, but a named later-phase deliverable (M2–M8) is still open; no claim beyond the measured baseline is made.
- **FAIL** — a threshold is missed; the gap is published and the corresponding masterplan task/gate stays unchecked.

## 4. Re-baselining rule

Thresholds may be changed only with a written rationale in the `masterplan.html` phase record. M1 thresholds are regression floors set just below the measured baseline; they are ratcheted upward as coverage and static-analysis cleanliness improve (strict-types, complexity hotspots, formatting). Targets never appear without a `[TARGET]` label.
