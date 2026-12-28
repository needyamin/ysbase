# M5-G2 — Jepsen/Elle Histories & Failover Drill Gate Report

- **Date:** 2026-12-28
- **Gate:** **M5-G2** — "Jepsen/Elle reports pass 100% of checked histories; failover drill shows RPO 0, automated RTO ≤ 30 s (operator-assisted ≤ 5 min), zero split-brain writes."
- **Verdict:** **`M5_G2_GATE_OK`** `[VERIFIED]`
- **Evidence:** [`docs/benchmarks/results/reliability/m5_g2_gate.json`](results/reliability/m5_g2_gate.json) · [`m5_t2_jepsen.json`](results/reliability/m5_t2_jepsen.json) · [`m5_t3_chaos.json`](results/reliability/m5_t3_chaos.json) · [`histories/index.json`](results/reliability/histories/index.json)

## 1. Gate Check Results

| Check | Result | Measured Evidence |
| :--- | :---: | :--- |
| `jepsen_elle_histories` | **PASS** | `66 / 66` histories (`38` linearizability, `28` Elle), `9 / 9` groups, `13 / 13` negative controls, `26` replicated failover histories: **`split_brain_writes = 0`**, **`rpo_lost = 0`**, fencing held in all, epoch 2 in all, sim RTO `26..50 ms` |
| `archived_histories_sha256` | **PASS** | `66 / 66` archived history JSON files re-hashed against `histories/index.json` (`bad = 0`) |
| `chaos_tcp_failover` | **PASS** | Real-TCP network partition drill (`m5_t3_chaos.json`): `mode=operator_assisted`, **`rpo_lost = 0`**, **`split_brain_writes = 0`**, `new_epoch = 2`, `57P03` fencing enforced, **`rto_ms = 4 ms`** (limit ≤ `300,000 ms`), `verify_ok = true` |
| `live_ha_failover_drill` | **PASS** | Fresh execution of `tests/test_ha_failover.matrix` (Primary + Sync Standby + Async Replica over live TCP): **`rto_ms = 3 ms`** (≤ `300,000 ms` operator-assisted limit **and** ≤ `30,000 ms`), RPO 0, `57P03` fencing, rebuild-as-standby exact checksum match |

## 2. Failover Mode Disclosure

YSBASE intentionally implements **explicit operator-assisted promotion** (`src/repl/failover.matrix`: *"Never performs silent auto-failover; verifies data integrity before promotion"*). Automated silent election is not enabled; accordingly, the operator-assisted RTO gate (≤ 5 min / `300,000 ms`) applies. In both real-TCP drills the promotion path itself measured **`3–4 ms`** (well inside both the 5-minute operator budget and the 30-second threshold).

## 3. Anomaly & Consistency Summary

- **Linearizability:** `38 / 38` histories pass (single-node register + restart, CAS, 2PC list, replicated register + list failover).
- **Elle-style transactional isolation:** `28 / 28` histories pass — `RC` core anomalies (`G0`, `G1a`, `G1b`, `G1c`) = `0`; `RR` all anomaly classes (`G0`, `G1a`, `G1b`, `G1c`, `G-single`, `G2-item`, `non-repeatable`) = `0`.
- **Negative controls:** `13 / 13` synthetic/corrupted histories rejected/classified as expected.

## 4. How to Re-run

```powershell
python tools/gates/failover_gate.py
```
