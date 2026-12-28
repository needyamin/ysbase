# YSBASE M2 Tier-B1 Report — pgwire Head-to-Head vs PostgreSQL 16 (loopback TCP)

- **Generated (UTC):** `2026-12-26T20:18:12Z` · **Run ID:** `m2-b1-read-20261226T201529Z`
- **Artifact:** `docs/benchmarks/results/pgwire/m2-b1-read-20261226T201529Z.json`
- **Client:** same native Spid3r binary (`build/pgwire_read_client.exe`) for both engines; loopback TCP; trust auth; TLS off.
- **Workload:** `SELECT val FROM bench_kv WHERE id = <0..999>` (1000-row table, 1 row returned). `simple` = one Query('Q') per op; `prepared` = Parse+Describe once per connection, then Bind+Execute+Sync per op.
- **Setup:** YSBASE native `build/ysbased.exe serve` on host, table `MODE CACHE`; PostgreSQL 16 `postgres:16-alpine` container (`shared_buffers=16MB`, `fsync=on`), port 127.0.0.1:15439.
- **Runs:** 5 per cell; median/min/max; p50/p99 are the median across connections of each connection's own percentiles (client-side `mono_ns` around each round trip).

## Results (ops/s, median of 5 runs)

| Mode | C | YSBASE ops/s (min–max) | YSBASE p50/p99 µs | PG16 same-client ops/s (min–max) | PG16 same-client p50/p99 µs | YSBASE / PG16 same-client | PG16 pgbench native-loopback ref ops/s | YSBASE / PG16 native ref |
| :--- | ---: | ---: | :---: | ---: | :---: | ---: | ---: | ---: |
| `simple` | 1 | 4,369.4 (4,183–4,535) | 186.7 / 1827.2 | 2,518.1 (2,406–2,644) | 378.1 / 650.4 | 1.74x | 12886.8 | 0.34x |
| `simple` | 16 | 56,351.2 (53,546–56,922) | 214.6 / 2640.9 | 28,283.9 (24,259–28,687) | 544.8 / 1012.8 | 1.99x | 123897.3 | 0.45x |
| `simple` | 64 | 56,628.5 (34,432–58,864) | 235.9 / 28454.6 | 45,038.6 (43,444–46,436) | 1315.2 / 3410.1 | 1.26x | 144746.5 | 0.39x |
| `prepared` | 1 | 9,575.3 (9,343–9,734) | 89.2 / 262.1 | 2,720.5 (2,640–2,814) | 348.5 / 618.6 | 3.52x | 16377.0 | 0.58x |
| `prepared` | 16 | 121,232.1 (116,949–127,008) | 117.2 / 342.6 | 32,062.8 (30,862–32,307) | 480.7 / 834.2 | 3.78x | 89845.7 | 1.35x |
| `prepared` | 64 | 174,490.3 (168,261–242,221) | 145.4 / 3899.1 | 48,485.7 (43,243–49,186) | 1211.8 / 3391.3 | 3.60x | 170572.2 | 1.02x |

## Gate M2-G1 (C=1 prepared read OLTP)

- YSBASE prepared C=1: **9,575.3 ops/s** (p99 262.1 µs)
- PG16 pgbench native-loopback reference: **16,377.0 ops/s** (prepared C=1, measured on this host) · PHASE7 baseline: 16,719.1 ops/s
- **Ratio vs PG16 native reference: 0.58x** · vs PHASE7 baseline: 0.57x
- Same-client (Docker-NAT-penalised) PG16 C=1 prepared: 2,720.5 ops/s (YSBASE/PG16 = 3.52x — **not used for parity claims**)
- **Verdict: GAP_PUBLISHED** — single-connection throughput gap published (0.58x of PG16 prepared C=1); **no C=1 parity claim is made**. At C=16/C=64 prepared, see the table above.


## Honest notes

- **Two comparisons are shown and they answer different questions.** (1) *Same-client*: identical native client binary on the host for both engines; PG16 is reached through Docker Desktop port mapping, which adds ~0.27 ms per round trip — that penalises PG16 and is not a fair parity basis. (2) *Native-loopback reference*: PG16 numbers from `pgbench` running inside the PG16 container (the same method as the PHASE7 baseline); YSBASE numbers from the native client on host loopback. The client implementations differ (pgbench vs Spid3r native client), so high-concurrency ratios are indicative, not strictly like-for-like.
- M2-G1 is evaluated against the native-loopback reference: YSBASE prepared C=1 is **0.58x** of PG16 prepared C=1 (16,377.0 ops/s) and 0.57x of the PHASE7 baseline (16,719.1 ops/s). The gap is published; no C=1 parity claim is made.
- YSBASE prepared C=16 (121,232 ops/s) is 1.35x the PG16 prepared C=16 native reference (89,846); C=64 (174,490 ops/s) is 1.02x the PG16 prepared C=64 reference (170,572). Client difference caveat applies.
- Simple-query C=1 is slower than prepared (parsing + planning per query, no FastPath for most simple shapes) — 4,369 ops/s vs PG16 simple native reference 12,887.
- p99 values come from per-connection client-side latency samples (no coordinated-omission correction); they are comparable between engines only in the same-client rows.
- This is a read-only workload: it does not exercise WAL/fsync. Durable read-write (TPC-B-like) results are in `pgwire_rw.md`.

## Reproduce

```bash
spid3r build benchmarks/pgwire_read_client.matrix --release -o build/pgwire_read_client.exe
spid3r build src/main.matrix --release -o build/ysbased.exe
python benchmarks/pgwire_read.py --runs 5
```
