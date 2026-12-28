# YSBASE M2 Tier-B1 Report — pgwire Head-to-Head vs PostgreSQL 16 (loopback TCP)

- **Generated (UTC):** `2026-12-28T19:06:43Z` · **Run ID:** `m2-b1-read-20261228T190629Z`
- **Artifact:** `docs/benchmarks/results/pgwire/m2-b1-read-20261228T190629Z.json`
- **Client:** same native Spid3r binary (`build/pgwire_read_client.exe`) for both engines; loopback TCP; trust auth; TLS off.
- **Workload:** `SELECT val FROM bench_kv WHERE id = <0..999>` (1000-row table, 1 row returned). `simple` = one Query('Q') per op; `prepared` = Parse+Describe once per connection, then Bind+Execute+Sync per op.
- **Setup:** YSBASE native `build/ysbased.exe serve` on host, table `MODE CACHE`; PostgreSQL 16 `postgres:16-alpine` container (`shared_buffers=16MB`, `fsync=on`), port 127.0.0.1:15439.
- **Runs:** 5 per cell; median/min/max; p50/p99 are the median across connections of each connection's own percentiles (client-side `mono_ns` around each round trip).

## Results (ops/s, median of 5 runs)

| Mode | C | YSBASE ops/s (min–max) | YSBASE p50/p99 µs | PG16 same-client ops/s (min–max) | PG16 same-client p50/p99 µs | YSBASE / PG16 same-client | PG16 pgbench native-loopback ref ops/s | YSBASE / PG16 native ref |
| :--- | ---: | ---: | :---: | ---: | :---: | ---: | ---: | ---: |
| `prepared` | 1 | 13,235.2 (13,086–13,823) | 60.6 / 296.8 | n/a | n/a | n/a | 16377.0 | 0.81x |
| `prepared` | 16 | 134,090.3 (129,028–134,729) | 110.0 / 311.0 | n/a | n/a | n/a | 89845.7 | 1.49x |
| `prepared` | 64 | 153,750.4 (153,552–155,393) | 382.4 / 638.2 | n/a | n/a | n/a | 170572.2 | 0.90x |
| `prepared_bin` | 1 | 14,017.9 (13,877–14,138) | 58.4 / 275.1 | n/a | n/a | n/a | n/a | n/a |
| `prepared_bin` | 16 | 135,624.3 (134,108–139,226) | 107.8 / 255.3 | n/a | n/a | n/a | n/a | n/a |
| `prepared_bin` | 64 | 154,300.5 (151,614–155,497) | 389.4 / 606.6 | n/a | n/a | n/a | n/a | n/a |

## Gate M2-G1 (C=1 prepared read OLTP)

- Gate not evaluated (missing YSBASE or PG16 cells).

## Honest notes

- **Two comparisons are shown and they answer different questions.** (1) *Same-client*: identical native client binary on the host for both engines; PG16 is reached through Docker Desktop port mapping, which adds ~0.27 ms per round trip — that penalises PG16 and is not a fair parity basis. (2) *Native-loopback reference*: PG16 numbers from `pgbench` running inside the PG16 container (the same method as the PHASE7 baseline); YSBASE numbers from the native client on host loopback. The client implementations differ (pgbench vs Spid3r native client), so high-concurrency ratios are indicative, not strictly like-for-like.
- M2-G1 not evaluated.
- YSBASE prepared C=16 (134,090 ops/s) is 1.49x the PG16 prepared C=16 native reference (89,846); C=64 (153,750 ops/s) is 0.90x the PG16 prepared C=64 reference (170,572). Client difference caveat applies.
- Simple-query C=1 cell missing.
- p99 values come from per-connection client-side latency samples (no coordinated-omission correction); they are comparable between engines only in the same-client rows.
- This is a read-only workload: it does not exercise WAL/fsync. Durable read-write (TPC-B-like) results are in `pgwire_rw.md`.

## Reproduce

```bash
spid3r build benchmarks/pgwire_read_client.matrix --release -o build/pgwire_read_client.exe
spid3r build src/main.matrix --release -o build/ysbased.exe
python benchmarks/pgwire_read.py --runs 5
```
