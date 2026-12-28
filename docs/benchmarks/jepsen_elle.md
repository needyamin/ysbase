# M5-T2 — Jepsen/Elle Verification (linearizability, RC/RR anomaly checks, failover topologies)

- **Date:** 2026-12-28
- **Task:** m5-t2 — "Jepsen-style verification: linearizability checks for registers/lists, snapshot-isolation and RC/RR anomaly checks (Elle-style) on single-node and on replication/failover topologies; histories archived."
- **Status:** DONE `[VERIFIED]` (evidence below)

## 1. What was delivered

| Artifact | Purpose |
| :--- | :--- |
| `src/sim/history.matrix` | History model: logical-clock events (`invoke`/`ok`/`fail` with `op`, `proc`, `f`, `value`/`result`, `seq`), transaction records (`tx`, `iso`, `appends`, `read`/`read1`/`read2`, `committed`, `start`, `end`), counters and int-list helpers |
| `src/sim/lin.matrix` | Linearizability checkers (Wing–Gong/Lowe-style backtracking search with real-time precedence): **register** (`write`, `read`, `cas`) and **list** (`append` at tail, `read`); `fail` ops excluded (`:fail` semantics); reports `ok`, `checked`, `nodes`, `timeout`, `linearization` |
| `src/sim/elle.matrix` | Elle-style dependency/anomaly checker for list-append transactions: infers `wr`/`rw`/`rt`/`ww` edges from every observed read version, detects `G0`, `G1a`, `G1b`, `G1c`, `G-single`, `G2-item`, `non_repeatable`; reports `ok` (core), `si_ok` (snapshot isolation), `serializable_ok` |
| `src/sim/jepsen.matrix` | Deterministic workloads + dispatcher: `reg_single` (durable `StorageEngine` write/read, optional restart), `reg_cas` (MVCC shard write/read/cas), `list_single` (2-shard 2PC list), `elle_single` (RC/RR list-append txns), `reg_repl` / `list_repl` (durable primary + sync standby + witness lease with partition, fencing, promotion, continue), `elle_repl` (replicated in-memory MVCC with transaction-level sync replication and failover), plus `jp_check_history` for direct checker calls |
| `tools/reliability/jepsen_worker.matrix` | AOT runner: JSONL script (`run` workloads, `check` supplied histories), one JSON result line per command including the full history |
| `tools/reliability/jepsen_runner.py` | Evidence runner: runs the 66-history matrix twice (determinism), checks each history against its isolation contract, archives every history with sha256 under `docs/benchmarks/results/reliability/histories/`, verifies archive hashes, runs 13 negative controls; writes `m5_t2_jepsen.json`; prints `M5_T2_JEPSEN_OK` |
| `tests/test_jepsen_elle.matrix` | AOT test suite (8 groups): history model, register/list linearizability checkers (valid, stale, wrong order, CAS, fail ops, timeout), Elle checker on crafted histories (clean, G1a, G1b, G1c, G2-item, G-single, G0), single-node workloads, replicated workloads, determinism, check dispatch; prints `M5_T2_TESTS_OK` |
| `tools/gates/jepsen_gate.py` | Gate checker over the report, archived history files/hashes and the AOT suite; writes `m5_t2_gate.json`; prints `M5_T2_GATE_OK` |
| `docs/benchmarks/results/reliability/histories/` | 66 archived histories (`m5_t2_*.json`) + `index.json` |

## 2. Design

### 2.1 History model
- Every event carries a **logical sequence number** from a single counter (`hist_tick`), so real-time precedence is exact (`ret(A) < inv(B)` means A completed before B was invoked) with no wall-clock resolution ambiguity.
- Linearizability histories are lists of `invoke` / `ok` / `fail` events per operation; `fail` (e.g., `57P03` fencing refusal, conflict abort) is treated as not having taken effect and excluded from the linearization.
- Elle histories are transaction records: `tx`, `proc`, `iso`, `appends` (attempted items), `read` (last observed list), optional `read1`/`read2` (when the transaction read twice and both reads executed), `committed`, `start`, `end`.

### 2.2 Linearizability checker (`lin.matrix`)
- Backtracking search over the remaining operations: an operation may be linearized next only when no other remaining operation returned before it was invoked (minimal elements of the real-time order).
- Register state: `write(v)` sets state to `v`; `read()` requires `result == state`; `cas(old,new)` requires `result == (state == old)` and updates state to `new` only on success.
- List state: `append(x)` pushes `x` at the tail; `read()` requires the returned list to equal the current state.
- Node budget reports `timeout` separately from a genuine `ok=false` verdict.

### 2.3 Elle checker (`elle.matrix`)
- Ownership maps for committed/aborted appends; for each transaction and **each observed read version**:
  - `wr` edge T → R when R's read contains all of T's appends;
  - `rw` edge R → T when R's read contains none of T's appends;
  - `G1b` when R saw only part of T's appends;
  - `G1a` when any read observed an item appended by an aborted transaction.
- `rt` edges between committed transactions when one ended before the other started; `ww` edges (both directions) when two committed transactions appended the same item.
- Anomaly classes: `G0` (ww cycle), `G1a`, `G1b`, `G1c` (wr/ww cycle), `G-single` (rw edge closing a wr/ww/rt path), `G2-item` (cycle containing an rw edge), `non_repeatable` (committed read-twice transaction with `read1 != read2`).
- Contracts: `ok` = no G0/G1a/G1b/G1c (required for **RC** and **RR**); `si_ok` = `ok` and no G-single and no non-repeatable read (required for **RR**); `serializable_ok` = `si_ok` and no G2-item (reported, not required — write skew is allowed by snapshot isolation).

### 2.4 Workloads and topologies
All workloads run on the deterministic platform simulation backend (`sim.sim_reset(seed, ...)`) with a seeded cooperative scheduler (`sim/sched.matrix`) and per-process seeded RNG. An operation is invoked at one logical event and executes/completes at a later one, so request windows overlap while the engine executes each operation atomically at its completion point.

| Scenario | Topology | Model | Isolation | What it exercises |
| :--- | :--- | :--- | :--- | :--- |
| `reg_single` | single-node durable `StorageEngine` on virtual disk | register write/read | linearizable | WAL-backed put/get; 2 histories close+reopen the engine mid-history (WAL replay) |
| `reg_cas` | single-node MVCC `ShardedEngine` (1 shard) | register write/read/cas | linearizable | MVCC transactions, CAS read-check-write |
| `list_single` | single-node MVCC `ShardedEngine` (2 shards) | list append/read | linearizable | 2PC coordinator atomic append (element + length), consistent snapshot read |
| `elle_single` | single-node MVCC `ShardedEngine` (2 shards) | list-append transactions | RC and RR | 2PC multi-key transactions, first-committer-wins, read-twice |
| `reg_repl` | durable primary + sync standby + witness lease | register write/read | linearizable | `set_repl_hook`/`apply_replicated_wal` sync shipping, partition, `57P03` fencing, `promote_standby` epoch 2, stale-primary probe, continue on new primary |
| `list_repl` | durable primary + sync standby + witness lease | list append/read | linearizable | same failover path with multi-row append and full-list RPO comparison |
| `elle_repl` | in-memory MVCC primary + standby replica | list-append transactions | RC and RR | transaction-level synchronous replication, in-flight txns aborted at partition, refused txns during partition, promotion, fenced old-primary probe, RPO list comparison |

## 3. Results `[MEASURED]`

Run: `python tools/reliability/jepsen_runner.py` on Windows 11 (AMD64, 20 logical CPUs), 2026-12-28, 1.49 s (66 histories × 2 runs + 13 negative controls).

| Group | Histories | Result | Measured detail |
| :--- | ---: | :--- | :--- |
| `register_single` | 10 | **10/10** | 180 ok ops linearized, 235 search nodes, 0 timeouts; 2 histories include a mid-history close+reopen restart |
| `register_cas_single` | 6 | **6/6** | 108 ok ops linearized, 119 nodes; CAS true/false results checked |
| `list_single` | 8 | **8/8** | 120 ok ops linearized, 152 nodes; 2-shard 2PC appends |
| `elle_single_rc` | 8 | **8/8** | 120 txns (93 committed / 27 aborted); G0/G1a/G1b/G1c = 0; allowed at RC: G2-item 147, G-single 19, non-repeatable 16 |
| `elle_single_rr` | 8 | **8/8** | 120 txns (76 committed / 44 aborted); G0/G1a/G1b/G1c/G-single/G2-item/non-repeatable = 0 |
| `register_repl` | 8 | **8/8** | 139 ok ops linearized + 5 refused (`57P03`) fail events; 28 WAL records shipped; split-brain 0; RPO lost 0; RTO 30–34 ms (virtual clock) |
| `list_repl` | 6 | **6/6** | 82 ok ops linearized + 8 refused; 28 WAL records shipped; every acked append present in order on promoted primary; split-brain 0; RPO lost 0; RTO 26–50 ms |
| `elle_repl_rc` | 6 | **6/6** | 72 txns (51 committed / 21 aborted, 10 failover-aborted, 18 refused); G0/G1a/G1b/G1c = 0; G2-item 56, G-single 7, non-repeatable 7; RPO lost 0; split-brain 0 |
| `elle_repl_rr` | 6 | **6/6** | 72 txns (40 committed / 32 aborted, 12 failover-aborted, 18 refused); all anomaly classes 0; RPO lost 0; split-brain 0 |

Summary (`docs/benchmarks/results/reliability/m5_t2_jepsen.json`, `[VERIFIED]`):

- **Histories:** 66/66 pass their contract (38 linearizability: register/list; 28 Elle: RC/RR), groups 9/9.
- **Determinism:** 66/66 duplicate re-runs produce byte-identical histories and identical result metadata.
- **Archives:** 66/66 history files under `docs/benchmarks/results/reliability/histories/` verify against their sha256 (`history_sha256` matches canonical history hash and `index.json`); 612 KiB total.
- **Failover aggregates (26 replicated histories):** `split_brain_writes = 0`, `rpo_lost = 0`, fencing holds in all histories (`fenced_after_promote_all = true`, `fenced_old_primary_probe = true`), promotion epoch 2 in all (`new_epoch_all_2 = true`), 49 refused operations, 22 in-flight transactions aborted at partition, 86 WAL transactions/records shipped, 0 buffered, `rto_ms` 26–50 ms (virtual clock, `promote_standby`).
- **Negative controls (13/13):** stale read, impossible CAS, corrupted real register read, wrong list order, missing list item, phantom item in a real list read, injected `G1a` aborted read, injected non-repeatable read, synthetic `G2-item` write skew (classified as `si_ok` but not serializable), synthetic `G-single`, synthetic `G1c`, and an unmodified real RR history accepted as `si_ok`. One informational control (flipped CAS result) is also rejected (`ok=false`).
- **Gate:** `python tools/gates/jepsen_gate.py` → `M5_T2_GATE_OK` (report criteria, archived-history hash verification, AOT suite `M5_T2_TESTS_OK`).
- **Static gate:** `python tools/static_gate.py` → `gate=PASS`, 0 blocking diagnostics, max complexity 199.
- **CI gate:** `python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/2026-12-28-m5-t2` → **9/9 PASS** — 32/32 AOT suites (including `tests/test_jepsen_elle.matrix`), static gate PASS (max complexity 199, 0 blocking), coverage 32/32 suites src 63.13% / core 80.17% (storage 70.86%, txn 71.52%, sql 83.78%, crypto 87.92%, repl 81.35%, backup 93.86%), sql_corpus PASS (459 cases: 457 pass / 2 known diffs / 0 fail), fuzz smoke + harness smoke PASS, 7/7 driver checks PASS.

## 4. Defects found and fixed during M5-T2 `[VERIFIED]`

No YSBASE storage/MVCC/replication defect was exposed by the M5-T2 histories: no lost update, dirty read, aborted read, fractured read, read-skew or stale read appeared; every acked write/list item was present on the promoted primary; no split-brain write was accepted. The defects found and fixed were in the newly written checker and history-recording code while bringing the suite up:

1. **Elle dependency inference used only the last read.** `elle_dep_edges` built `wr`/`rw` edges from `tx.read` alone, so a read-twice transaction that first missed and later observed another transaction's append produced no `rw` edge from `read1` and the resulting `G-single`/non-repeatable read went undetected. Fixed: edges are now inferred from every observed read version (`read1`, `read2`).
2. **`ww` edges were ordered by completion, so `G0` could never fire.** Two committed transactions appending the same item produced a single acyclic edge; the observed list cannot order duplicate writes, so both directions are now added and a duplicate committed append forms a `ww` cycle (`G0`).
3. **Aborted transactions polluted the anomaly graph.** `non_repeatable` was computed for aborted transactions too, and dependency edges were generated from aborted readers. During failover a transaction aborted before its second read was recorded with a placeholder `read2 = []`, producing false `non_repeatable`/`G-single` verdicts on RR replicated histories. Fixed: `non_repeatable` and `wr`/`rw` edges are restricted to committed readers, and the workload records `read1`/`read2` only when the second read actually executed (`did_read2`).
4. **`si_ok` ignored non-repeatable reads.** `si_ok` was `core_ok and g_single == 0`; a committed transaction that observed two different lists without forming a cycle was still reported as `si_ok`. Fixed: `si_ok` now also requires `non_repeatable == 0`.
5. Draft checker module `history.matrix` had a `:` in a map literal (`"txs": []`); fixed to `"txs", []` before first compile.

## 5. Limits / non-claims `[NON-CLAIM]`

- Concurrency is modeled by a **seeded cooperative scheduler** with overlapping request windows and atomic operation execution at completion, not by OS threads or a real network; histories are deterministic and replayable, and the suite is not a race detector for unsynchronized shared memory.
- These are independent in-repo implementations of linearizability search and Elle-style dependency analysis; this is **not** the Jepsen or Elle tool, and no Jepsen/Elle certification is claimed.
- The replicated `elle_repl` topology uses an in-memory MVCC primary with transaction-level synchronous replication to a standby engine and a modeled fence flag; the durable `reg_repl`/`list_repl` topologies use the real `StorageEngine` WAL shipping, witness lease, fencing epoch and `promote_standby` path. Neither is a multi-node cluster.
- `rto_ms` (26–50 ms) is the virtual-clock duration of `promote_standby` under the deterministic simulator, not a real-world automated failover RTO; the M5-G2 failover drill (RPO 0, automated RTO ≤ 30 s, operator-assisted ≤ 5 min, zero split-brain writes) is not claimed as met by this task.
- `G2-item`/`G-single`/non-repeatable classes under RC are legitimate READ COMMITTED anomalies (allowed by the contract), not engine defects; `G2-item` write skew is allowed under RR/snapshot isolation and is reported via `serializable_ok=false` without failing the RR contract.
- Elle checking uses the list-append model with unique items per transaction; SQL-level range-scan/ predicate anomaly checking is not claimed.
- No 24 h fuzz, 30-day soak or certification claim (m5-t4, m5-t5, M5-G1).

## 6. Reproduce

```bash
python tools/reliability/jepsen_runner.py            # -> M5_T2_JEPSEN_OK, writes docs/benchmarks/results/reliability/m5_t2_jepsen.json + histories/
python tools/gates/jepsen_gate.py           # -> M5_T2_GATE_OK
spid3r build tests/test_jepsen_elle.matrix --release -o build/ci/test_jepsen_elle.exe
build/ci/test_jepsen_elle.exe              # -> M5_T2_TESTS_OK
python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/2026-12-28-m5-t2
```
