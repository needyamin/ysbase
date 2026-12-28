# YSBASE — Object-Store Backups & Lifecycle Policy Guide (M7-T3)

- **Module:** `src/backup/objstore.matrix` (`s3`, `gcs`, `azure_blob`) + `src/backup/receiver.matrix` (hardened append-only HTTP/TLS receiver)
- **Verification:** `tests/test_cluster_ops.matrix` (`objstore_backups`), `docs/operations/BACKUP_DR_GAMEDAY_REPORT.md` (`M5_T7_GATE_OK`)

## 1. Security Model
- **Client-side AES-256-GCM encryption** occurs *before* any object leaves the database host (`pe_mod.encrypt_page`, `key_version` header, SHA-256 digest stored in `.meta.json`). Cloud IAM compromise alone cannot read plaintext backups.
- **Immutable write-only semantics (WORM):** `put_encrypted_immutable` refuses overwrites (`409`); live `ysbased receive` enforces `401` (unauth), `409` (overwrite), `403` (`GET`/`PUT`/`DELETE`), `400` (traversal), and non-loopback `--tls-cert`.

## 2. Recommended Lifecycle & Immutability Matrix

| Provider | Hot Tier | Cold / Archive Tier | Total Retention | Native Immutability Lock |
| :--- | :---: | :---: | :---: | :--- |
| **S3-compatible** (AWS S3, MinIO, R2) | `30 d` (Standard) | `90 d` (Glacier IR) | `365 d` | S3 Object Lock (`COMPLIANCE` mode) |
| **GCS** | `30 d` (Standard) | `90 d` (Coldline) | `365 d` | GCS Bucket Lock (`retentionPolicy`) |
| **Azure Blob** | `30 d` (Hot) | `90 d` (Cool/Archive) | `365 d` | Azure Immutable Storage (Locked Policy) |

## 3. Restore Drill Commands
```powershell
# Verify append-only receiver, encrypted backups, corruption refusal, and PITR:
python tools/reliability/gameday_runner.py
python tools/gates/gameday_gate.py
```

> **[NOTE]:** `src/backup/objstore.matrix` provides the verified local staging contract; live cloud HTTP SigV4/OAuth uploaders should be connected as deployment-side sidecars or `rclone`/`aws s3 cp` jobs targeting the encrypted backup directory so zero cloud SDK bloat enters Spid3r core.
