# YSBASE M2-T3 Report — COPY IN/OUT Throughput vs PostgreSQL 16 (loopback TCP)

- **Generated (UTC):** `2026-12-26T20:19:02Z` · **Run ID:** `m2-copy-20261226T201827Z`
- **Artifact:** `docs/benchmarks/results/pgwire/m2-copy-20261226T201827Z.json`
- **Client:** same native Spid3r binary (`build/ci/pgwire_copy_client.exe`) for both engines; loopback TCP; trust auth; TLS off.
- **Workload:** `COPY bench_copy (id, v) FROM STDIN` / `COPY bench_copy TO STDOUT`, 200,000 rows of `"<id>\tval_<id>\n"`, CopyData chunk = 2,000 rows. `in` starts from an empty table (table dropped/recreated or truncated before each run); `out` reads a table seeded once with 200,000 rows.
- **Setup:** YSBASE native `build/ysbased.exe serve` on host, table `MODE CACHE`; PostgreSQL 16 `postgres:16-alpine` container (`shared_buffers=16MB`, `fsync=on`), port 127.0.0.1:15439.
- **Runs:** 5 per cell; median/min/max; throughput is client-side `mono_ns` around the COPY exchange (connection setup excluded).

## Results (median of 5 runs)

| Direction | Engine | Rows/s (min–max) | MiB/s (median) | Elapsed ms (median) | Errors |
| :--- | :--- | ---: | ---: | ---: | ---: |
| COPY IN | ysbase | 48,961.6 (48,804–49,158) | 0.79 | 4084.8 | 0 |
| COPY IN | pg16 | 1,093,822.0 (1,025,374–1,157,549) | 17.62 | 182.8 | 0 |
| COPY OUT | ysbase | 230,079.6 (216,198–236,274) | 3.71 | 869.3 | 0 |
| COPY OUT | pg16 | 2,202,371.5 (1,867,543–2,229,761) | 35.47 | 90.8 | 0 |

## Same-client ratio (YSBASE / PG16)

- **COPY IN:** YSBASE 48,961.6 rows/s vs PG16 same-client 1,093,822.0 rows/s → **0.04x**
- **COPY OUT:** YSBASE 230,079.6 rows/s vs PG16 same-client 2,202,371.5 rows/s → **0.10x**

## Informational PG16 native reference (psql `\copy` in-container, `\timing on`)

| Direction | Rows/s | Elapsed ms | Method |
| :--- | ---: | ---: | :--- |
| COPY IN | 1,207,970.2 | 165.6 | psql \copy in-container, \timing on |
| COPY OUT | 8,741,640.8 | 22.9 | psql \copy in-container, \timing on |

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
