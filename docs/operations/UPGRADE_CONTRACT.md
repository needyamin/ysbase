# YSBASE — On-Disk Format Versioning and Upgrade Contract (M5-T6)

Status: **active** (introduced with data format 2; prior release: tag `v0.1.0-baseline`, commit `2b4303f97605e966d697a57a036272b302d6539d`, data format 1).
Evidence: `docs/benchmarks/format_upgrade.md`, `docs/benchmarks/results/reliability/m5_t6_upgrade.json`, `docs/benchmarks/results/reliability/m5_t6_gate.json`.

This document is the contract for every persistent artifact YSBASE writes to a data directory, backup or archive. It states what a reader of this release accepts, what it refuses, how a data directory is upgraded from a prior release in place, how the upgrade is rolled back, and how a rolling upgrade of a primary/standby pair is performed.

## 1. Principles

- **Fail closed.** A reader that does not fully understand an artifact refuses it with a specific `format_*` error; it never guesses, skips a record or partially interprets a newer layout.
- **One root of truth per data directory.** `MANIFEST` carries the data-directory format version (`data_format`) and feature bits. Segments, WAL files and `sql.wal` are versioned by their own magic + version fields and are referenced by the manifest.
- **Additive within a major format.** New optional fields go into reserved areas or new JSON keys; existing offsets and record layouts never change inside data format 2.
- **Explicit upgrade.** A format-1 data directory is readable by `ysbased verify`/`format` (read-only) but is **not** opened read-write until `ysbased upgrade` has converted it. This makes the upgrade a deliberate, logged operation with a rollback snapshot.
- **Prior-release binaries refuse format 2.** After the upgrade both MANIFEST slots are format 2, so a v0.1.0 binary sees no decodable slot (`manifest_corrupt`) and cannot write to the directory.

## 2. Format registry

| Artifact | Magic | Prior release (format 1) | Current (format 2) | Reader rule |
| :--- | :--- | :--- | :--- | :--- |
| `manifest` (`<dir>/MANIFEST`, 2 × 4,096 B slots) | `YSMF` (`0x59534D46`) | slot version 1, `active_seg_ids[≤500]` | slot version 2, `active_seg_ids[≤480]` + 96-byte `YSFX` extension block | accept manifest versions **1..2**; `>2` → `format_newer_than_supported`; `<1` → `format_too_old`; unknown **required** feature bit → `format_unsupported_feature`; unknown **optional** bits ignored |
| `segment` (`seg_<id>.seg`, 16 KiB pages) | `YSSG` footer, `YSPG` raw page, `YSPC` deflate page | version 1 | version 1 (unchanged) | accept version 1; unknown page flag → `page_unknown_flag`; unknown footer version → `segment_bad_version` |
| `wal_record` (`wal_<seq>.wal`) | `YSWL` (`0x5953574C`) per record | layout v1 (implicit: 28-byte header + payload + CRC32C) | **frozen** at layout v1 | layout changes require a **new magic**; an unknown magic is a corrupt record (`wal_bad_magic`), never skipped |
| `sql_wal_record` (`sql.wal`) | `YSSQ` (`0x59535351`) per record | layout v1 (implicit: 16-byte header + SQL + CRC32C) | **frozen** at layout v1 | same rule as WAL records; sql.wal-only data directories need no upgrade |
| `backup_manifest` (`backup_manifest.json`) | JSON | no version key (implies 1) | `backup_format_version: 2`, `data_format`, `required_features`, `engine_version` | missing key → 1; accept `1..2`; `>2` → `format_newer_than_supported` |
| PITR archive (`archive_index.jsonl`, `wal_arch_<n>.enc`) | JSONL + AES-256-GCM frames | unchanged | unchanged | no format change in data format 2 |

The same registry is exposed by the engine as `fmt_registry()` (`src/storage/format.matrix`) and printed by `ysbased format <data_dir>`.

## 3. MANIFEST slot layout

Offsets `0..56` and the slot CRC at `4092` are identical in v1 and v2:

| Offset | Size | Field |
| ---: | ---: | :--- |
| 0 | 4 | magic `YSMF` |
| 4 | 4 | manifest version (1 or 2) |
| 8 | 8 | generation (i64, slot = generation & 1) |
| 16 | 8 | checkpoint_lsn |
| 24 | 8 | fencing_epoch |
| 32 | 8 | commit_seq |
| 40 | 8 | wal_seq |
| 48 | 4 | active segment count |
| 52 | 4 | next_seg_id |
| 56 | 8 × count | active segment ids (v1 ≤ 500, v2 ≤ 480) |
| 3,896 | 96 | **v2 only**: `YSFX` extension block |
| 3,992 | 100 | v2 reserved: zero on write, ignored on read (additive optional area) |
| 4,092 | 4 | CRC32C over `[0..4092)` |

`YSFX` extension block (little-endian): `ext_magic` u32 (`0x58465359`), `ext_version` u32 (1), `data_format` u32 (2), `min_reader_format` u32, `required_features` u64, `optional_features` u64, `upgraded_from` u32 (0 fresh, 1 upgraded), `flags` u32 (0), `upgraded_at_ms` i64, `upgrade_id` 16 ASCII bytes, `created_by` 32 ASCII bytes.

Decode order is **magic → CRC → version → layout**, so random corruption reports `manifest_crc_mismatch`/`manifest_corrupt`, while a well-formed slot from a newer release reports the precise `format_*` error. If both slots are invalid, `manifest_load` surfaces a `format_*` error when either slot had one, otherwise `manifest_corrupt`.

## 4. Forward-compatibility rules

1. **R1 — magic + version first.** Every persistent artifact starts with a magic and (where a header exists) an explicit version; WAL/SQL-WAL records have a magic and a frozen layout (a layout change requires a new magic).
2. **R2 — reader window.** Readers accept versions in `[min_readable, current]`. Versions above current fail closed with `format_newer_than_supported`; versions below the minimum fail closed with `format_too_old`.
3. **R3 — required vs optional features.** `required_features` bits must be understood by the reader; an unknown required bit fails closed with `format_unsupported_feature`. `optional_features` bits are informational and unknown optional bits are ignored.
4. **R4 — additive extension only.** Inside manifest version 2, new data goes into the reserved area `[3992..4092)` (zero-filled by v2 writers, ignored by v2 readers) and new manifest fields are appended only in a new manifest version. Existing offsets never move within a major version.
5. **R5 — records are never skipped.** An unknown WAL/SQL-WAL record magic or an unknown record type is an error, not a skip: replay is fail-closed.
6. **R6 — unknown flags fail closed.** Unknown segment page flags, unknown compression headers and bogus row counts are rejected before any buffer is read (`page_unknown_flag`, `page_bad_comp_header`, `page_bad_row_count`).
7. **R7 — additive JSON.** Backup manifests only gain keys; readers default a missing `backup_format_version` to 1.
8. **R8 — downgrade guard.** Once a data directory is at data format 2 (both MANIFEST slots v2), prior-release binaries refuse it. There is no in-place downgrade; the only supported downgrade path is restoring the recorded rollback snapshot (§6).
9. **R9 — mixed-version replication.** WAL record layout and the replication protocol are unchanged in data format 2, so a format-1 primary can stream to a format-2 standby and a format-2 primary can stream to a format-1 standby (verified with real binaries in §9).

## 5. Upgrade procedure (single node, data format 1 → 2)

```
ysbased format  <data_dir>                         # read-only: format_version 1, status upgrade_available
ysbased verify  <data_dir>                         # read-only: result OK, WARN format_1_upgrade_available
ysbased upgrade --data-dir <dir> [--rollback-dir <dir>] [--dry-run]
ysbased verify  <data_dir>                         # result OK, format_version 2, upgraded_from=1, upgrade_id
```

`ysbased upgrade` performs, in order:

1. **Pre-flight.** Loads the manifest, refuses `format_newer_than_supported`/`format_unsupported_feature`, and runs the full `verify_data_dir` scan (MANIFEST, every segment page CRC, Bloom, every WAL record). A corrupt directory is never upgraded (`upgrade refused: data dir failed verification`). `--dry-run` stops here and prints the generations that would be written.
2. **Rollback snapshot.** Unless `--rollback-dir ""` (used by restore, where the backup is the rollback source), every regular file in the data directory is copied to the rollback directory (default `<data_dir>_rollback_fmt1`, must be empty) and hashed; `ROLLBACK.json` is written atomically and `dir_fsync`ed.
3. **MANIFEST rewrite.** The state is written as manifest v2 at generation `g+1` (alternate slot — the old v1 slot is still valid, so a crash here leaves a readable directory) and then at `g+2` (overwrites the old active v1 slot). After this both slots are v2 and prior-release binaries refuse the directory. If a crash happened between the two writes, a later `ysbased upgrade` finishes the second slot (`result: finished_incomplete_upgrade`).
4. **Upgrade record.** `<data_dir>/UPGRADE.json` (schema `ysbase.upgrade_record/1`) records `upgrade_id`, `from_format`/`to_format`, manifest generations, pre/post state, rollback directory + `ROLLBACK.json` sha256, provenance and the rollback command.
5. **Post-verify.** `verify_data_dir` must pass on the upgraded directory.

`upgrade` is idempotent: on a format-2 directory it prints `result: already_current` and writes nothing.

A read-write open of a format-1 directory (`storage_engine_open`, `ysbased promote`) is refused with `format_upgrade_required:data_format=1; run 'ysbased upgrade --data-dir <dir>' before opening read-write`. `ysbased verify` and `ysbased format` remain read-only and accept format 1.

## 6. Downgrade / Rollback manifest

Two files form the rollback contract:

- **`<rollback_dir>/ROLLBACK.json`** — schema `ysbase.rollback_manifest/1`: `upgrade_id`, `from_format`, `to_format`, `engine_version`, `created_at_ms`, `source_data_dir`, `state` (pre-upgrade `generation`, `checkpoint_lsn`, `fencing_epoch`, `commit_seq`, `wal_seq`, `next_seg_id`, `active_seg_ids`, `manifest_version`, `data_format`), `files` (`name`, `size`, `sha256` for every pre-upgrade file), and `rollback_command`. This is the downgrade manifest: it is self-verifying (every file is re-hashed before use).
- **`<data_dir>/UPGRADE.json`** — schema `ysbase.upgrade_record/1`: the in-directory record of the upgrade and a pointer to the rollback manifest (`rollback_dir`, `rollback_manifest`, `rollback_manifest_sha256`), plus `pre_upgrade`/`post_upgrade` state.

Rollback:

```
ysbased rollback --data-dir <dir> --rollback-dir <dir> [--force]
```

- Re-hashes every file in `ROLLBACK.json`; a missing or modified snapshot file fails with `rollback_manifest_tampered` / `rollback_manifest_file_missing` / `rollback_manifest_size_mismatch` and nothing is written.
- Refuses with `rollback_refused_data_changed` when the data directory advanced since the upgrade: MANIFEST logical state (`commit_seq`, `checkpoint_lsn`, `wal_seq`, `fencing_epoch`, `next_seg_id`, active segments) differs from the recorded pre-upgrade state, or any non-MANIFEST snapshot file (segments, WAL, `sql.wal`) changed or disappeared. `--force` discards post-upgrade writes: `wal_*`/`seg_*` files not in the snapshot are deleted and every snapshot file is restored.
- Restores all non-MANIFEST files first, then `MANIFEST`, removes `UPGRADE.json`, `dir_fsync`s and verifies: manifest is format 1 again, `verify_data_dir` passes, the prior-release binary reads the directory again.
- A directory that is already at the snapshot format is refused with `rollback_not_upgraded`.

## 7. Rolling-upgrade procedure (primary + streaming standby)

Preconditions: replication healthy (`ReplPrimary`/`ReplStandby`, standby caught up), `ysbased verify` OK on both nodes, rollback directory free on the standby, maintenance window agreed.

1. **Upgrade the standby first.** Stop the standby process; replace the binary; `ysbased upgrade --data-dir <standby_dir>`; start the new standby. The new (format 2) standby connects to the old (format 1) primary and applies its WAL records unchanged (R9).
2. **Wait for catch-up.** Confirm the standby's applied LSN equals the primary's WAL LSN and table checksums match.
3. **Planned switchover.** Quiesce writes on the old primary, promote the standby (`ysbased promote --data-dir <standby_dir> --epoch <n+1>`; the new primary is format 2), point clients at the new primary. Promote on a format-1 directory is refused (`format_upgrade_required`), so the switchover cannot accidentally leave a format-1 node writable as a new primary.
4. **Upgrade the old primary.** Stop it; replace the binary; `ysbased upgrade --data-dir <old_primary_dir>`; start it as a standby of the new primary (`rebuild_as_standby` if it diverged — the rebuilt directory is format 2 because it is copied from the format-2 primary; rebuilding from a format-1 primary is refused).
5. **Verify.** `ysbased verify` and `ysbased format` on every node show `format_version: 2`, `status: current`.

Mixed-version matrix (all four combinations are exercised by the M5-T6 evidence):

| Primary | Standby | Result |
| :--- | :--- | :--- |
| format 1 (prior release) | format 2 (current) | streaming OK, identical row count + checksum + LSN (step 1 of the procedure) |
| format 2 (current) | format 1 (prior release) | streaming OK, identical row count + checksum + LSN (old node catching up before its own upgrade) |
| format 2 | format 2 | normal operation after the rolling upgrade |
| format 1 | format 1 | normal operation before the rolling upgrade |

**Abort / rollback during a rolling upgrade.** As long as no node has accepted post-upgrade writes, stop the upgraded node and run `ysbased rollback --data-dir <dir> --rollback-dir <dir>`; it returns to format 1 and the prior-release binary can be restarted. Once the upgraded node has accepted writes, rollback requires `--force` (discarding them) or restoring from backup. A format-2 backup cannot be restored by a prior-release binary; take a backup with the prior-release binary before the window if a restore-based fallback is required.

## 8. Backup, restore and PITR compatibility

- A backup taken by the prior-release binary has an unversioned manifest (implies `backup_format_version: 1`). `ysbased restore` with the current binary decrypts and verifies it, then upgrades the restored directory in place to data format 2 (`UPGRADE.json` provenance `restore:<backup_id>`, no extra rollback snapshot because the backup is the rollback source) before the engine opens it.
- A backup taken by the current binary records `backup_format_version: 2`, `data_format: 2`, `required_features` and `engine_version`. A prior-release `restore` refuses it (the restored format-2 MANIFEST fails its verification) — expected downgrade guard.
- Restoring a format-2 backup with the current binary needs no upgrade (already current). PITR archive frames (`wal_arch_*.enc`, `archive_index.jsonl`) are unchanged in data format 2.

## 9. SQL-WAL-only data directories

`ysbased serve --data-dir <dir>` persists DDL/DML in `<dir>/sql.wal` only (no MANIFEST). `sql.wal` record layout is frozen at v1 in data format 2, so these directories need no upgrade: `ysbased format` reports `source: sql_wal`, `format_version: 1`, `status: current`; `ysbased upgrade` reports `result: already_current` with a note. A format-2 server replays a `sql.wal` written by the prior release and the prior-release server replays records appended by the format-2 server.

## 10. Error codes

| Error (prefix) | Meaning | Required action |
| :--- | :--- | :--- |
| `format_newer_than_supported:...` | artifact version / extension version / `min_reader_format` / data format is newer than this release understands | use a newer YSBASE release; do not open read-write |
| `format_too_old:...` | artifact version below the minimum this release reads | upgrade the data with an intermediate release or restore from backup |
| `format_unsupported_feature:required=<bits>` | MANIFEST `required_features` has a bit this release does not know | use a release that knows the feature; never ignore it |
| `format_upgrade_required:data_format=1...` | read-write open / promote of a format-1 directory | run `ysbased upgrade --data-dir <dir>` |
| `format_upgrade_no_manifest:...` | `upgrade` on a sql.wal-only directory | none (already current; layout unchanged) |
| `format_rollback_dir_not_empty:...` | rollback directory already holds files | pass a new `--rollback-dir` |
| `rollback_refused_data_changed:...` | directory advanced since the upgrade | `--force` to discard post-upgrade writes, or restore from backup |
| `rollback_manifest_tampered:...` / `rollback_manifest_missing:...` | rollback snapshot failed integrity verification | do not roll back from it; use a backup |
| `manifest_corrupt` | both MANIFEST slots undecodable and neither reported a `format_*` error (e.g. a prior-release binary reading a format-2 directory, or real corruption) | for a prior-release binary: this is the downgrade guard; otherwise restore from backup |

## 11. Verification and test coverage

- `tests/test_format_upgrade.matrix` (`M5_T6_TESTS_OK`, 6 groups): registry, version/feature gates, backup manifest version; MANIFEST v1/v2 round-trip, dual-slot v1→v2, `mf_next_state`, segment caps (500 v1 / 480 v2); newer/older version refusal, unknown required/optional features, extension magic, CRC; v1 directory upgrade + data equality + rollback + idempotency + tamper + data-changed refusal + non-empty rollback dir; incomplete upgrade (crash between slot writes) finishing; sql.wal-only info, corrupt directory refusal, dry-run.
- `tools/reliability/upgrade_runner.py` (`M5_T6_UPGRADE_OK`): builds the prior-release engine from tag `v0.1.0-baseline`, creates the format-1 fixture with the prior-release binary, then exercises upgrade, downgrade guard, rollback, SQL WAL replay, combined directory, backup/restore auto-upgrade and mixed-version replication both directions with real binaries. Evidence: `docs/benchmarks/results/reliability/m5_t6_upgrade.json`.
- `tools/gates/upgrade_gate.py` (`M5_T6_GATE_OK`): AOT suite, evidence, archived fixture integrity, live upgrade/rollback re-check on the archived prior-release fixture, contract/report presence.
- The full CI gate (`tools/ci_gate.py`) builds all AOT suites including `tests/test_format_upgrade.matrix`.

## 12. Limits and non-claims

- No in-place downgrade: a format-2 directory cannot be turned back into format 1 without the rollback snapshot (or a backup); the contract's downgrade path is `ysbased rollback` from the recorded manifest.
- Rollback is exact only for the snapshot: it restores the pre-upgrade bytes; writes accepted after the upgrade are lost and require `--force`.
- The prior-release binary (`v0.1.0-baseline`) was built from the tagged source tree for verification; no claim is made about releases before that tag (none exist).
- Format 2 does not change the segment, WAL, SQL-WAL, PITR archive or replication wire layouts; it adds the MANIFEST v2 extension and the backup manifest version fields.
- Rolling upgrade is documented and its mixed-version streaming is verified at the WAL-streaming level (both directions); a full multi-node failover drill with the prior-release binary as primary is covered by the M5-T3 chaos matrix for the current release only.
