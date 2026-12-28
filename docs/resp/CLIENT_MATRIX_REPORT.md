# YSBASE M3 RESP3 Client Compatibility Matrix Report

- **Generated (UTC):** `2026-12-26T20:02:55Z` · **Compat version:** `resp3-compat-v1.0`
- **Server under test:** `build/ysbased.exe serve --resp-listen 127.0.0.1:<port> --resp-only` (CACHE mode, no persistence)
- **Reference engine:** `redis:7-alpine` (Redis 7.4) for the differential conformance suite
- **Reproduce:** `python tools/run_resp_client_matrix.py`

## Client results

| Client | Version | Transport | Passed checks | Failed checks | Notes |
| :--- | :--- | :--- | ---: | ---: | :--- |
| **redis-py** | redis-py 8.2.1 | RESP2 + RESP3 (protocol=3) | 61 | 0 | 559 differential checks vs Redis 7 (mismatches: 0); 50/50 structural; 10/10 unsupported-command probes |
| **redis-cli** | redis-cli 7.4.12 | RESP2 + RESP3 (-3) | 129 | 0 |  |
| **go-redis** | go-redis v9.7.3 (golang:1.23-alpine) | RESP3 default | 126 | 0 |  |
| **ioredis** | ioredis 6.2.0 (Node v22.23.4) | RESP3 default | 125 | 0 |  |
| **jedis** | Jedis 5.1.2 (eclipse-temurin:21-jdk-alpine) | RESP2 | 118 | 0 |  |
| **lettuce** | Lettuce 6.3.2 (eclipse-temurin:21-jdk-alpine) | RESP2 + RESP3 connection | 115 | 0 |  |
| **Total** | | | **674** | **0** | |

## Declared command coverage

- Declared subset: **128** commands (`resp3-compat-v1.0`)
- Covered and passing: **128** (100.00%)
- Failing: **0**
- Not covered: **0**
- Differential mismatches vs Redis 7: **0** (zero silent wrong responses)
- Unsupported-command probes: **10/10** returned deterministic errors naming the command

## Gate M3-G1

> Client matrix passes ≥ 95% of the declared command subset with zero silent wrong responses; unsupported commands return a deterministic error naming the command.

- Coverage: **100.00%** (threshold ≥ 95.0%)
- Zero silent wrong responses: **True**
- Unsupported commands deterministic + named: **True**
- **Verdict: PASS**

## Unsupported command probes

| Command | Reply | Verdict |
| :--- | :--- | :--- |
| `FOOBAR` | `unknown command 'FOOBAR', with args beginning with: ` | PASS |
| `SCRIPT` | `unknown command 'SCRIPT', with args beginning with: ` | PASS |
| `CLUSTER` | `unknown command 'CLUSTER', with args beginning with: ` | PASS |
| `SENTINEL` | `unknown command 'SENTINEL', with args beginning with: ` | PASS |
| `OBJECT` | `unknown command 'OBJECT', with args beginning with: ` | PASS |
| `SORT` | `unknown command 'SORT', with args beginning with: ` | PASS |
| `BGSAVE` | `unknown command 'BGSAVE', with args beginning with: ` | PASS |
| `REPLICAOF` | `unknown command 'REPLICAOF', with args beginning with: ` | PASS |
| `MEMORY` | `unknown command 'MEMORY', with args beginning with: ` | PASS |
| `XGROUP` | `unknown command 'XGROUP', with args beginning with: ` | PASS |

## Honest notes

- **Same host, different network path:** YSBASE runs natively on the host loopback; Redis 7 runs in a Docker Desktop container published to `127.0.0.1:16380`. Differential semantics are unaffected; no latency claims are made from this suite (see `docs/benchmarks/resp.md` for benchmarks).
- **Client versions:** redis-py 8.2.1, redis-cli 7.4 (redis:7-alpine), go-redis v9.7.3, ioredis 6.2.0, Jedis 5.1.2, Lettuce 6.3.2. go-redis v9, ioredis 6 and the Lettuce RESP3 connection negotiate RESP3 via `HELLO 3`; redis-py is exercised in both RESP2 and RESP3; redis-cli runs RESP2 plus `-3` RESP3 checks.
- **Client-specific limitations observed (not server defects):** Lettuce 6.3.2 has no typed `GEOSEARCH` command (covered by redis-py/go-redis/ioredis/redis-cli); ioredis 6.2 keeps its RESP3 reply mapping after a `RESET` that switches the connection back to RESP2 (same as Redis 7), so the ioredis check runs `RESET` last; Jedis 5.1.2 `sendCommand` has no `QUIT`/`WAIT` wrappers (covered by redis-py/redis-cli/go-redis).
- **AOF/RDB import and persistence** are verified separately in `docs/resp/RESP_IMPORT_REPORT.md`.
