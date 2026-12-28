# YSBASE — Online Operations, Throttling & Capacity Planning (M7-T5)

- **Modules:** `src/ops/throttle.matrix` (`IoThrottle`, `capacity_estimate`), `src/catalog/partition.matrix` (`DETACH`/`ATTACH`)
- **CLI Calculator:** `tools/ysbase_capacity_calc.py`

## 1. Online Operations Matrix

| Operation | Mechanism | Locking / Impact |
| :--- | :--- | :--- |
| **Online DDL (`ADD COLUMN`)** | Metadata update in catalog; `MODE COLUMN` marks derived segments dirty for lazy rebuild | Brief catalog mutex; zero full-table rewrite on row store |
| **Partition retention (`DETACH`/`ATTACH`)** | `ALTER TABLE ... DETACH PARTITION` unlinks partition file without row-by-row `DELETE` | Instantaneous metadata swap; zero WAL bloat |
| **Compaction throttling** | `IoThrottle(rate_bytes_per_s, burst_bytes)` token-bucket limiter | Caps background NVMe write bandwidth to protect foreground p99 |
| **Backup throttling** | Same `IoThrottle` applied to encrypted segment reads/uploads | Prevents backup window spikes from saturating disk/NIC |
| **TLS cert rotation** | Atomic PKCS#12 replace on disk; rebuilt per connection (`CertRotator`) | Zero downtime, zero restart (`SEC-TLS-ROTATE` PASS) |
| **Encryption key rotation** | `KeyRing.rotate_key()` (`v1 → v2 → vN`) with `key_version` headers | Zero downtime under write load (`group_rotation_under_load` PASS) |

## 2. Capacity-Planning Calculator

```powershell
python tools/ysbase_capacity_calc.py --hot-rows 10000000 --avg-row-bytes 256 --cold-rows 100000000 --write-qps 5000 --retention-days 30 --replicas 3
```

Formulas (matches `src/ops/throttle.matrix` `capacity_estimate`):
- `RAM (GB) ≈ (hot_rows × avg_row_bytes / 1 MiB × 1.45 + 512 MiB) / 1024`
- `Disk/node (GB) ≈ (hot_raw + cold_raw × 0.35 + wal_per_day × 2) × 1.5 / 1024`
- `Backup storage (GB) ≈ (node_disk × 0.8 + wal_per_day × retention_days) × 1.1`
