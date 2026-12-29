# YSBASE Quality Report — M1 (ISO/IEC 25010:2023 snapshot)

- **Generated (UTC):** `2026-12-29T03:16:55Z`
- **Evidence inputs:** CI run `latest` · static gate · coverage · harness v2 · release supply chain
- **M1-G1 verdict:** **FAIL** · **Open P0/P1 defects:** 0

## 1. ISO/IEC 25010:2023 characteristics (measured)

| # | Characteristic | Measure | Measured value (26 Dec 2026) | Threshold | Status | Evidence |
| :-: | :--- | :--- | :--- | :--- | :---: | :--- |
| 1 | **Functional suitability** | AOT suite pass rate; driver matrix; boundary violations; open P0/P1 | 40/40 AOT suites; 7 driver checks; 0 boundary violations; 0 open P0/P1 | 15/15 AOT; 6/6 drivers (7 checks); 0 violations; 0 open P0/P1 | PASS | docs/benchmarks/ci/latest/ci_gate_report.md · docs/SQL_COMPATIBILITY_MATRIX.md |
| 2 | **Performance efficiency** | Harness v2 gate (5 runs, pinned CPU 0); CO-corrected tail latency; binary size | M0-G1 7/7 PASS; pk_get 1,204,335 (+0.4%), incr 1,614,090 (-0.9%), TURBO 149,327 (+13.0%), pk_get_cold 26,924 (+7.9%), partition 1,961 (+2.2%); fsync model B64 1.8% vs predicted | M0-G1 PASS 7/7; 0 errors/timeouts | PASS | docs/benchmarks/harness_report.md |
| 3 | **Compatibility** | pgwire v3 driver/client matrix; protocol surface | 7 driver checks PASS (Spid3r db, psycopg, node-postgres, psql, pgx v5, JDBC); RESP3 not implemented (M3) | 6/6 drivers; RESP3 pending M3 | PARTIAL (M3 target) | docs/benchmarks/ci/latest/logs/driver_matrix.log · docs/SQL_COMPATIBILITY_MATRIX.md |
| 4 | **Interaction capability** | Console E2E; deterministic SQLSTATE; docs | 4/4 E2E PASS (documented); unsupported SQL -> deterministic 0A000; Studio Console web + desktop; docs/dev.html portal | 4/4 E2E (documented); every unsupported SQL -> 0A000 | PASS (baseline; formal UX study not run) | docs/dev.html#testing · docs/SQL_COMPATIBILITY_MATRIX.md · tools/e2e/console_e2e.py |
| 5 | **Reliability** | Suite pass rate; failover RTO; lost committed txns; soak drift | 15/15 AOT suites; local failover rto_ms=n/a; 0 lost STRICT txns in crash storms (documented); 50M-op soak -0.05 MiB drift; 30-day soak/Jepsen pending M5 | 0 lost STRICT txns; RTO <=30 s target; 30-day soak (M5) | PARTIAL (M5 target) | docs/benchmarks/ci/latest/logs/run_test_ha_failover.log · README measured table |
| 6 | **Security** | Secret-scan findings; third-party packages; audit; security suites; tamper detection | secret findings 0 (allowlisted test canaries 3); third-party packages []; audit ok=True; TLS 1.3/SCRAM/RBAC/FORCE RLS/AES-256-GCM/Ed25519 suites PASS; external pen-test pending M6 | 0 secret findings; 0 third-party packages; security suites PASS; pen-test (M6) | PASS | docs/quality/static_report.json · Phase 5 suites |
| 7 | **Maintainability** | Regular static diagnostics; boundary violations; complexity; core-module line coverage; ADRs | static gate PASS (regular diagnostics 0, strict-types advisory 604, max complexity 199, hotspots >60: 39); boundary 0 violations; core coverage 81.04% (6/6 gated modules); src coverage 67.86%; 7 ADRs; formatting 15/161 canonical (advisory) | 0 regular diagnostics; 0 boundary violations; max complexity <=200; core-module thresholds met; >=5 ADRs | FAIL | docs/quality/STATIC_ANALYSIS.md · docs/quality/COVERAGE.md |
| 8 | **Flexibility** | Platforms passing identical suite; engine changes outside src/platform/ | Stage 1 Windows PASS (local clean-runner 8/8 gates); Stage 2 YamOS QEMU 15/15 suites with 0 engine changes outside src/platform/ (documented); Linux CI job authored (remote run awaits push); ARM64 pending M8 | Windows + Linux + YamOS parity; 0 engine changes outside platform layer | PARTIAL (Linux CI run + ARM64 are M8) | docs/benchmarks/yamos_qemu.md · .github/workflows/ci.yml |
| 9 | **Safety** | Overload shed correctness; corruption detection; budgets | 5x burst ok=16, shed_53300=64, other=0 (documented); verify catches bit flips; statement_timeout/lock_timeout/work_mem budgets enforced; full chaos/corruption matrix in M5 | 5x burst sheds only with 53300; 100% injected corruption caught (M5) | PASS (full chaos/corruption matrix in M5) | docs/dev.html#testing · Phase 7 suites |

## 2. Masterplan §4.2 gate matrix (M1-applicable items)

Items 4 (24 h fuzz) and 5 (30-day soak) are annotated `(after M5)` in §4.2 and are tracked by M5-G1/M5-G2; item 9 uses the live restart/persistence check for this first release (upgrade-from-previous becomes mandatory from v0.2.0).

| # | Gate item | Status | Detail |
| :-: | :--- | :---: | :--- |
| 1 | Platform boundary | **PASS** | Platform boundary check PASSED (169 files scanned outside src/platform/, 0 violations) |
| 2 | Test suites (AOT) | **PASS** | 40/40 AOT suites passed |
| 3 | Driver matrix | **PASS** | 7 driver checks PASS |
| 4 | Fuzzing 24 h continuous | **PENDING-M5** | §4.2 annotates this '(after M5)'; smoke: iterations=300 duration_s=2 -> PHASE7_FUZZ_OK pgwire=14700 sql=14700 plan=158 wal=14700 page=14700 bloom=14700 errors_handled=14474 seeds=12 |
| 5 | Soak 30 days | **PENDING-M5** | §4.2 annotates this '(after M5)'; short soak + 50M-op soak exist (README) |
| 6 | Benchmark evidence (harness v2) | **PASS** | M0-G1 7/7 rows |
| 7 | Security & supply chain | **PASS** | static gate PASS; SBOM=yes; provenance=yes; checksums=yes; signature=yes |
| 8 | Documentation | **PASS** | 7 ADRs; quality docs 9/9 |
| 9 | Upgrade / restart path | **FAIL** | first release: live restart/kill persistence check — not run; upgrade-from-previous mandatory from v0.2.0 |

## 3. Defects

- **Open P0/P1 defects:** **0** (YSBASE incident log: none; Spid3r bug log P0/P1 open: 0)
- **Spid3r bug log:** `C:\Users\needyamin\OneDrive\Desktop\spid3r\bugs.html`

| ID | Severity | Status | Summary |
| :--- | :---: | :--- | :--- |
| `BUG-005` | P2 | FIXED | BUG-005 — stdlib db.db_connect() wraps inner pg_connect error inside ok(DbConn { _handle: err(...) }) instead of returning err(...) |
| `BUG-004` | P1 | FIXED | BUG-004 — json_parse() aborts the process with an uncatchable UTF-8 char-boundary panic on malformed JSON containing multi-byte UTF-8 |
| `OBS-004` | P1 | FIXED | OBS-004 — table-reading SELECT retains ~2 YamGC cells (~0.25–1.3 KiB) per execution under AOT; gc_collect() does not reclaim them |
| `BUG-003` | P1 | FIXED | BUG-003 — AOT: a fresh class instance holding an arena_slice passed into executor.execute_stmt (SELECT path) is never released; VM is flat |
| `OBS-003` | P1 | FIXED | OBS-003 — mutex.lock() acquired inside a helper function (or loop body) is released when that call/block returns: cross-function lock()/unlo |
| `BUG-002` | P1 | FIXED | BUG-002 — AOT builds resolve a module alias globally: two different modules imported under the same alias name in different files mis-bind a |
| `BUG-001` | P2 | FIXED | BUG-001 — run --engine vm --coverage does not record lines executed inside spawned tasks |
| `OBS-002` | P2 | OPEN | OBS-002 — native-tls server acceptor lacks mTLS client-cert verification and exposes no TLS session-resumption control |
| `OBS-001` | P2 | FIXED | OBS-001 — AOT release builds of the same source are not bit-reproducible |

## 4. Quality document index

| Document | Purpose |
| :--- | :--- |
| `docs/quality/QUALITY_REGISTER.md` | ISO/IEC 25010:2023 characteristics, measures, owners, thresholds |
| `docs/quality/TEST_PLAN.md` | ISO/IEC/IEEE 29119-aligned test plan |
| `docs/quality/ARCHITECTURE.md` | ISO/IEC/IEEE 42010:2022-aligned architecture description + ADR register |
| `docs/quality/DEFECT_PROCESS.md` | P0–P3 taxonomy, SLAs, regression-test rule, escape metric |
| `docs/quality/STATIC_ANALYSIS.md` | Spid3r check/lints, complexity, secrets, deps, ISO/IEC 5055 mapping |
| `docs/quality/COVERAGE.md` | Core-module line coverage + trend history |
| `docs/quality/QUALITY_REPORT.md` | this generated snapshot |
| `docs/release/` | SPDX 2.3 SBOM, checksums, provenance, build/signing instructions |
| `docs/adr/ADR-005-quality-gates-and-benchmark-methodology.md` | M0–M1 quality/benchmark decisions |

## 5. M1-G1 gate check

| Criterion | Result |
| :--- | :---: |
| `ci_gate_overall` | PASS |
| `static_gate` | PASS |
| `coverage_gate` | FAIL |
| `harness_gate` | PASS |
| `release_supply_chain` | PASS |
| `quality_docs_complete` | PASS |
| `persistence_check` | FAIL |
| `open_p0_p1_zero` | PASS |
| `no_failed_matrix_items` | FAIL |

## 6. Reproduce

```bash
python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/local
python tools/static_gate.py
python tools/coverage_report.py
python benchmarks/harness.py --suite all --runs 5
python tools/release_supply_chain.py
python tools/quality_report.py
```

> Engineering measurement model only. No ISO/FIPS/CC certification or official TPC result is claimed. Statuses `PARTIAL` name the later-phase deliverable that remains open.
