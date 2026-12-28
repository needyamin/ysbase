# YSBASE M3-T6 — RESP Replication & Discovery Study (design + gap analysis)

- **Status:** study only — **no RESP/KV replication is implemented in v1.x** (`[NON-CLAIM]` any replication, Sentinel or Cluster compatibility claim).
- **Scope:** (1) primary→replica streaming for the RESP KV store, (2) Sentinel-compatible discovery, (3) Redis Cluster protocol gap analysis.
- **Implementation:** deferred to v2.x (masterplan M3-T6).
- **Related evidence:** SQL-layer replication primitives already exist in `src/repl/` (`stream.matrix`, `failover.matrix`, `fencing.matrix`, exercised by `tests/test_ha_failover.matrix`); the RESP KV store has durable AOF replay (`src/resp/aof.matrix`) and RDB/AOF import (`src/resp/rdb.matrix`, `docs/resp/RESP_IMPORT_REPORT.md`) but no network replication.

## 1. What exists today (facts, not plans)

| Capability | SQL engine | RESP KV engine | Evidence |
| :--- | :--- | :--- | :--- |
| Durable write log | SQL WAL + group commit | AOF (`--resp-aof`, `--resp-persist cache\|turbo\|strict`) | `src/storage/sql_wal.matrix`, `src/resp/aof.matrix` |
| Snapshot / import | PITR backup chain | RDB v12 + AOF import (`resp-import`) | `docs/resp/RESP_IMPORT_REPORT.md` |
| Network log shipping | `repl_primary` / `repl_standby` with fencing epochs | **none** | `src/repl/stream.matrix` |
| Automatic failover | witness lease + `promote_standby` | **none** | `src/repl/failover.matrix` |
| Discovery / routing | static addresses | **none** | — |

`[VERIFIED]` The SQL layer's fencing/epoch model and WAL shipping loop are reusable building blocks; they are **not** wired to the RESP server (`src/resp/server.matrix` is standalone, `--resp-only` or alongside pgwire).

## 2. Primary → replica streaming for KV (v2.x design)

### 2.1 Command-level replication (chosen model)

The RESP server already produces a canonical effect stream for AOF replay (`props` in `resp_exec_inner`, consumed by `resp_apply_effect`). Replication reuses that stream verbatim: every mutation appends its canonical effect commands (`SET`, `DEL`, `HSET`, `RPUSH`, `SADD`, `ZADD`, `XADD`, `PEXPIREAT`, …) to a per-server replication backlog after the local apply.

- **Replication ID + offset:** `<replid>:<offset>` where `replid` is a random 40-hex id regenerated on promotion (matching Redis's `PSYNC` contract shape).
- **Handshake:** `REPLCONF listening-port`, `REPLCONF capa eof capa psync2`, `PSYNC <replid> <offset>`. Replies: `+FULLRESYNC <replid> <offset>` followed by an RDB bulk payload (generated from the in-memory store, reusing `src/resp/rdb.matrix`), or `+CONTINUE <replid>` when the requested offset is inside the backlog window.
- **Backlog:** fixed-size ring (default 64 MiB, `--resp-repl-backlog`), byte-offset addressed; overflow forces a full resync.
- **Replica apply:** replica runs the same `resp_apply_effect` path as AOF replay, so semantics cannot drift between recovery and replication.
- **Flow control / liveness:** replica sends `REPLCONF ACK <offset>` every second and on every batch; primary tracks per-replica `ack_offset` and exposes it in `INFO replication` (`slaveN:ip=…,state=online,offset=…,lag=…`). `WAIT numreplicas timeout` becomes implementable against `ack_offset` (today `WAIT 0 0` returns 0).
- **Durability contract:** primary with `--resp-persist strict` fsyncs the AOF before acknowledging `REPLCONF ACK`-eligible offsets; replicas may run `cache` (async) or `strict` (fsync before ACK) — disclosed per deployment, mirroring the SQL layer's STRICT/TURBO/CACHE contract.
- **Read-only replica:** `REPLICAOF <host> <port>` / `SLAVEOF` sets the replica read-only; writes return `-READONLY You can't write against a read only replica.`
- **Promotion:** `REPLICAOF NO ONE` increments the fencing epoch (reuse `src/repl/fencing.matrix` lease semantics so two primaries cannot both accept writes when a witness is configured), regenerates `replid`, and starts accepting writes.

### 2.2 Non-goals for the first cut

- No diskless (socket) full sync; RDB payload goes over the replication link as a bulk transfer.
- No partial resync after a replica restart unless the replica persists its `replid:offset` alongside its AOF.
- No multi-primary / active-active conflict resolution.

## 3. Sentinel-compatible discovery (gap analysis)

Sentinel is a separate process speaking RESP2 to a monitored primary/replica set and a pub/sub control channel (`__sentinel__:hello`). YSBASE does not ship a Sentinel binary (`[NON-CLAIM]` Sentinel compatibility).

What a compatible deployment would require:

| Sentinel behaviour | Requirement on YSBASE | Status |
| :--- | :--- | :--- |
| `INFO replication` parsing | fields `role`, `master_host/port/link_status`, `slave0..N` with `ip,port,state,offset` | not implemented |
| `PING` / `PUBLISH`/`SUBSCRIBE` health probes | already implemented in RESP server | `[VERIFIED]` |
| `ROLE` command | `role`, `master`/`slave` arrays with offsets | not implemented |
| `REPLICAOF` / `SLAVEOF` reconfigure | runtime role switch + fencing epoch bump | not implemented |
| `CONFIG GET/SET` for `min-replicas-to-write`, `replica-read-only` | runtime config persistence | partially (`CONFIG GET/SET` exists; not replication keys) |
| Failover promotion via Sentinel quorum | epoch fencing (`src/repl/fencing.matrix`) + `REPLICAOF NO ONE` | SQL primitives exist; not wired to RESP |

**Design decision (v2.x):** prefer a YSBASE-native witness/quorum (the SQL layer's lease + epoch model) as the supported failover path, and treat Sentinel compatibility as an optional shim that only emits/consumes the `__sentinel__:hello` channel and the `INFO replication` / `ROLE` / `REPLICAOF` contract. A third-party Sentinel must never be able to promote two primaries: promotions always go through the epoch fence.

## 4. Redis Cluster protocol gap analysis

YSBASE has **no** cluster mode, no slot routing and no cluster bus (`[NON-CLAIM]` Redis Cluster compatibility; `CLUSTER` is an unsupported command returning a deterministic `-ERR unknown command 'CLUSTER'` — covered by the M3-G1 unsupported-command probes).

| Cluster feature | Redis 7 behaviour | YSBASE today | Gap |
| :--- | :--- | :--- | :--- |
| Hash slots | 16,384 slots; key → `CRC16(key) mod 16384`; hash tags `{...}` | none | slot map + CRC16 + hash-tag extraction in `src/resp/` |
| `CLUSTER SLOTS` / `SHARDS` / `NODES` | slot ranges + node endpoints | none | slot-map serialisation |
| `MOVED` / `ASK` redirects | `-MOVED <slot> <host>:<port>` on wrong node; `ASK` during migration | none | routing table in client-facing error path |
| Cross-slot operations | `MGET`/`MSET`/`EVAL` across slots fail with `-CROSSSLOT` | single node accepts all keys | key-slot validation per multi-key command |
| Cluster bus | binary gossip on port+10000 (`CLUSTER MEET`, `FAIL`, `PING/PONG`, epochs, config epoch) | none | full binary protocol (largest gap) |
| Replica migration / resharding | slot migration with `MIGRATE`, `RESTORE-ASKING`, import/export state | none | slot ownership transfer + key migration |
| Client cluster awareness | clients follow `MOVED`/`ASK` | none | covered once redirects exist |

**Recommended path (v2.x):** implement slot-aware routing in two steps — (1) a static slot map with `MOVED`/`CROSSSLOT` and `CLUSTER SLOTS/SHARDS/NODES` served from configuration (no gossip), enough for cluster-aware clients to route deterministically; (2) only then consider a gossip bus. Building the bus before static routing is validated would add the largest and least reversible component first.

## 5. Risks and open questions

- **AOF/backlog parity:** replication streams the canonical effect commands, so any command whose effect is not fully expressible as `resp_apply_effect` inputs (e.g. `SPOP` randomness, `XADD` auto-IDs) must be propagated as the concrete effect (already the AOF strategy). Any new command must add its effect form or be marked non-replicable.
- **Streams and blocking commands:** blocking list/stream pops are not implemented as blocking; replication is unaffected until they are.
- **Clock dependence:** TTLs are propagated as absolute `PEXPIREAT`, so replica expiry matches primary only if clocks are reasonably aligned (documented; same assumption as Redis).
- **Fencing:** promotion without a witness cannot exclude split-brain; the SQL layer's witness lease should be mandatory for automatic promotion in v2.x.

## 6. Summary of claims

- `[VERIFIED]` SQL-layer replication/fencing primitives exist in `src/repl/`; RESP KV store has AOF/RDB import but no network replication.
- `[NON-CLAIM]` No RESP replication, Sentinel or Cluster compatibility is claimed for v1.x.
- `[TARGET]` v2.x: command-stream replication with PSYNC-style handshake and backlog, witness-fenced promotion, static slot routing before any gossip bus.
