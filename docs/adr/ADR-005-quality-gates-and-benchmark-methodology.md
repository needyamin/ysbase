# ADR-005: Quality Gates, Claim Labels and Benchmark Methodology (M0–M1)

- **Status:** Accepted (owner-approved 26 Dec 2026)
- **Date:** 2026-12-26

## Context

M0 froze the verified baseline and built the measurement machinery; M1 adds the quality system. Several decisions affect how every later claim is produced and verified:

1. The README/dev.html contained unlabelled numbers and some stale figures that disagreed with the raw PHASE7 report.
2. The PHASE7 embedded benchmark ran without CPU pinning on a hybrid CPU (P-cores + E-cores) and on a host whose raw fsync latency toggles between ~1.16 ms and ~2.9 ms, so the original M0-G1 "median within ±15%" rule failed 2/7 rows for environmental reasons.
3. Spid3r provides native tooling (`check --json --strict-types`, `run --engine vm --coverage`, `fmt --check`, `list/audit --json`) that YSBASE had not yet wired into gates.
4. Native VM line coverage previously under-reported code executed in spawned tasks (Spid3r BUG-001, fixed in v1.7.5); `wire` is now gated directly.

## Decision

1. **Claim labels:** every public claim carries `[VERIFIED]`, `[MEASURED]`, `[TARGET]` or `[NON-CLAIM]` and an evidence link. Raw artifacts outrank generated reports, which outrank README/marketing. A loss is published with the same prominence as a win.
2. **Harness v2 methodology:** 5 runs, median/min/max, pinned to logical CPU 0 (`SetProcessAffinityMask` / `sched_setaffinity`), HdrHistogram (3 significant figures) + coordinated-omission correction, per-run RSS/CPU/I/O capture, §6.4 JSON artifacts. All prior attempts are preserved (`docs/benchmarks/results/embedded/attempt*_*`).
3. **M0-G1 amended criterion:** CPU/memory-bound rows must show no >15% median regression vs PHASE7 and PHASE7 must lie inside the fresh run envelope (≤1.15× max run); faster-than-baseline results are recorded as improvements. fsync-bound rows are verified by the PHASE7-calibrated fsync model (B1 = one host fsync per op inside the observed raw-fsync probe range; B64 within ±15% of the predicted batching throughput using PHASE7's per-batch overhead of 0.2658 ms).
4. **Static gate (ISO/IEC 5055-aligned):** `spid3r check --json --strict-types --deny-warnings` on all `.matrix` files (regular diagnostics blocking; strict-types advisory; `src/platform/yamos_adapter.matrix` excluded on desktop because it requires the YamOS stdlib and is verified on YamOS); token-based complexity ceiling 200 with >60 hotspots reported; secret scan with explicit test-canary allowlist; zero third-party packages + module-origin audit; formatting advisory.
5. **Coverage:** native `spid3r run --engine vm --coverage` over all `tests/test_*.matrix`; core-module regression floors (storage ≥62%, txn ≥62%, sql ≥50%, wire ≥38%, crypto ≥78%, repl ≥50%, backup ≥85%) set below the measured baselines and ratcheted later (`wire` re-enabled on 29 Dec 2026 after Spid3r v1.7.5 fixed BUG-001; measured 42.96%). Trend history appended to `docs/quality/coverage_history.jsonl`.
6. **Quality documents:** ISO/IEC 25010:2023 register, ISO/IEC/IEEE 29119-aligned test plan + templates, ISO/IEC/IEEE 42010-aligned architecture description, defect taxonomy/process. `tools/quality_report.py` generates the measured quality report and §4.2 gate-matrix status.
7. **Supply chain:** SPDX 2.3 SBOM, `SHA256SUMS.txt`, provenance JSON, reproducible-build instructions. The v0.1.0 RC checksum file is signed with an **ephemeral development Ed25519 key** (public key + signature published, private key discarded); this is explicitly not a production trust anchor — production signing-key ceremony is an owner action.

## Evidence

- `docs/benchmarks/harness_report.md` (7/7 PASS under amended criterion), `docs/benchmarks/results/embedded/attempt1..5_*`
- `docs/quality/static_report.json`, `docs/quality/STATIC_ANALYSIS.md`
- `docs/quality/coverage_latest.json`, `docs/quality/COVERAGE.md`, `docs/quality/coverage_history.jsonl`
- `docs/quality/QUALITY_REPORT.md`, `docs/benchmarks/ci/20261226-local/ci_gate_report.md`
- `C:\Users\needyamin\OneDrive\Desktop\spid3r\bugs.html` (BUG-001, OBS-001)

## Consequences

- Gate results are reproducible on a hybrid CPU / noisy-fsync host and still fail on real regressions (>15% slower median, or PHASE7 above the fresh envelope).
- Coverage thresholds are honest floors, not aspirations; strict-types (227 advisory diagnostics), 11 complexity hotspots >60 and formatting (15/73 canonical) are tracked as ratcheted backlog.
- Spid3r tooling gaps are logged upstream (BUG-001) instead of worked around silently.
- No ISO/FIPS/CC certification or official TPC result is claimed; the quality register is an engineering measurement model.
