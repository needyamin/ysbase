# YSBASE CI Gate Report

- **Run ID:** `ci-gate-20261228T170140Z`
- **Commit:** `2b4303f97605e966d697a57a036272b302d6539d`
- **Host:** Windows-11-10.0.26300-SP0 · 20 logical CPUs · Python 3.15.0
- **Build from source:** true
- **Overall:** **PASS** (10 PASS / 0 FAIL / 0 SKIPPED)

| Gate | Status | Detail | Duration (s) | Log |
| :--- | :---: | :--- | ---: | :--- |
| `platform_boundary` | **PASS** | Platform boundary check PASSED (169 files scanned outside src/platform/, 0 violations) | 0.38 | `logs/boundary.log` |
| `engine_build` | **PASS** | built C:\Users\needyamin\OneDrive\Desktop\YSBASE\build\ysbased.exe (x86_64-pc-windows-msvc 64 bit, release) | 8.54 | `logs/engine_build.log` |
| `aot_tests` | **PASS** | 40/40 AOT suites passed | 444.66 | `` |
| `fuzz_smoke` | **PASS** | iterations=300 duration_s=2 -> PHASE7_FUZZ_OK pgwire=14700 sql=14700 plan=158 wal=14700 page=14700 bloom=14700 errors_handled=14474 seeds=12 | 2.04 | `logs/fuzz_smoke.log` |
| `fuzz_m5` | **PASS** | M5_T5_SMOKE_PASS | 4.28 | `logs/fuzz_m5.log` |
| `harness_smoke` | **PASS** | phase7 rows=7, co rows=2, artifacts validated | 1.91 | `logs/harness_smoke.log` |
| `static_gate` | **PASS** | [static] gate=PASS blocking=0 | 11.48 | `logs/static_gate.log` |
| `coverage` | **PASS** | [coverage] suites 40/40 passed \| src 65.94% \| core 81.60% | 184.08 | `logs/coverage_report.log` |
| `sql_corpus` | **PASS** | cases=459 pass=457 known_diff=2 fail=0 strict=99.56% declared=100.00% stale_kd=0 orphan_kd=0 | 4.63 | `logs/sql_corpus.log` |
| `driver_matrix` | **PASS** | 7 driver checks PASS | 12.06 | `logs/driver_matrix.log` |

> Gates are mandatory: any FAIL makes the overall result FAIL. SKIPPED gates are reported explicitly and are never counted as PASS.
