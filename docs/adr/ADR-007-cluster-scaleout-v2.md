# ADR-007 — Cluster Scale-Out Architecture (M7-T8, v2.x RFC & Prototype)

- **Status:** Accepted as v2.x RFC + local prototype (`src/cluster/router.matrix`)
- **Date:** 2026-12-28 · **Owner:** Architecture / Distributed Systems Lead

## 1. Context
Single-node YSBASE scales vertically via shard-per-core execution, `RANGE`/`HASH` partitioning, and sync/async read replicas (v1.0 path). Enterprise datasets exceeding single-node RAM/NVMe capacity need a documented, failure-domain-aware scale-out architecture for v2.x without breaking single-node simplicity.

## 2. Decision (Prototype in `src/cluster/router.matrix`)
1. **Partition Ownership Map:** Logical partitions (`0..P-1`) are assigned a `primary` node and a `replica` node placed in a **distinct failure domain (`az`)** whenever `>= 2` AZs exist (`build_partition_map`).
2. **Deterministic Rebalancing:** Adding/removing nodes runs `plan_rebalance`, emitting the minimal list of `primary_transfer` moves from `old_map` to `new_map` (executed via snapshot transfer + WAL catch-up + epoch bump).
3. **Distributed 2PC Extension:** `distributed_2pc_execute` coordinates cross-partition transactions by running `PREPARE` across every participant shard before issuing `COMMIT`. Any single `VOTE_ABORT` or error forces deterministic `ABORT` across all previously prepared shards (atomicity).
4. **Failure Domains & Quorum:** Each partition group uses a 3-witness quorum (`src/repl/quorum.matrix`) spanning independent AZs; loss of quorum fails closed (`57P03`).

## 3. Non-Goals for v1.x
- Full Raft-per-partition consensus engine, automatic online resharding over network, and distributed cost-based join pushdown are **deferred to v2.x**.
- v1.0 remains single-primary vertical scale + read replicas + declarative partitioning.
