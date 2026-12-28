# YSBASE — Automated Witness Quorum & Multi-Region DR Runbook (M7-T4)

- **Modules:** `src/repl/quorum.matrix` (`WitnessQuorum`, `route_read_replica`), `src/repl/failover.matrix`, `src/repl/fencing.matrix`, `src/repl/stream.matrix`
- **Verification:** `tests/test_cluster_ops.matrix` (`quorum_failover`), `docs/benchmarks/failover_gate.md` (`M5_G2_GATE_OK`)

## 1. Automated Failover Topology (3-Witness Quorum)
- **Recommended layout:** Primary in Region A (AZ-1), sync standby in Region A (AZ-2), async read replica in Region B, **3 independent witnesses** placed across 3 distinct failure domains (`AZ-1`, `AZ-2`, `AZ-3` or `Region B`).
- **Quorum rule:** `2 / 3` reachable witnesses required to advance `fencing_epoch` (`e → e + 1`) after the active leader's heartbeat lease expires (`lease_ttl_ms`). If only `1 / 3` witnesses are reachable, failover **fails closed** (`57P03: quorum_lost`) to guarantee **zero split-brain writes**.
- **Measured promotion time:** `3–4 ms` on local TCP drills (`M5_G2_GATE_OK`; target automated RTO ≤ `30 s` including lease timeout & DNS/proxy flip).

## 2. Read-Replica Routing & Lag SLOs
| Tier | Max LSN Lag | Max Time Lag | Behaviour on Lag Breach |
| :--- | ---: | ---: | :--- |
| **Strong read (Primary)** | `0` | `0 ms` | Always routed to current `fencing_epoch` leader |
| **Bounded-stale replica** | `<= 100` | `<= 500 ms` | `route_read_replica` picks lowest-lag healthy replica; returns `no_replica_within_lag_slo` if all breach |
| **Analytics / reporting** | `<= 10,000` | `<= 10,000 ms` | Isolated async replica; zero impact on primary OLTP |

## 3. Multi-Region Disaster Recovery Procedure
1. **Verify quorum & fence old primary:** Confirm `>= 2/3` witnesses agree old primary lease expired; stale writes are rejected with `57P03 FENCED`.
2. **Promote sync standby (or Region B async replica for total region loss):**
   `ysbased promote --data-dir <standby_dir> --epoch <old_epoch + 1>`
   *(For total Region A loss from async replica, declare actual lag-based RPO in the incident log.)*
3. **Update client routing / DNS** to the new primary; verify `/health` and `/metrics`.
4. **Rebuild recovered old primary as standby** (`rebuild_as_standby`) — verifies exact checksum match before re-joining read pool.
5. **Post-incident DR drill record:** Archive measured `RPO`, `RTO`, `fencing_epoch`, and `verify` output.
