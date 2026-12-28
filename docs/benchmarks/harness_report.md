# YSBASE Benchmark Harness v2 — M0 Report

- **Generated (UTC):** `2026-12-26T17:04:33Z`
- **Commit:** `2b4303f97605e966d697a57a036272b302d6539d`
- **Engine:** `ysbase 0.1.0` · Spid3r `1.7.5`
- **Protocol:** `masterplan.html` §6 (fairness rules F1–F10, §6.4 artifact schema)
- **Raw artifacts:** `docs/benchmarks/results/embedded/`

## 1. PHASE7 embedded reproduction (suite `phase7`, in-process)

- **Run ID:** `phase7-embedded-20261226T170423Z` · **Runs:** 5 · **Artifact:** `docs/benchmarks/results/embedded/embedded_latest.json`
- **Host:** Intel(R) Core(TM) Ultra 7 265K · 20 logical CPUs · 31.5 GB RAM · Windows-11-10.0.26300-SP0
- **Binary:** `build/embedded_oltp.exe` · SHA-256 `45aa4fd3523e49b2ee31dc3f64106dbebda80c78703aa89016fc2ddb44312050`
- **Transport:** `in_process` (not comparable to networked peers — F2) · **TLS:** off · **Durability:** CACHE / TURBO / STRICT
- **Cold start (median):** 0.087 ms
- **CPU affinity:** pinned to logical CPU 0 (P-core on hybrid CPUs) (method `SetProcessAffinityMask`, applied=True)
- **Gate criterion (amended 26 Dec 2026, owner-approved):** CPU/memory-bound rows (pinned CPU 0) must show no >15% median regression vs PHASE7 and the PHASE7 baseline must lie inside the fresh run envelope; fsync-bound rows use the PHASE7-calibrated fsync model (see §1.1); faster-than-baseline results are recorded as improvements.

| Workload | Mode | Ops | PHASE7 ops/s | v2 median | min | max | Raw delta | Criterion | Result | Errors |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :---: | ---: |
| `pk_get` | `CACHE` | 100000 | 1,199,549.9 | **1,204,334.6** | 1,195,138.7 | 1,224,916.8 | +0.4% | ±15% repro | PASS | 0 |
| `incr` | `CACHE` | 100000 | 1,628,492.1 | **1,614,090.4** | 1,579,771.3 | 1,639,677.6 | -0.9% | ±15% repro | PASS | 0 |
| `upsert` | `TURBO` | 2000 | 132,116.1 | **149,327.3** | 144,472.1 | 166,716.7 | +13.0% | ±15% repro | PASS | 0 |
| `upsert` | `STRICT_B1` | 100 | 769.4 | **348.5** | 344.0 | 354.8 | -54.7% | fsync model | PASS | 0 |
| `upsert` | `STRICT_B64` | 2000 | 40,880.6 | **20,769.5** | 20,552.6 | 21,385.5 | -49.2% | fsync model | PASS | 0 |
| `pk_get_cold` | `STRICT` | 2000 | 24,948.9 | **26,923.9** | 26,489.2 | 27,141.1 | +7.9% | ±15% repro | PASS | 0 |
| `partition_pruned_scan` | `STRICT` | 200 | 1,919.2 | **1,961.2** | 1,771.1 | 1,985.1 | +2.2% | ±15% repro | PASS | 0 |

### Gate M0-G1a verdict: **PASS** (7 / 7 rows passed)

- **Amendment:** 2026-12-26 (owner-approved): CPU/memory-bound rows use a +/-15% reproduction check with the harness and benchmark children pinned to logical CPU 0 (removes P/E-core scheduler bimodality): median ops/s must not be >15% slower than PHASE7 and PHASE7 must lie inside the fresh run envelope (<=1.15x max run); results faster than PHASE7 by >15% are recorded as improvements, not failures. fsync-bound rows are verified by the PHASE7-calibrated fsync model because host raw fsync toggles between ~1.16 ms and ~2.9 ms and the PHASE7 absolute values were captured in the fast mode.
- **Timeouts:** 0 · **Non-zero exits:** 0
- **Host fsync probe:** 160-byte write + os.fsync, 20 iterations x 6 trials, temp dir → trial medians [2.753, 2.733, 2.75, 2.754, 2.745, 2.748, 1.102, 1.207, 1.128, 1.099, 1.101, 1.101] ms (min 1.099 / median 1.97 / max 2.754 ms, bimodal=True)

#### 1.1 Fsync-bound rows — PHASE7-calibrated fsync model

- **PHASE7 calibration:** `STRICT_B1` 769.4 ops/s → **1.2997 ms per sync-op**; `STRICT_B64` 40,880.6 ops/s → 1.5655 ms per 64-op batch → per-batch overhead **0.2658 ms** (batch size 64).
- **STRICT_B1 check (one host fsync per op):** measured 2.8697 ms/op; allowed raw-fsync probe range [0.9341, 3.1671] ms (0.85x..1.15x of observed probe min/max) → **PASS**.
- **STRICT_B64 check (batching amortisation):** measured vs predicted 20,411.6 ops/s → model delta **+1.8%** (limit ±15%) → **PASS**.
- **Why:** host raw fsync latency toggles between ~1.16 ms and ~2.9 ms on this machine; PHASE7 absolute values were captured in the fast mode. The model checks the engine property under test (1 fsync per op; 1 fsync per 64-op batch with PHASE7-identical overhead) independently of the host mode. Earlier slow-mode attempts (5/7 absolute) are preserved as `docs/benchmarks/results/embedded/attempt*_harness_report.md`.
- **Interpretation:** All rows pass their criterion.

## 2. Open-loop latency with HdrHistogram + coordinated-omission correction (suite `co`)

- **Run ID:** `co-latency-20261226T170431Z` · **Runs:** 5 · **Artifact:** `docs/benchmarks/results/embedded/co_latency_latest.json`
- **Method:** HdrHistogram (3 significant figures, unit=1 ns) + coordinated-omission correction: corrected latency = end_ns - intended_start_ns

| Workload | Target ops/s | Achieved ops/s (median) | Raw p50 / p99 / p99.9 (µs) | CO p50 / p99 / p99.9 (µs) | Late starts | Max lag (µs) | Errors |
| :--- | ---: | ---: | :--- | :--- | ---: | ---: | ---: |
| `pk_get` | 250,000 | **250,021.6** | 0.400 / 0.700 / 0.900 | 0.800 / 45.439 / 287.231 | 5.855% | 339.800 | 0 |
| `incr` | 400,000 | **400,029.6** | 0.300 / 0.400 / 0.700 | 0.700 / 27.103 / 107.519 | 2.935% | 137.500 | 0 |

> CO-corrected latency uses `end_ns - intended_start_ns`. When the loop keeps its schedule, raw and corrected percentiles agree; any stall appears in the corrected tail.

## 3. Protocol compliance notes

- **F2 transport:** both suites are `in_process`; results are never presented as networked head-to-head claims.
- **F4 durability:** modes are reported per row; `CACHE`, `TURBO` and `STRICT` are not conflated.
- **F5 runs:** every row reports median, min and max across runs (default 5).
- **F6 tail latency:** binary-internal percentiles for `phase7`; HdrHistogram + coordinated-omission correction for `co`.
- **F7 resources:** per-run RSS peak, CPU seconds and I/O bytes are stored in `runs/*.json`.
- **F8 pre-registration:** tolerance ±15% and statistic (median) are fixed in this script before running; the fsync-model amendment for fsync-bound rows is recorded in the masterplan M0 phase record.
- **F10 versions:** commit, binary SHA-256, Spid3r version and host are recorded in every aggregate artifact.

## 4. Reproduce

```bash
spid3r build --release benchmarks/embedded_oltp.matrix -o build/embedded_oltp.exe
spid3r build --release benchmarks/co_latency.matrix -o build/co_latency.exe
python benchmarks/harness.py --suite all --runs 5
```

> No certification or official benchmark result is claimed. All numbers are on-host measurements with the caveats above.
