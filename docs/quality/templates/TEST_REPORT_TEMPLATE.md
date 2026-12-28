# Test Report — `<release / gate id>`

> ISO/IEC/IEEE 29119-3 aligned test report template. Copy for each release candidate or phase gate.

- **Report ID:** YS-QA-TR-`<nnn>` · **Date (UTC):** `<YYYY-MM-DD>` · **Prepared by:** `<name>`
- **Release / commit:** `<version>` @ `<git sha>` · **Spid3r:** `<version>` · **Host:** `<CPU, logical CPUs, RAM, OS build>`
- **Masterplan phase / gate:** `<M0..M8>` · **Overall result:** `PASS | FAIL | PARTIAL`

## 1. Scope and summary

- Features / changes under test:
- Out of scope:
- Summary verdict (2–4 sentences, including any failed criterion and the linked gap):

## 2. Environment and configuration

| Item | Value |
| :--- | :--- |
| OS / kernel | |
| CPU / affinity | |
| RAM | |
| Spid3r binary / version | |
| Docker images (if any) | |
| Data directories / cleanup | |

## 3. Test results by level

| Level / suite | Command | Result | Duration | Evidence |
| :--- | :--- | :---: | ---: | :--- |
| Platform boundary | `python tools/check_platform_boundary.py` | | | |
| AOT suites | `python tools/ci_gate.py --build ...` | | | |
| Driver matrix | `python tools/run_driver_matrix.py` | | | |
| Fuzz smoke / gate | | | | |
| Soak / chaos | | | | |
| Benchmark harness v2 | `python benchmarks/harness.py --suite all --runs 5` | | | |
| Static analysis | `python tools/static_gate.py` | | | |
| Coverage | `python tools/coverage_report.py` | | | |
| Supply chain | `python tools/release_supply_chain.py` | | | |

## 4. Test cases (summary)

| Case ID | Requirement / risk | Technique | Expected | Actual | Result |
| :--- | :--- | :--- | :--- | :--- | :---: |
| TC-001 | | | | | |

## 5. Deviations, incidents and waivers

| Incident ID | Severity | Summary | Status | Link |
| :--- | :---: | :--- | :--- | :--- |
| | | | | |

## 6. Metrics

| Metric | Measured | Threshold | Status |
| :--- | ---: | ---: | :---: |
| Suite pass rate | | 100% | |
| Driver checks passed | | 6/6 (7 checks) | |
| Core-module line coverage | | per `COVERAGE.md` | |
| Static blocking findings | | 0 | |
| Benchmark gate | | 7/7 rows | |
| Open P0/P1 defects | | 0 | |

## 7. Conclusion and sign-off

- Exit criteria met (list §4.2 items):
- Items not applicable / deferred to later phases (with masterplan reference):
- **Verdict:** `PASS | FAIL` — signed `<name>`, `<date>`
