# YSBASE — Quarterly Backup, Restore & PITR Game Day Report (M5-T7)

- **Date:** 2026-12-28 (Q4 2026 drill)
- **Task:** m5-t7 — "Quarterly backup/restore/PITR game days with measured RPO/RTO, corrupted-backup detection, receiver refusal tests, and a published post-drill report."
- **Status:** **PASS** `[VERIFIED]` — 5/5 restore drills PASS (`RPO = 0`, max CLI `RTO = 68.43 ms`), 9/9 corrupted-backup/source checks caught fail-closed, 13/13 live append-only receiver checks PASS. One real binary-corruption defect caught and fixed in `src/backup/receiver.matrix`.
- **Evidence:** [`docs/benchmarks/results/reliability/m5_t7_gameday.json`](../benchmarks/results/reliability/m5_t7_gameday.json) · [`docs/benchmarks/results/reliability/m5_t7_gate.json`](../benchmarks/results/reliability/m5_t7_gate.json)
- **Binary:** `build/ysbased.exe` (SHA-256 `338af132af3cb6d736b7a4fd6783e909630c9893aaed3860945d5438deb04d10`)
- **Host:** Windows 11 (`10.0.26300-SP0`), AMD64, 20 logical CPUs, Python `3.15.0`

## 1. Real Defect Found & Fixed by This Game Day

| Defect | Root cause | Fix | Verification |
| :--- | :--- | :--- | :--- |
| **Binary ciphertext corruption on remote append-only receiver** | `src/backup/receiver.matrix` read `req["body"]` (lossy UTF-8 decoded string in Spid3r's HTTP server), silently corrupting non-UTF-8 AES-256-GCM ciphertext bytes during `POST /v1/archive/backup/*`. Prior tests only uploaded ASCII dummy bytes (`"ENCRYPTED_SEG_V1"`), so the bug stayed hidden until this drill uploaded real `MANIFEST.enc` and `seg_*.seg.enc` files. | Prefer `req["body_bytes"]` (exact `Value::Bytes` raw payload) when present in `src/backup/receiver.matrix`. | Re-built `build/ysbased.exe`; uploaded real encrypted `MANIFEST.enc` and `seg_*.seg.enc` to live `ysbased.exe receive` — both server-echoed SHA-256 and on-disk SHA-256 match 100%, and `409 Conflict` preserves exact original bytes. |

## 2. Backup Performance & Format Metadata

| Artifact | Duration (ms) | Format / Details |
| :--- | ---: | :--- |
| Full encrypted backup (`gd_full_1`, 50 rows) | `266.17` | `backup_format_version=2`, `data_format=2`, `3` encrypted files |
| Incremental encrypted backup (`gd_inc_1`, +30 rows) | `21.74` | `new_segs_copied=1`, `3` encrypted files |
| Archived WAL batches | — | `wal_arch_1.enc` (10 rows at `t1=1766910000000`), `wal_arch_2.enc` (10 rows at `t2=1766910060000`) |

## 3. Measured Restore & PITR Drills (RPO / RTO)

| Drill | Target | Expected Rows | Restored Rows | Checksum Match | RPO (lost rows) | Measured RTO | Result |
| :--- | :--- | ---: | ---: | :---: | ---: | ---: | :---: |
| `cli_restore_base_inc` | Incremental base (`gd_inc_1`) | 80 | 80 | YES | **0** | `31.46 ms` (wall) | **PASS** |
| `cli_pitr_latest` | Full + inc + all archived WAL | 100 | 100 | YES | **0** | `68.43 ms` (wall) | **PASS** |
| `cli_pitr_to_lsn` | `--to-lsn 269` (mid-history) | 90 | 90 | YES | **0** | `57.52 ms` (wall) | **PASS** |
| `cli_pitr_to_time` | `--to-time 1766910000000` | 90 | 90 | YES | **0** | `52.34 ms` (wall) | **PASS** |
| `engine_pitr_latest` | In-process engine replay (20 recs) | 100 | 100 | YES | **0** | `51 ms` (engine) | **PASS** |

*Note: Measured RTO reflects small drill datasets (~100 rows) on local NVMe; production RTO scales with segment count, network bandwidth, and disk throughput. Re-measure each quarter against a production-sized snapshot.*

## 4. Corrupted-Backup & Source Refusal Detection (9 / 9 Caught)

| Case | Outcome | Error Returned |
| :--- | :---: | :--- |
| `bitflip_manifest_enc` | **CAUGHT** | `backup SHA-256 mismatch (tampered): MANIFEST.enc` |
| `bitflip_segment_enc` | **CAUGHT** | `backup SHA-256 mismatch (tampered): seg_1.seg.enc` |
| `bitflip_wal_archive` | **CAUGHT** | `archived WAL SHA-256 mismatch: wal_arch_1.enc` |
| `truncated_wal_archive` | **CAUGHT** | `archived WAL SHA-256 mismatch: wal_arch_1.enc` |
| `wrong_decryption_key` | **CAUGHT** | `backup decrypt failed for 'MANIFEST.enc': AES-256-GCM authentication failed (tampered ciphertext or wrong AAD)` |
| `tampered_manifest_sha256` | **CAUGHT** | `backup SHA-256 mismatch (tampered): MANIFEST.enc` |
| `deleted_segment_enc` | **CAUGHT** | `missing backup file: seg_1.seg.enc` |
| `retired_key_version` | **CAUGHT** | `backup decrypt failed for 'MANIFEST.enc': missing decryption key version 1` |
| `corrupt_source_cli_backup` | **CAUGHT** | `ysbased backup: backup refused: source data_dir corrupt (manifest_error: manifest_corrupt)` |

*(Note: during drill bring-up, flipping only the last byte of `MANIFEST` damaged inactive slot 1 while dual-slot fallback validly loaded slot 0; the test now damages both slots `[4095]` and `[8191]` to test an unrecoverable source directory.)*

## 5. Live Append-Only Receiver Refusal Matrix (13 / 13 PASS)

Tested against live `build/ysbased.exe receive` over loopback TCP:

| Test Case | HTTP / Exit Status | Result |
| :--- | ---: | :---: |
| Non-loopback bind (`0.0.0.0:18091`) without `--tls-cert` | exit `2` | **PASS** |
| `GET /health` | `200` | **PASS** |
| `POST` with missing Bearer token | `401` | **PASS** |
| `POST` with wrong Bearer token | `401` | **PASS** |
| `POST` real encrypted `MANIFEST.enc` (SHA-256 verified) | `201` | **PASS** |
| `POST` real encrypted `seg_*.seg.enc` (SHA-256 verified) | `201` | **PASS** |
| `POST` audit segment `audit_gd_1.jsonl` | `201` | **PASS** |
| Overwrite `POST` on existing `MANIFEST.enc` (bytes untouched) | `409` | **PASS** |
| `GET /v1/archive/backup/MANIFEST.enc` | `403` | **PASS** |
| `PUT /v1/archive/backup/MANIFEST.enc` | `403` | **PASS** |
| `DELETE /v1/archive/backup/MANIFEST.enc` | `403` | **PASS** |
| Encoded traversal `..%2Fescape.enc` | `400` | **PASS** |
| Nested path `sub/escape.enc` | `400` | **PASS** |

## 6. Automated Test Suite (`tests/test_backup_dr_gameday.matrix`) & Final CI

6 groups exercised in AOT (`M5_T7_TESTS_OK`): `format2_metadata`, `full_inc_archive`, `pitr_cutoffs`, `pitr_no_archive`, `corruption_detection` (all 8 modes), and `key_rotation` (`v1` full + rotated `v2` incremental restores cleanly with `{v1, v2}`, fails closed once `v1` is retired).

Final CI run: [`docs/benchmarks/ci/2026-12-28-m5-final/ci_gate_report.md`](../benchmarks/ci/2026-12-28-m5-final/ci_gate_report.md) — **10 / 10 PASS** (`platform_boundary` 155 files / 0 violations, `engine_build`, `aot_tests` **37/37**, `fuzz_smoke`, `fuzz_m5` `M5_T5_SMOKE_PASS`, `harness_smoke`, `static_gate` `blocking=0`, `coverage` 37/37 `src 65.35% / core 81.26%`, `sql_corpus` 459/457/2/0 declared 100.00%, `driver_matrix` 7/7).

## 7. Quarterly Game Day Runbook & Schedule

Run once per calendar quarter (and after any change to `src/backup/`, `src/crypto/`, or `src/storage/`):

```powershell
# Full live Game Day drill (CLI backup/restore/PITR + corruption + live receiver)
python tools/reliability/gameday_runner.py

# Verify AOT suite + evidence JSON + report presence
python tools/gates/gameday_gate.py
```

### Quarterly Schedule
| Quarter | Target Window | Required Additional Production Checks |
| :--- | :--- | :--- |
| Q1 / Q2 / Q3 / Q4 | Last week of quarter | Re-run drill against a production-sized snapshot; verify off-host KMS/backup key escrow; confirm retention purge never deletes active full base backup chains; archive JSON report in release/audit folder. |

## 8. Claim Labels & Limitations

- `[VERIFIED]` CLI full/incremental backup, PITR `--to-lsn`/`--to-time`/latest, 9/9 corruption/source refusals, 13/13 live receiver refusal tests, and key-rotation backup/restore on this host.
- `[NON-CLAIM]` Local loopback drill does not replace off-host regional failover or production-scale TB restore throughput measurements; those belong to deployment-specific DR exercises.
- `[NON-CLAIM]` No ISO 22301 certification is claimed.

## 9. Sign-off

- **Drill executor:** Automated harness `tools/reliability/gameday_runner.py` (`2026-12-28T16:13:50Z`)
- **Gate verdict:** `M5_T7_GATE_OK` (verified by `tools/gates/gameday_gate.py`)
- **Owner / On-call review:** ______________________ (Date: ____________)
