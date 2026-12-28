# YSBASE M3 RESP Import Verification Report (RDB / AOF)

- **Generated (UTC):** `2026-12-26T18:25:09Z`
- **Reference engine:** `redis:7-alpine` — `Redis server v=7.4.12 sha=00000000:0 malloc=jemalloc-5.3.0 bits=64 build=97c9b7ac751c8f00` (RDB v12 / multi-part AOF)
- **Tool:** `build/ysbased.exe resp-import --rdb FILE --aof FILE --out OUT.aof --report report.json`
- **Reproduce:** `python tools/resp_import_check.py`

## Scenarios

| Scenario | Input | Input bytes | Keys imported | Types | Verification report | Redis-vs-YSBASE key-by-key diff | Verdict |
| :--- | :--- | ---: | ---: | :--- | :--- | :--- | :--- |
| RDB snapshot (v12) | `dump.rdb` | 24,325 | 21 | hash:3, list:3, set:3, string:8, zset:4 | verified=True digest=`313133353739…` skipped=0 | 0 diffs | **PASS** |
| AOF command stream (incr) | `incr.aof` | 78,317 | 23 | hash:3, list:3, set:3, stream:1, string:9, zset:4 | verified=True digest=`323734383830…` skipped=0 | 0 diffs | **PASS** |
| RDB base + AOF incremental | `dump.rdb + incr.aof` | 89,885 | 23 | hash:3, list:3, set:3, stream:1, string:9, zset:4 | verified=True digest=`323734383830…` skipped=0 | 0 diffs | **PASS** |

## Coverage of Redis encodings exercised

| Redis 7.4 RDB encoding | Type id | Imported |
| :--- | ---: | :--- |
| String — raw / int-encoded (8/16/32) / LZF-compressed / binary | 0 | yes (`str:plain`, `str:int`, `str:big`, `str:lzf`, `str:bin`) |
| List — quicklist2 (listpack nodes, LZF-compressed node, PLAIN node) | 18 | yes (`list:small`, `list:large`, `list:plain`) |
| Set — intset / listpack / hashtable | 11 / 20 / 2 | yes (`set:int`, `set:small`, `set:large`) |
| Hash — listpack / hashtable | 16 / 4 | yes (`hash:small`, `hash:large`, `hash:int`) |
| ZSet — listpack / skiplist binary double | 17 / 5 | yes (`zset:small`, `zset:large`, `zset:frac`) |
| Expiry — EXPIRETIME_MS opcode | 252 | yes (`str:ttl`, `hash:small`, `list:small`) |
| Stream (AOF `XADD` records) | 19 (RDB) | AOF path yes (`stream:one`); RDB stream payloads are reported as skipped, not silently dropped |

## Honest notes

- RDB stream payloads (type 19/21 listpacks) and module/function payloads are **not** decoded; the importer stops and records them in `reasons` / `skipped` rather than guessing. Streams migrate through AOF (`XADD`) records.
- Redis 7.4 hash-field TTL encodings (type 22+) are not decoded; keys using them are reported as skipped.
- The importer writes a canonical YSBASE AOF of *effect* commands (`SET`/`HSET`/`RPUSH`/`SADD`/`ZADD`/`XADD`/`PEXPIREAT`), then reopens and replays it into a fresh store and compares per-key digests (`verified=true`).
- Docker port mapping and `redis-cli` defaults are unchanged from the M3 benchmark methodology; no numbers in this report are throughput claims.
