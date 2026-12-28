# YSBASE M2 Tier-B1 Report — Durable Read-Write (TPC-B-like) vs PostgreSQL 16

- **Generated (UTC):** `2026-12-26T20:18:27Z` · **Run ID:** `m2-b1-rw-20261226T201813Z`
- **Artifact:** `docs/benchmarks/results/pgwire/m2-b1-rw-20261226T201813Z.json`
- **Client:** same native Spid3r binary (`build/pgwire_read_client.exe`, mode `rw`) for both engines; loopback TCP; trust auth; TLS off.
- **Transaction (one simple-query round trip):** `BEGIN; UPDATE accounts SET abalance = abalance + 1 WHERE aid = :aid; SELECT abalance FROM accounts WHERE aid = :aid; UPDATE tellers SET tbalance = tbalance + 1 WHERE tid = :tid; UPDATE branches SET bbalance = bbalance + 1 WHERE bid = :bid; INSERT INTO history (hid, aid, delta, ts) VALUES (...); COMMIT;`
- **Durability:** YSBASE tables `MODE STRICT` on `ysbased serve --data-dir <tmp>` (SQL WAL, `fdatasync` per durable statement, **group-committed** across connections); PostgreSQL 16 `postgres:16-alpine` with `fsync=on`, `shared_buffers=16MB`.
- **Runs:** 5 per cell; unique history IDs per run; median/min/max; p50/p99 are median across connections of each connection's own percentiles.

## Results (transactions/s, median of 5 runs)

| C | YSBASE tx/s (min–max) | YSBASE p50/p99 ms | PG16 same-client tx/s (min–max) | PG16 p50/p99 ms | YSBASE / PG16 same-client | PG16 pgbench native-loopback ref tx/s | YSBASE / PG16 native ref |
| ---: | ---: | :---: | ---: | :---: | ---: | ---: | ---: |
| 1 | 142.1 (140–144) | 6.99 / 7.90 | 400.3 (350–415) | 2.41 / 4.47 | 0.35x | 477.6 | 0.30x |
| 16 | 771.8 (755–787) | 20.67 / 28.68 | 1,619.8 (1,480–1,688) | 8.05 / 29.07 | 0.48x | 582.0 | 1.33x |
| 64 | 968.0 (942–983) | 67.49 / 95.33 | 1,751.6 (1,644–1,835) | 27.53 / 108.11 | 0.55x | 541.9 | 1.79x |

## Gate M2-G2 (durable RW, C=16 and C=64)

- **C=1:** YSBASE **142.1 tx/s** · PG16 same-client 400.3 tx/s (0.355x) · PG16 pgbench native-loopback ref 477.6 tx/s → **0.298x** · errors 0 · p99 7.90 ms
- **C=16:** YSBASE **771.8 tx/s** · PG16 same-client 1,619.8 tx/s (0.476x) · PG16 pgbench native-loopback ref 582.0 tx/s → **1.326x** · errors 0 · p99 28.68 ms
- **C=64:** YSBASE **968.0 tx/s** · PG16 same-client 1,751.6 tx/s (0.553x) · PG16 pgbench native-loopback ref 541.9 tx/s → **1.786x** · errors 0 · p99 95.33 ms
- **Verdict: PASS_VS_BASELINE_GAP_VS_CONCURRENT_PG16** — YSBASE STRICT is ≥ 1.0x the 529.8 ops/s baseline at C=16 and C=64 with 0 errors.
- **Honest note:** Gate is evaluated against the stated 529.8 ops/s baseline at C=16/C=64. Against PostgreSQL 16 measured concurrently with the same client, YSBASE trails at C=16 because STRICT logs 4 WAL syncs per transaction while PG16 group-commits once per COMMIT; full concurrent parity is NOT claimed.
- **Concurrent PG16 same-client parity (C=16, C=64): False** — see the same-client ratio column; a ratio below 1.0x is a real gap, not a measurement artefact of the client.

## Honest notes

- PG16 same-client runs cross the Docker Desktop port mapping (~0.27 ms extra round trip); PG16's native-loopback reference is the `pgbench` default TPC-B-like script executed inside the PG16 container (`fsync=on`, `-T 5`), measured on this host at C=1 477.6 / C=16 582.0 / C=64 541.9 tx/s. The PHASE7 C=1 baseline is 529.8 tx/s.
- YSBASE's client runs natively on the host over loopback; the client binary is shared with PG16 same-client runs, so client-side work is identical there.
- YSBASE STRICT logs each durable statement (4 WAL appends per transaction) and group-commits concurrent `fdatasync` waiters behind one leader; PostgreSQL group-commits at transaction commit. The comparison therefore reflects each engine's actual durable write path.
- p99 values come from client-side timestamps per transaction (no coordinated-omission correction) and include the client's own latency.

## Reproduce

```bash
spid3r build benchmarks/pgwire_read_client.matrix --release -o build/pgwire_read_client.exe
spid3r build src/main.matrix --release -o build/ysbased.exe
python benchmarks/pgwire_rw.py --runs 5
```
