# YSBASE M2-T1 Report — Connection Multiplexer (poller worker loops vs dedicated threads)

- **Generated (UTC):** `2026-12-26T20:15:24.429708Z` · **Run ID:** `m2-mux-workers-20261226T201435Z`
- **Artifact:** `docs/benchmarks/results/pgwire/m2-mux-workers-20261226T201435Z.json`
- **Client:** native `build/pgwire_read_client.exe`, loopback TCP, prepared `SELECT val FROM bench_kv WHERE id = <0..999>` (1000-row `MODE CACHE` table), read-only.
- **Runs per cell:** 3 (median / min / max reported); 0 errors in every run.

## Results (prepared read, ops/s median)

| Workers | C=1 | C=16 | C=64 |
|---:|---:|---:|---:|
| **0** (default, thread per conn) | 9,625.7 | 123,683.9 | 214,650.4 |
| **4** (poller mux) | 7,885.7 | 51,489.0 | 46,696.1 |
| **16** (poller mux) | 7,916.2 | 99,611.4 | 116,525.4 |
| **32** (poller mux) | 8,520.3 | 105,483.5 | 114,434.1 |

## Reading the numbers

- `--workers 0` is the default: one dedicated thread per connection (blocking read loop).
- `--workers N` routes pgwire and RESP connections through `src/ops/mux.matrix`: N worker tasks, each owning one `poller_*` instance, with bounded per-worker adoption queues (backpressure: when every queue is full `adopt()` sheds the connection and the server returns SQLSTATE 53300 / `-ERR max number of clients reached`).
- Each worker serves every ready connection once per cycle in rotating tenant order; each turn processes at most 32 messages (`PG_TURN_QUANTUM` / `RESP_TURN_QUANTUM`) so a pipelined client cannot hold a worker indefinitely.
- Measured trade-off: the poller mux bounds thread count and adds tenant fairness/backpressure, but on this 20-logical-CPU host its per-cycle poller + dispatch overhead costs throughput at high concurrency compared with Spid3r's cheap blocking threads. The default therefore stays `--workers 0` so the published M2-G1 / M2-G2 / M2-T3 / M3-G2 results remain measured on the default configuration; mux mode is opt-in.
- Stage 2 (YamOS `YamRing`) is intended to replace the `poller_*` calls inside `src/ops/mux.matrix`; servers depend only on `adopt()/stats()/stop()`.

## Verification (M2-T1)

- `tests/test_mux.matrix` -> `MUX_TESTS_OK`: 2 workers, 8 concurrent line-echo connections across 2 tenants (ordered replies, both workers used), turn quantum with `busy` carry-over, bounded-queue shedding (`shed=1`), `stop()` closes parked and queued connections and joins workers, `adopt()` after stop is refused.
- Driver matrix (`python tools/run_driver_matrix.py` and `python tools/run_driver_matrix.py --workers 4`): 7/7 checks PASS in both modes (spid3r db.matrix, python pgwire v3, psycopg, node-postgres, psql TLS, pgx v5 TLS, JDBC TLS).
- RESP client matrix (`python tools/run_resp_client_matrix.py`, server with `--workers 4`): 6 clients, 674 checks, 0 failures, 559 differential checks vs Redis 7.4 with 0 mismatches, 128/128 declared commands -> M3-G1 PASS.
- TLS over the mux: the multiplexer turn probes the TLS stack with a 1 ms timeout before parking (`probe_more()` in `src/wire/protocol.matrix` / `src/resp/protocol.matrix`), because the native TLS layer may hold decrypted records after a short read while the raw socket is no longer readable.

## Code map

- `src/ops/mux.matrix` — `ConnectionMux` (`start`, `adopt`, `stop`, `stats`), worker loop, tenant-rotating fair schedule, bounded channel queues.
- `src/wire/server.matrix` — `_pg_turn` / `_serve_msg` integration, `set_mux()`.
- `src/resp/server.matrix` — `_resp_turn` / `_apply_cmd` integration, `set_mux()`.
- `src/main.matrix` — `--workers N`, `--mux-queue N`; one process-wide multiplexer shared by the pgwire and RESP servers.
