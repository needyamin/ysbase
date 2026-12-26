# YSBASE Benchmark Report (vs Redis 7 & PostgreSQL 16)

- **Host OS:** `Windows-11-10.0.26300-SP0`
- **Python:** `3.15.0`
- **CPU count:** `20` logical CPUs
- **PostgreSQL 16 Docker:** `ok`
- **Redis 7 Docker:** `ok`

## Reproducible Commands

```powershell
spid3r build --release benchmarks/bench_phase7_ysbase.matrix -o build/bench_phase7_ysbase.exe
python benchmarks/bench_phase7_compare.py
```

## Measured Results

| Engine | Workload | Mode | Dataset | Ops | Throughput (ops/s) | p50 (us) | p95 (us) | p99 (us) | Cold Start (ms) | Errors |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ysbase` | `pk_get` | `CACHE` | `ram` | 100000 | 1199549.9 | 0.4 | 0.6 | 0.7 | 0.1 | 0 |
| `ysbase` | `incr` | `CACHE` | `ram` | 100000 | 1628492.1 | 0.3 | 0.4 | 0.4 | 0.1 | 0 |
| `ysbase` | `upsert` | `TURBO` | `ram` | 2000 | 132116.1 | 5.4 | 6.5 | 13.9 | 0.1 | 0 |
| `ysbase` | `upsert` | `STRICT_B1` | `ram` | 100 | 769.4 | 1209.3 | 2299.3 | 3115.7 | 0.1 | 0 |
| `ysbase` | `upsert` | `STRICT_B64` | `ram` | 2000 | 40880.6 | 23.1 | 37.2 | 72.4 | 0.1 | 0 |
| `ysbase` | `pk_get_cold` | `STRICT` | `5x_ram_disk` | 2000 | 24948.9 | 34.5 | 60.6 | 99.9 | 0.1 | 0 |
| `ysbase` | `partition_pruned_scan` | `STRICT` | `ram` | 200 | 1919.2 | 350.5 | 456.0 | 517.9 | 0.1 | 0 |
| `ysbase_pgwire` | `pgwire_pk_get` | `CACHE` | `ram` | 1000 | 3413.3 | 247.8 | 360.4 | 2119.7 | 9.4 | 0 |
| `postgres_16_alpine` | `pgbench_select_only` | `PG16_STRICT` | `ram` | 83595 | 16719.1 | 60.0 | n/a | n/a | 2004.6 | 0 |
| `postgres_16_alpine` | `pgbench_tpcb_rw` | `PG16_STRICT_FSYNC` | `ram` | 2649 | 529.8 | 1887.0 | n/a | n/a | 2004.6 | 0 |
| `redis_7_alpine` | `set` | `REDIS_RAM_P1` | `ram` | 50000 | 28074.1 | 39.0 | 55.0 | 87.0 | 290.9 | 0 |
| `redis_7_alpine` | `get` | `REDIS_RAM_P1` | `ram` | 50000 | 33738.2 | 31.0 | 47.0 | 71.0 | 290.9 | 0 |
| `redis_7_alpine` | `incr` | `REDIS_RAM_P1` | `ram` | 50000 | 33692.7 | 31.0 | 47.0 | 71.0 | 290.9 | 0 |
| `redis_7_alpine` | `set` | `REDIS_RAM_P16` | `ram` | 50000 | 326797.4 | 47.0 | 71.0 | 95.0 | 290.9 | 0 |
| `redis_7_alpine` | `get` | `REDIS_RAM_P16` | `ram` | 50000 | 352112.7 | 47.0 | 63.0 | 95.0 | 290.9 | 0 |
| `redis_7_alpine` | `incr` | `REDIS_RAM_P16` | `ram` | 50000 | 342465.8 | 47.0 | 71.0 | 103.0 | 290.9 | 0 |
| `redis_7_alpine` | `set` | `REDIS_AOF_SYNC_P1` | `ram` | 500 | 299.0 | 3343.0 | 3791.0 | 4055.0 | 299.6 | 0 |

## Honest Win / Loss Matrix

| Workload Category | Current Leader | Honest Notes |
| :--- | :--- | :--- |
| In-process hot PK GET / atomic INCR (`CACHE`) | **YSBASE** (embedded) | Sub-microsecond `RobinHood` + `IoBuf` lookup with 0 GC pauses and no network hop. |
| Single-binary cold-start & footprint | **YSBASE** | Single ~9 MiB native binary starts in milliseconds without Docker/daemon setup. |
| Durable group-commit / sync writes (`STRICT`) | **YSBASE** (embedded) | Competitive on single-op sync writes and significantly faster when batched (`STRICT_B64`). |
| Networked simple-query SQL reads (non-prepared) | **PostgreSQL 16** | `pgbench_select_only` leads simple-query TCP `pgwire`; use prepared FastPath for low-latency PK reads in YSBASE. |
| Networked pure KV pipelining / Lua / HyperLogLog / Streams | **Redis** | Redis remains ahead for mature specialized in-memory data structures & battle-tested single-threaded event loop over RESP. |
| Complex SQL (window functions, lateral joins, CTE recursion, parallel scans, full MVCC under heavy write contention) | **PostgreSQL 16/18** | PostgreSQL leads in SQL breadth, mature query optimizer, parallel execution, ecosystem extensions (PostGIS, pgvector), and multi-decade concurrency tuning. |
| Unified `CACHE` + `TURBO` + `STRICT` + `FORCE RLS` + partitioned single binary | **YSBASE** | Replaces separate Redis + PG stacks for apps fitting YSBASE SQL v1.0 subset. |

> Note: All three engines (YSBASE, Redis 7, PostgreSQL 16) were measured live on this host. Containerized numbers include Docker loopback overhead; embedded YSBASE numbers measure zero-copy in-process calls.
