# M7 — Benchmark Tiers B4 (TPC-C-Derived OLTP) & B5 (TPC-H-Derived Analytics)

- **Date:** 2026-12-28
- **Host:** Windows 11 (`10.0.26300-SP0`), 20 logical CPUs, NVMe, Spid3r v1.7.5 LLVM 23 AOT release builds

> **[NON-CLAIM — MANDATORY DISCLOSURE]:** Both **B4** and **B5** below are **derived, synthetic benchmark workloads inspired by TPC-C and TPC-H**. They are **NOT** official TPC-C or TPC-H results, are not TPC-audited, and must never be cited as official TPC metrics or compared against published TPC submissions.

## 1. Tier B4 — TPC-C-Derived OLTP (`benchmarks/tpcc_oltp.matrix`) `[MEASURED]`

Raw artifact: [`docs/benchmarks/results/scale/b4_tpcc_derived.json`](results/scale/b4_tpcc_derived.json).

Mix: **New-Order (`45%`)**, **Payment (`43%`)**, **Order-Status (`4%`)**, **Delivery (`4%`)**, **Stock-Level (`4%`)** on embedded `StorageEngine` (in-process, zero network hop, single thread, `0` errors).

| Durability Mode | Txns | Elapsed (ms) | Derived TPS | p50 (µs) | p95 (µs) | p99 (µs) | Errors |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `MODE_TURBO` | `2,000` | `42.52` | **`47,037.8`** | **`11`** | `33` | `56` | `0` |
| `MODE_STRICT` *(single-op fsync)* | `300` | `345.37` | **`868.6`** | `1,210` | `1,359` | `2,388` | `0` |

*Caveat: Embedded single-node measurement with 250 seeded rows — does not model multi-warehouse network contention, think time, or distributed locking required by the full TPC-C specification.*

## 2. Tier B5 — TPC-H-Derived Analytics (`benchmarks/columnar_olap.matrix`) `[MEASURED]`

Full report: [`columnar_olap.md`](columnar_olap.md) (23/23 PostgreSQL 16.16 differential steps matched; 30,000 synthetic `lineitem` rows, 3,000 `orders`, 300 `customer`, best of 5 runs).

| Derived Query | Row Mode (`MODE CACHE`) | Columnar (`MODE COLUMN`) | Ratio |
| :--- | ---: | ---: | ---: |
| Q1-like pricing summary (`GROUP BY`) | `1,014 ms` | `1,457 ms` | `0.70x` *(slower)* |
| Q6-like revenue scan (zone-map pruned `23/30`) | `1,010 ms` | **`186 ms`** | **`5.43x` faster** |
| Q3-like 3-table join (filter pushdown) | `1,858 ms` | **`1,632 ms`** | **`1.14x` faster** |

Columnar compression: `1,133,730 B` raw → `149,804 B` deflated (**ratio `0.132`**, ≈ `7.6x`).

## 3. Reproduce

```powershell
spid3r build benchmarks/tpcc_oltp.matrix --release -o build/tpcc_oltp.exe
.\build\tpcc_oltp.exe
spid3r build benchmarks/columnar_olap.matrix --release -o build/columnar_olap.exe
.\build\columnar_olap.exe
```
