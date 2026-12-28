# YSBASE M2-T3 Report — COPY IN/OUT Throughput vs PostgreSQL 16 (loopback TCP)

- **Generated (UTC):** `2026-12-28T19:16:18Z` · **Run ID:** `m2-copy-20261228T191613Z`
- **Artifact:** `docs/benchmarks/results/pgwire/m2-copy-20261228T191613Z.json`
- **Client:** same native Spid3r binary (`build/ci/pgwire_copy_client.exe`) for both engines; loopback TCP; trust auth; TLS off.
- **Workload:** `COPY bench_copy (id, v) FROM STDIN` / `COPY bench_copy TO STDOUT`, 200,000 rows of `"<id>\tval_<id>\n"`, CopyData chunk = 2,000 rows. `in` starts from an empty table (table dropped/recreated or truncated before each run); `out` reads a table seeded once with 200,000 rows.
- **Setup:** YSBASE native `build/ysbased.exe serve` on host, table `MODE CACHE`; PostgreSQL 16 `postgres:16-alpine` container (`shared_buffers=16MB`, `fsync=on`), port 127.0.0.1:15439.
- **Runs:** 5 per cell; median/min/max; throughput is client-side `mono_ns` around the COPY exchange (connection setup excluded).

## Results (median of 5 runs)

| Direction | Engine | Rows/s (min–max) | MiB/s (median) | Elapsed ms (median) | Errors |
| :--- | :--- | ---: | ---: | ---: | ---: |
| COPY IN | ysbase | 363,808.2 (354,208–372,390) | 5.86 | 549.7 | 0 |
| COPY OUT | ysbase | 255,034.4 (252,904–255,206) | 4.11 | 784.2 | 0 |

## Same-client ratio (YSBASE / PG16)


## Honest notes

- **Docker Desktop port mapping** adds per-round-trip latency to the PG16 same-client path. COPY is bulk-streamed, so the effect is smaller than for OLTP, but PG16 same-client numbers are still slightly penalised. The in-container psql `\copy` reference is shown for orientation only: psql runs inside the same container as the server and reads/writes a local file, so it is not strictly like-for-like with the host native client streaming over TCP.
- YSBASE COPY OUT streams: `CopyOutCursor` scans table slots in 256-row batches under the read lock and rows are packed into ≤32 KiB CopyData frames (previously the whole table was materialised by a SELECT, which hit the 4 MiB work_mem cap at ~32,832 rows, and each row was sent as its own CopyData message). Memory is O(batch); cancel flag and statement_timeout are still enforced every 256 slots. COPY IN applies rows one at a time through the regular INSERT executor under the table write lock (per-row statement build) — the main remaining optimisation target (tracked under M2-T2 zero-allocation pipeline).
- COPY IN is atomic when not inside an explicit transaction: a mid-stream failure (bad row, constraint violation, client CopyFail, or I/O error) rolls back every row of the COPY and stray CopyData/CopyDone/CopyFail messages are dropped deterministically — verified by `tests/test_copy_recovery.matrix` (`COPY_RECOVERY_OK`).
- Both engines are single-connection, single-threaded clients for this benchmark (C=1 per direction); concurrency scaling of COPY is not measured here.

## Reproduce

```bash
spid3r build benchmarks/pgwire_copy_client.matrix --release -o build/ci/pgwire_copy_client.exe
spid3r build src/main.matrix --release -o build/ysbased.exe
python benchmarks/pgwire_copy.py --runs 5 --rows 200000 --chunk-rows 2000
```
