# M5-T6 — On-Disk Format Versioning and Upgrade Contract

- **Date:** 2026-12-28
- **Task:** m5-t6 — "On-disk format versioning and upgrade contract: forward-compatibility rules, rolling-upgrade procedure, downgrade/rollback manifest, upgrade test from every supported prior release."
- **Status:** DONE `[VERIFIED]` — data format 2 is implemented and enforced; the upgrade from the only supported prior release (`v0.1.0-baseline`, data format 1) is exercised end to end with the prior-release binary built from the tagged tree; rollback, downgrade guard, backup/restore auto-upgrade and mixed-version replication are verified. Gate verdict `M5_T6_GATE_OK`; CI 10/10 PASS.
- **Contract:** [docs/operations/UPGRADE_CONTRACT.md](../operations/UPGRADE_CONTRACT.md)

## 1. What was delivered

| Artifact | Purpose |
| :--- | :--- |
| `src/storage/format.matrix` | Format registry (`fmt_registry`), version gate (`fmt_check_reader`), feature gate (`fmt_check_features`), backup manifest version gate (`fmt_backup_manifest_version`), data-dir format detection (`fmt_data_dir_info`), in-place upgrade (`fmt_upgrade_data_dir`), rollback-manifest verifier (`fmt_verify_rollback_manifest`), verified rollback (`fmt_rollback_data_dir`) |
| `src/storage/manifest.matrix` | MANIFEST v2: identical v1 header offsets + 96-byte `YSFX` extension block (data_format, min_reader_format, required/optional features, upgraded_from, upgraded_at_ms, upgrade_id, created_by) + reserved additive area; v1/v2 encode/decode, `manifest_make_state_v1`, `mf_next_state` (carries format fields across generations), `manifest_load` returns slot versions and surfaces precise `format_*` errors; decode order magic → CRC → version → layout |
| `src/storage/engine.matrix` | New data dirs are written as format 2; read-write open of a format-1 dir is refused with `format_upgrade_required`; checkpoint/compact/fencing generations use `mf_next_state` |
| `src/storage/verify.matrix` | Verify report carries `format_version`, `manifest_version`, feature masks, `upgraded_from`, `upgrade_id`, `created_by`; format-1 dirs get a `format_1_upgrade_available` warning |
| `src/repl/failover.matrix` | `promote_standby` / `rebuild_as_standby` refuse format-1 dirs (`format_upgrade_required`) and use `mf_next_state` |
| `src/backup/backup.matrix` | Backup manifests record `backup_format_version: 2`, `data_format`, `required_features`, `engine_version` (additive JSON keys) |
| `src/backup/pitr.matrix` | Restore validates the backup manifest version (missing = 1) and auto-upgrades a restored format-1 base dir to format 2 before the engine opens it (provenance `restore:<backup_id>`) |
| `src/main.matrix` | New CLI commands `format`, `upgrade [--rollback-dir] [--dry-run]`, `rollback [--force]`; `verify` prints the format lines |
| `tests/test_format_upgrade.matrix` | AOT suite (6 groups): registry, manifest v1/v2, format refusal, upgrade/rollback, incomplete upgrade, sql.wal-only + corrupt dirs; prints `M5_T6_TESTS_OK` |
| `tools/reliability/upgrade_engine_tool.matrix` | Fixture/verification driver that compiles unchanged against the prior-release tree and the current tree (make/dump/open/put/promote/fmt + repl-primary/repl-standby) |
| `tools/reliability/upgrade_runner.py` | Builds the prior-release binary from tag `v0.1.0-baseline`, generates the format-1 fixture with it, runs 11 scenarios against the current binary; writes `docs/benchmarks/results/reliability/m5_t6_upgrade.json`; prints `M5_T6_UPGRADE_OK` |
| `docs/benchmarks/results/reliability/upgrade_fixture_v1/` | Archived prior-release fixture (MANIFEST v1, 2 segments, WAL, `sql.wal`, `FIXTURE.json` with sha256s) |
| `tools/gates/upgrade_gate.py` | Gate checker: AOT suite, evidence, fixture integrity, **live** upgrade/rollback re-check on the archived fixture, contract + report presence; writes `docs/benchmarks/results/reliability/m5_t6_gate.json` |
| `docs/operations/UPGRADE_CONTRACT.md` | The contract: registry, forward-compatibility rules R1–R9, MANIFEST v2 layout, upgrade procedure, rollback manifest, rolling-upgrade procedure + mixed-version matrix, backup/restore rules, error codes, limits |

## 2. Format registry (data format 2)

| Artifact | Magic | Prior release (format 1) | Current (format 2) | Reader rule |
| :--- | :--- | :--- | :--- | :--- |
| `manifest` | `YSMF` | slot v1, ≤ 500 segs | slot v2, ≤ 480 segs + `YSFX` extension | accept 1..2; `>2` `format_newer_than_supported`; unknown required feature `format_unsupported_feature`; unknown optional bits ignored |
| `segment` | `YSSG`/`YSPG`/`YSPC` | v1 | v1 (unchanged) | unknown page flag / bad comp header / bad row count fail closed |
| `wal_record` | `YSWL` | layout v1 | frozen v1 | unknown magic = corrupt record, never skipped; layout change needs a new magic |
| `sql_wal_record` | `YSSQ` | layout v1 | frozen v1 | same; sql.wal-only dirs need no upgrade |
| `backup_manifest` | JSON | unversioned (implies 1) | `backup_format_version: 2`, `data_format`, `required_features` | missing → 1; accept 1..2; `>2` refused |

### 2.1 Forward-compatibility rules (summary)

1. Every artifact starts with magic (+ version where a header exists); WAL/SQL-WAL layouts are frozen at v1 in data format 2.
2. Readers accept `[min_readable, current]`; newer → `format_newer_than_supported`, older than minimum → `format_too_old` — both fail closed.
3. `required_features` must be understood; `optional_features` may be ignored.
4. Inside manifest v2 new data only goes to the reserved area `[3992..4092)`; existing offsets never move within a major version.
5. Records/flags are never skipped: unknown WAL record magic, unknown page flag, bogus row count → error.
6. Backup manifests only gain JSON keys.
7. Once both MANIFEST slots are v2, prior-release binaries refuse the directory (downgrade guard); the only supported downgrade is restoring the rollback snapshot.
8. WAL record layout and replication protocol are unchanged, so mixed-version streaming works in both directions.

## 3. Upgrade, rollback and downgrade guard — measured `[VERIFIED]`

`tools/reliability/upgrade_runner.py` → `docs/benchmarks/results/reliability/m5_t6_upgrade.json`, 2026-12-28T15:48:12Z, **11/11 steps PASS**, verdict PASS:

- **Prior release:** tag `v0.1.0-baseline`, commit `2b4303f97605e966d697a57a036272b302d6539d`; baseline engine built from the tagged tree (`ysbased_v0.1.0_baseline.exe`, sha256 `2471bda5…15944`, `ysbased 0.1.0-phase8 (platform=host-stage1)`); fixture tool compiled against the same tree.
- **Current build:** `build/ysbased.exe` sha256 `3513e96b…903d63`.
- **Fixture (created by the prior-release binary):** 74 live rows (60 puts → checkpoint → 20 puts → delete every 10th → checkpoint), 2 segments, generation 2, table checksum `c5a60768…1c42a`; files `MANIFEST` (8,192 B, sha `0671ad22…`), `seg_1.seg` (16,542 B), `seg_2.seg` (16,574 B), `wal_3.wal` (0 B); archived under `docs/benchmarks/results/reliability/upgrade_fixture_v1/`.

| Step | Result |
| :--- | :--- |
| `baseline_build` | prior-release engine + tool built from the tag tree; both shas recorded |
| `fixture_v1` | prior-release tool creates format-1 dir (rows=74, checksum, gen=2, 2 segments); prior-release `verify` OK; `fmt` → data_format=1, manifest_version=1; archived with sha256 manifest |
| `current_reads_v1` | current `format` → format_version 1, `upgrade_available`; current `verify` → OK + `WARN format_1_upgrade_available`; read-write open refused `format_upgrade_required`; `promote` refused `format_upgrade_required` |
| `upgrade_in_place` | `ysbased upgrade` → `upgraded` 1 → 2, generation 2 → 4, upgrade_id 16 hex, rollback snapshot 4 files + `ROLLBACK.json` (sha recorded in `UPGRADE.json`), both slots v2, `verify` OK format 2 `upgraded_from=1`, rows=74 and checksum identical, `sql.wal` untouched in the combined case |
| `downgrade_guard` | prior-release `verify` on the upgraded dir → `manifest_error: manifest_corrupt`; prior-release `dump`/`fmt` → `manifest_corrupt` (both MANIFEST slots v2) |
| `idempotent_upgrade` | second `upgrade` → `already_current`, no new rollback snapshot |
| `rollback` | 5 rows written after upgrade → `rollback` refused `rollback_refused_data_changed`; `rollback --force` → `rolled_back`, `UPGRADE.json` removed; prior-release `dump` rows=74 checksum equal, prior-release `verify` OK, current `verify` format 1 |
| `sql_wal_v1_replay` | prior-release `serve` writes `sql.wal` (927 B, 5 rows after update/delete); current `format` → `source sql_wal`, format 1, `current`; `upgrade` → `already_current`; current `serve` replays 5 rows identically, appends 2 → 7 rows; prior-release `serve` replays the v2-appended `sql.wal` → 7 rows identical |
| `combined_dir` | engine fixture + `sql.wal` in one dir: upgrade → verify OK format 2, `sql.wal` sha unchanged, engine rows=74 checksum equal, `serve` rows=7; prior-release `verify` refuses; rollback → prior-release `verify` OK and `serve` rows=7 |
| `backup_restore` | prior-release backup (unversioned manifest, 4 files) → current `restore` auto-upgrades the restored dir to format 2 (`upgraded_from=1`, provenance `restore:full1`), rows=74 checksum equal; current backup manifest `backup_format_version=2`, `data_format=2`; prior-release `restore` of the format-2 backup refused (`manifest_error: manifest_corrupt`) |
| `mixed_version_repl` | real TCP streaming: prior-release primary → current standby: 40 rows, checksum `2e691334…`, applied LSN 80 = primary LSN 80; current primary → prior-release standby: 40 rows, same checksum, LSN 80 = 80 |

### 3.1 Incomplete upgrade (crash between MANIFEST slot writes)

`tests/test_format_upgrade.matrix` group `incomplete_upgrade`: a directory with a v1 slot at generation `g` and a v2 slot at `g+1` is readable as format 2; `upgrade` reports `finished_incomplete_upgrade`, rewrites the remaining v1 slot, and both slots end at v2 (`slot0_version=2`, `slot1_version=2`, generation `g+2`); a second upgrade is `already_current`. Because the first v2 write goes to the alternate slot while the old v1 slot is still valid, no crash point leaves the directory unreadable.

### 3.2 Refusals pinned by the AOT suite (`M5_T6_TESTS_OK`, 6 groups)

- newer manifest version 3 → `format_newer_than_supported:manifest_version=3`; version 0 → `format_too_old:manifest_version=0`;
- v2 with `data_format=3` / `min_reader_format=3` / `ext_version=2` → `format_newer_than_supported:…`;
- unknown required feature bit → `format_unsupported_feature:required=1`; unknown optional bits (5) accepted and reported;
- bad extension magic (valid CRC) → `manifest_bad_ext_magic`; both slots corrupt → `manifest_corrupt`; valid v2 slot next to a corrupt slot loads (dual-slot fallback);
- segment caps: v1 accepts 500, v2 accepts 480 and refuses 481 (`manifest_too_many_segments`);
- tampered rollback snapshot → `rollback_manifest_tampered`; non-empty rollback dir → `format_rollback_dir_not_empty`; corrupt v1 dir → `upgrade refused: data dir failed verification`; empty dir → `format_no_data_dir`; dry-run changes nothing.

## 4. Gate checker (`docs/benchmarks/results/reliability/m5_t6_gate.json`)

`tools/gates/upgrade_gate.py` → **`M5_T6_GATE_OK`**:

| Check | Result | Detail |
| :--- | :---: | :--- |
| `aot_test_m5_t6` | PASS | `M5_T6_TESTS_OK` (6 groups) |
| `upgrade_evidence` | PASS | 11/11 steps, baseline `v0.1.0-baseline` @ `2b4303f97605…`, baseline binary sha recorded, replication LSN/checksum consistent |
| `fixture_integrity` | PASS | 4 fixture files + `sql.wal` match size + sha256 in `FIXTURE.json` |
| `live_upgrade_recheck` | PASS | archived fixture copied, `build/ysbased.exe`: format 1 → upgrade → verify format 2 `upgraded_from=1` → rollback → verify format 1 |
| `docs_contract` | PASS | `docs/operations/UPGRADE_CONTRACT.md` + this report |

## 5. CI

CI run: [`docs/benchmarks/ci/2026-12-28-m5-t6/ci_gate_report.md`](ci/2026-12-28-m5-t6/ci_gate_report.md) — **10 / 10 PASS** (`ci-gate-20261228T154925Z`):

- `platform_boundary` PASS (154 files, 0 violations)
- `engine_build` PASS (`build/ysbased.exe`, release)
- `aot_tests` PASS (**36 / 36** AOT suites, incl. `tests/test_format_upgrade.matrix`)
- `fuzz_smoke` PASS (`PHASE7_FUZZ_OK`, 300 iterations / 2 s)
- `fuzz_m5` PASS (`M5_T5_SMOKE_PASS`, 6 targets × 60 iterations / 2 s)
- `harness_smoke` PASS (phase7 rows=7, co rows=2)
- `static_gate` PASS (`blocking=0`)
- `coverage` PASS (36/36 suites, src 65.33% / core 81.20%)
- `sql_corpus` PASS (459 cases: 457 pass, 2 known_diff, 0 fail, declared 100.00%)
- `driver_matrix` PASS (7/7 checks)

## 6. How to run

```bash
python tools/reliability/upgrade_runner.py     # rebuilds the prior-release binary from the tag, runs 11 scenarios, writes m5_t6_upgrade.json
python tools/gates/upgrade_gate.py            # M5_T6_GATE_OK
# manual:
ysbased format  <data_dir>
ysbased upgrade --data-dir <dir> [--rollback-dir <dir>] [--dry-run]
ysbased rollback --data-dir <dir> --rollback-dir <dir> [--force]
```

## 7. Claim labels

| Claim | Label |
| :--- | :--- |
| Format registry, version/feature gates, MANIFEST v2 layout, upgrade/rollback implementation | `[VERIFIED]` (AOT `tests/test_format_upgrade.matrix`, CI) |
| Upgrade from the prior release `v0.1.0-baseline` preserves rows/checksum; prior-release binary refuses the upgraded dir; rollback restores a directory the prior-release binary reads again | `[VERIFIED]` (`m5_t6_upgrade.json`, 11/11 steps, real prior-release binary built from tag `2b4303f`) |
| sql.wal-only dirs need no upgrade; prior-release `serve` replays v2-appended `sql.wal` and vice versa | `[VERIFIED]` (`sql_wal_v1_replay`) |
| Prior-release backup restores + auto-upgrades to format 2; format-2 backup refused by prior-release restore | `[VERIFIED]` (`backup_restore`) |
| Mixed-version WAL streaming works in both directions (v1 primary → v2 standby, v2 primary → v1 standby) | `[VERIFIED]` (`mixed_version_repl`, real TCP, identical rows/checksum/LSN) |
| Rolling-upgrade procedure is documented step by step with mixed-version matrix and abort/rollback rules | `[DOCUMENTED]` (`docs/operations/UPGRADE_CONTRACT.md` §7); not a full multi-node failover drill with the prior-release binary |
| Releases before `v0.1.0-baseline` | `[NON-CLAIM]` — none exist |
| Online upgrade of a single node without replication | `[NON-CLAIM]` — upgrade requires the process to be stopped (explicit `ysbased upgrade`) |
