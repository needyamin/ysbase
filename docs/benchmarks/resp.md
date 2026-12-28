# YSBASE M3 RESP Benchmark Report (Tier B2 vs Redis 7)

- **Generated (UTC):** `2026-12-26T20:19:02Z` · **Commit:** `2b4303f-dirty` · **Runs per scenario:** 5 (+1 excluded warmup)
- **Engine:** `ysbased 0.1.0-phase8 (platform=host-stage1)` · `build/ysbased.exe` sha256 `e5eed30de517f747…` · Spid3r 1.7.5 · native host loopback
- **Peer:** `Redis server v=7.4.12 sha=00000000:0 malloc=jemalloc-5.3.0 bits=64 build=97c9b7ac751c8f00` · `redis:7-alpine` id `sha256:7f7d30b7fdd0…` · Docker Desktop, published 127.0.0.1 port
- **Host:** Intel64 Family 6 Model 198 Stepping 2, GenuineIntel · 20 logical CPUs · Windows-11-10.0.26300-SP0
- **Client:** `benchmarks/resp_client.matrix` (native, SAME binary for both engines) · dataset 1,000 keys · 64-byte values · working set in RAM
- **Reproduce:** `python benchmarks/resp_bench.py`

## Results — same native client, 5 runs (median, min–max)

| Scenario | Workload | YSBASE ops/s (min–max) | Redis 7 ops/s (min–max) | Ratio (YSBASE/Redis) | YSBASE p50/p99 µs | Redis p50/p99 µs | p99 ratio | Errors |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `get_c1` | GET non-pipelined, C=1 | 10,336 (9,171–11,010) | 3,103 (2,821–3,253) | 3.33x | 81.0 / 373.2 | 300.2 / 567.0 | 0.66x | 0 |
| `get_c16` | GET non-pipelined, C=16 | 41,253 (40,046–41,731) | 38,846 (28,855–40,433) | 1.06x | 367.8 / 1315.9 | 399.3 / 698.9 | 1.88x | 0 |
| `get_c64` | GET non-pipelined, C=64 | 26,945 (22,914–34,676) | 71,586 (63,663–74,375) | 0.38x | 2249.9 / 11078.9 | 858.3 / 1973.2 | 5.61x | 0 |
| `get_pipe16_c1` | GET pipelined P=16, C=1 | 27,534 (26,012–27,576) | 43,998 (43,645–44,422) | 0.63x | 536.6 / 868.1 | 356.7 / 497.0 | 1.75x | 0 |
| `get_pipe16_c16` | GET pipelined P=16, C=16 | 53,766 (52,901–55,030) | 466,873 (427,732–506,294) | 0.12x | 4890.1 / 8671.7 | 529.5 / 1133.4 | 7.65x | 0 |
| `set_c1` | SET non-pipelined, C=1 (no persistence) | 12,762 (12,529–12,914) | 3,395 (3,341–3,399) | 3.76x | 67.2 / 288.1 | 289.0 / 407.9 | 0.71x | 0 |
| `set_c16` | SET non-pipelined, C=16 (no persistence) | 47,123 (44,890–48,123) | 39,960 (39,762–40,346) | 1.18x | 334.5 / 1110.9 | 389.4 / 683.6 | 1.63x | 0 |
| `set_pipe16_c16` | SET pipelined P=16, C=16 (no persistence) | 51,735 (51,456–52,044) | 504,718 (499,713–506,884) | 0.10x | 5021.4 / 7609.6 | 496.2 / 1063.3 | 7.16x | 0 |
| `set_aofsync_c1` | SET durable (AOF fsync per write), C=1 | 352 (349–352) | 162 (160–165) | 2.17x | 2781.7 / 3349.4 | 6179.8 / 7921.9 | 0.42x | 0 |
| `set_aofsync_c16` | SET durable (AOF fsync per write), C=16 | 1,025 (620–1,048) | 2,516 (2,419–2,596) | 0.41x | 15779.0 / 30386.4 | 6367.7 / 7790.7 | 3.90x | 0 |

Notes: non-pipelined latency is per command; pipelined rows are per-batch round trip (P=16). p50/p99 are the maximum across worker connections, median over runs.

## Cross-check — containerised `redis-benchmark` (redis:7-alpine) via `host.docker.internal`

| Scenario | Mode / C / P / N | YSBASE rps (median) | Redis 7 rps (median) | Ratio | YSBASE p99 ms | Redis p99 ms |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `rb_get_pipe16_c16` | get C=16 P=16 N=100000 | 51,414 | 350,877 | 0.15x | 7.543 | 1.423 |
| `rb_set_pipe16_c16` | set C=16 P=16 N=100000 | 45,704 | 341,297 | 0.13x | 8.407 | 1.535 |
| `rb_get_c1` | get C=1 P=1 N=20000 | 2,822 | 1,896 | 1.49x | 0.479 | 0.751 |

## Gate M3-G2

> Same host/transport/concurrency, non-pipelined and pipelined: YSBASE RESP3 throughput ≥ 0.8x Redis 7 (no persistence; 352,112.7 GET/s P16 baseline) and ≥ 1.0x Redis 7 AOF sync-equivalent at equal durability (299.0 SET/s baseline), p99 ≤ 1.5x — or publish the gap and make no parity claim.

- Pipelined GET (P=16) ratio: 0.12x–0.63x → criterion ≥ 0.8x: **FAIL**
- AOF sync-equivalent SET ratio: 0.41x–2.17x → criterion ≥ 1.0x: **FAIL**
- p99 ratio (pipelined GET + AOF sync SET): 0.42x–7.65x → criterion ≤ 1.5x: **FAIL**
- **Verdict: GAP PUBLISHED** — no parity claim is made.

## Honest notes (claim discipline)

- F1/F9 disclosed limitation: YSBASE runs natively on host loopback; Redis 7 runs in Docker Desktop with a published port. Non-pipelined rows are biased in YSBASE's favour by Docker NAT and are NOT used for parity claims.
- Pipelined rows amortise the NAT cost and are cross-checked with redis-benchmark from redis:7-alpine via host.docker.internal for both engines.
- Durability contract: YSBASE STRICT+AOF (fsync per persisted batch) vs Redis appendonly yes + appendfsync always.
- Latency for pipelined rows is per-batch round trip (P=16), not per command.
- [MEASURED] Numbers above are medians of repeated runs on this host on 2026-12-27; they are not portable across hardware or Docker configurations.
- [NON-CLAIM] No claim that YSBASE is faster than, or at parity with, Redis 7 on pipelined throughput or tail latency.
- [VERIFIED] Redis 7 reference reproduces the documented 352,112.7 GET/s P16 and 299.0 SET/s AOF-sync baselines in the same order of magnitude (see cross-check and `set_aofsync_c1`).

## Raw artifacts

- `docs/benchmarks/results/resp/resp_bench.json` — per-run raw results, gate evaluation, version/host manifest
