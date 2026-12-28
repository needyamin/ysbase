# YSBASE RESP3 Command Compatibility Matrix — `resp3-compat-v1.0`

- **Generated (UTC):** `2026-12-26T20:02:55Z`
- **Declared subset:** 128 commands (48 core from `masterplan.html` M3-T2 + 80 declared v1.0 extensions).
- **Legend:** `PASS` = exercised by at least one client suite and failed by none; differential = byte/semantics compared against Redis 7.4 (`redis:7-alpine`).
- **Unsupported commands:** always return `-ERR unknown command '<NAME>', with args beginning with: ...` (deterministic, names the command).

## Matrix

| Command | Category | Requirement | Differential vs Redis 7 | Clients covering | Status | Semantic notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SET` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Supports NX/XX/GET/KEEPTTL/EX/PX/EXAT/PXAT; relative TTLs are persisted as absolute PXAT. |
| `SETEX` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Relative TTL; persisted to AOF as absolute PXAT. |
| `INCR` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `DECR` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `INCRBYFLOAT` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | IEEE-754 binary64 with 15 significant digits (Redis uses long double, %.17Lg); values agree within 15 digits. |
| `MGET` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `MSET` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SETNX` | string | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `PSETEX` | string | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Relative TTL; persisted to AOF as absolute PXAT. |
| `GETSET` | string | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `GETDEL` | string | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `GETEX` | string | ext | match | redis-py, redis-cli, go-redis, ioredis | **PASS** | Supports EX/PX/EXAT/PXAT/PERSIST. |
| `APPEND` | string | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `STRLEN` | string | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `INCRBY` | string | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `DECRBY` | string | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `MSETNX` | string | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `DEL` | keyspace | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `EXISTS` | keyspace | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `TYPE` | keyspace | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SCAN` | keyspace | core | match | redis-py, go-redis, ioredis, jedis | **PASS** | Cursor is an index into the sorted live key set (stable snapshots); COUNT is exact, not a bucket hint. |
| `EXPIRE` | keyspace | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Supports NX/XX/GT/LT options; negative/zero TTL deletes the key like Redis. |
| `TTL` | keyspace | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Rounded like Redis ((ms + 500) / 1000). |
| `PERSIST` | keyspace | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `UNLINK` | keyspace | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `PTTL` | keyspace | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `PEXPIRE` | keyspace | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `EXPIREAT` | keyspace | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `PEXPIREAT` | keyspace | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `EXPIRETIME` | keyspace | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `PEXPIRETIME` | keyspace | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `KEYS` | keyspace | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `RANDOMKEY` | keyspace | ext | n/a | redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HSET` | hash | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HGET` | hash | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HDEL` | hash | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HGETALL` | hash | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HINCRBY` | hash | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HMSET` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis | **PASS** |  |
| `HINCRBYFLOAT` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | IEEE-754 binary64 with 15 significant digits (Redis uses long double). |
| `HLEN` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HEXISTS` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HKEYS` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HVALS` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HMGET` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HSETNX` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `HSCAN` | hash | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Cursor is an index into the sorted field set; COUNT is exact. |
| `LPUSH` | list | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `RPUSH` | list | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `LPOP` | list | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `RPOP` | list | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `LRANGE` | list | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `LLEN` | list | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `LINDEX` | list | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `LSET` | list | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `LTRIM` | list | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `LREM` | list | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SADD` | set | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SREM` | set | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SMEMBERS` | set | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SISMEMBER` | set | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SCARD` | set | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SMISMEMBER` | set | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SPOP` | set | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SRANDMEMBER` | set | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SUNION` | set | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SINTER` | set | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SDIFF` | set | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SSCAN` | set | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Cursor is an index into the sorted member set; COUNT is exact. |
| `ZADD` | zset | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZRANGE` | zset | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Supports BYRANGE/BYSCORE/BYLEX/REV/LIMIT/WITHSCORES; WITHSCORES returns nested [member, score] pairs in RESP3 (flat in RESP2), like Redis 7. |
| `ZRANGEBYSCORE` | zset | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Supports -inf/+inf and exclusive '(' bounds; WITHSCORES/LIMIT supported. |
| `ZINCRBY` | zset | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZSCORE` | zset | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZCARD` | zset | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZREVRANGE` | zset | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZREM` | zset | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZCOUNT` | zset | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZRANK` | zset | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZREVRANK` | zset | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZMSCORE` | zset | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ZSCAN` | zset | ext | match | redis-py, go-redis, ioredis, jedis | **PASS** | Cursor is an index into the sorted member set; COUNT is exact. |
| `XADD` | stream | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | MAXLEN/MINID trimming is exact ('~' accepted as '='); NOMKSTREAM supported. |
| `XRANGE` | stream | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `XREAD` | stream | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | BLOCK polls the store every 2 ms (no dedicated blocking waiter); '$' resolves to the last id at call time. RESP3 reply is a map, RESP2 an array of [key, entries] pairs like Redis 7. |
| `XLEN` | stream | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SUBSCRIBE` | pubsub | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `PUBLISH` | pubsub | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `PSUBSCRIBE` | pubsub | core | match | redis-py, redis-cli, go-redis, ioredis | **PASS** |  |
| `UNSUBSCRIBE` | pubsub | ext | match | redis-py | **PASS** |  |
| `PUNSUBSCRIBE` | pubsub | ext | match | redis-py | **PASS** |  |
| `PUBSUB` | pubsub | ext | match | redis-py, redis-cli, go-redis, ioredis | **PASS** | CHANNELS, NUMSUB, NUMPAT supported. |
| `MULTI` | transaction | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `EXEC` | transaction | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `DISCARD` | transaction | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `WATCH` | transaction | core | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `UNWATCH` | transaction | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `PFADD` | hyperloglog | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | YSBASE HLL uses its own dense 16,384 x 1-byte register encoding (`YHLL1`), not Redis `HYLL` sparse/dense bytes; estimates agree within HyperLogLog error. Redis-encoded HLL strings imported from RDB are kept opaque. |
| `PFCOUNT` | hyperloglog | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Same note as PFADD; multi-key counts merge registers. |
| `PFMERGE` | hyperloglog | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Same note as PFADD. |
| `GEOADD` | geo | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `GEOSEARCH` | geo | ext | match | redis-py, redis-cli, go-redis, ioredis | **PASS** | Scans all zset members instead of geohash neighbor cells; BYBOX uses an equirectangular bounding box around the center. Redis-compatible 52-bit scores and haversine distances. |
| `GEOPOS` | geo | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Returns the Redis-quantized cell center coordinates as decimal strings. |
| `GEODIST` | geo | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `SETBIT` | bitmap | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `GETBIT` | bitmap | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `BITCOUNT` | bitmap | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `BITOP` | bitmap | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `EVAL` | scripting | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Deterministic straight-line script of allowlisted commands (max 256 statements, no loops/branching/native code); last reply returned; no Lua. |
| `PING` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `ECHO` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `QUIT` | connection | ext | match | redis-py, go-redis, ioredis | **PASS** |  |
| `RESET` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis | **PASS** |  |
| `HELLO` | connection | ext | match | redis-py, redis-cli, go-redis, lettuce | **PASS** | Reports server=ysbase, version=7.0.0 (compatibility shim) plus ysbase_version=0.3.0-resp3; proto 2 or 3; AUTH/SETNAME options supported. |
| `AUTH` | connection | ext | match | redis-py | **PASS** | default user (nopass unless --resp-requirepass) plus optional --resp-ro-user name:pass read-only ACL user; errors: WRONGPASS / NOPERM / NOAUTH. |
| `SELECT` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Only database 0 exists (databases=1); SELECT 0 OK, others error 'DB index is out of range'. |
| `CLIENT` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | ID, SETNAME, GETNAME, SETINFO, INFO, LIST, NO-EVICT, NO-TOUCH, GETREDIR supported; KILL/PAUSE not implemented. |
| `COMMAND` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis | **PASS** | COUNT, LIST, DOCS (empty), INFO (nulls), GETKEYS (empty) supported. |
| `CONFIG` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | GET pattern and RESETSTAT only; CONFIG SET is not implemented. |
| `INFO` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** | Server/Clients/Memory/Persistence/Stats/Replication/CPU/Keyspace sections; reports redis_version:7.0.0 shim + ysbase_version. |
| `DBSIZE` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `FLUSHDB` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `FLUSHALL` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `TIME` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis, lettuce | **PASS** |  |
| `WAIT` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis | **PASS** | Always returns 0 (no replicas; replication deferred to v2.x per M3-T6 study). |
| `ACL` | connection | ext | match | redis-py, redis-cli, go-redis, ioredis, jedis | **PASS** | WHOAMI, USERS, LIST, GETUSER, CAT supported; SETUSER/DELUSER are not implemented (unknown subcommand error). |
| `SHUTDOWN` | connection | ext | match | redis-py | **PASS** | Flushes pending replies, syncs/closes the AOF and stops the server (graceful shutdown). |

## Notes

- **Semantic differences** are listed in the table above and in `docs/resp/RESP_COMPATIBILITY.md`; no command is known to return a silently wrong reply (differential suite: 0 mismatches).
- **Connection/server commands** (HELLO, AUTH, CLIENT, COMMAND, CONFIG, INFO, ACL, SELECT, QUIT, RESET, TIME, WAIT, SHUTDOWN, FLUSHDB/FLUSHALL, DBSIZE, PING, ECHO) are validated structurally rather than byte-differentially, because their replies contain server-identifying fields.
- **RESP3:** negotiated via `HELLO 3`; maps (`%`), sets (`~`), doubles (`,`), booleans (`#`), push frames (`>`) and null (`_`) are emitted; RESP2 connections receive the flat equivalents.
