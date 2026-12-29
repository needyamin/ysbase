# YSBASE Line Coverage Report (M1)

- **Generated (UTC):** `2026-12-29T03:12:03Z`
- **Spid3r:** `1.7.5`
- **Method:** spid3r run --engine vm --coverage tests/test_*.matrix (native line coverage); per-file max across suites, aggregated per src/<module>
- **Suites:** 51 / 52 passed with coverage
- **Gate:** **FAIL** — failed suites: ['tests/test_sql_columnar.matrix']; core modules below threshold: none

## Core modules (blocking thresholds)

| Module | Files | Lines covered | Lines total | Line coverage | Threshold | Status |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| `storage` | 17 | 3,989 | 4,840 | **82.42%** (+5.79 pts) | 62% | PASS |
| `txn` | 5 | 785 | 1,014 | **77.42%** (+5.90 pts) | 62% | PASS |
| `sql` | 10 | 4,629 | 5,959 | **77.68%** (-6.02 pts) | 50% | PASS |
| `wire` | 2 | 1,310 | 3,049 | **42.96%** (-1.80 pts) | 38% | PASS |
| `crypto` | 6 | 560 | 629 | **89.03%** (+0.26 pts) | 78% | PASS |
| `repl` | 6 | 1,169 | 1,415 | **82.61%** (-0.97 pts) | 50% | PASS |
| `backup` | 5 | 752 | 808 | **93.07%** (-2.38 pts) | 85% | PASS |

- **Core modules total:** 13,194 / 17,714 lines = **74.48%**
- **All `src/` modules total:** 32,596 / 48,037 lines = **67.86%**

## All modules (informational)

| Module | Files | Covered | Total | Line coverage |
| :--- | ---: | ---: | ---: | ---: |
| `tests` | 52 | 9,780 | 9,959 | 98.20% |
| `sim` | 9 | 2,926 | 3,131 | 93.45% |
| `backup` | 5 | 752 | 808 | 93.07% |
| `audit` | 3 | 536 | 588 | 91.16% |
| `index` | 8 | 1,779 | 1,952 | 91.14% |
| `cluster` | 7 | 1,234 | 1,357 | 90.94% |
| `crypto` | 6 | 560 | 629 | 89.03% |
| `ops` | 14 | 2,533 | 2,870 | 88.26% |
| `memtier` | 3 | 365 | 440 | 82.95% |
| `repl` | 6 | 1,169 | 1,415 | 82.61% |
| `storage` | 17 | 3,989 | 4,840 | 82.42% |
| `sql` | 10 | 4,629 | 5,959 | 77.68% |
| `txn` | 5 | 785 | 1,014 | 77.42% |
| `platform` | 8 | 1,175 | 1,543 | 76.15% |
| `plan` | 3 | 897 | 1,221 | 73.46% |
| `auth` | 5 | 587 | 840 | 69.88% |
| `fastpath` | 1 | 134 | 264 | 50.76% |
| `catalog` | 2 | 1,598 | 3,245 | 49.24% |
| `exec` | 8 | 3,199 | 6,935 | 46.13% |
| `wire` | 2 | 1,310 | 3,049 | 42.96% |
| `resp` | 12 | 2,439 | 5,937 | 41.08% |
| `other` | 3 | 183 | 1,977 | 9.26% |

## Suites executed with coverage

| Suite | Result | Duration (s) | Last line |
| :--- | :---: | ---: | :--- |
| `tests/test_backup_dr_gameday.matrix` | PASS | 2.46 | `M5_T7_TESTS_OK` |
| `tests/test_backup_pitr.matrix` | PASS | 1.57 | `PHASE6_BACKUP_PITR_TESTS_OK` |
| `tests/test_chaos_faults.matrix` | PASS | 11.42 | `M5_T3_TESTS_OK` |
| `tests/test_cluster_ops.matrix` | PASS | 1.11 | `M7_OPS_TESTS_OK` |
| `tests/test_copy_recovery.matrix` | PASS | 6.59 | `COPY_RECOVERY_OK` |
| `tests/test_copy_stream.matrix` | PASS | 65.78 | `COPY_STREAM_OK` |
| `tests/test_crypto_audit.matrix` | PASS | 0.35 | `PHASE5_CRYPTO_AUDIT_TESTS_OK` |
| `tests/test_disk_storage_engine.matrix` | PASS | 19.68 | `DISK_STORAGE_ENGINE_TESTS_OK` |
| `tests/test_enterprise_security.matrix` | PASS | 0.4 | `M6_SECURITY_TESTS_OK` |
| `tests/test_format_upgrade.matrix` | PASS | 2.54 | `M5_T6_TESTS_OK` |
| `tests/test_fuzz_corpus.matrix` | PASS | 43.23 | `M5_T5_TESTS_OK` |
| `tests/test_ha_failover.matrix` | PASS | 1.49 | `PHASE6_HA_FAILOVER_TESTS_OK rto_ms=17` |
| `tests/test_jepsen_elle.matrix` | PASS | 50.12 | `M5_T2_TESTS_OK` |
| `tests/test_memtier_and_indexes.matrix` | PASS | 4.66 | `MEMTIER_AND_INDEXES_OK` |
| `tests/test_mux.matrix` | PASS | 0.56 | `MUX_TESTS_OK` |
| `tests/test_mvcc_and_shards.matrix` | PASS | 1.39 | `MVCC_AND_SHARDS_OK` |
| `tests/test_partition_ops.matrix` | PASS | 37.0 | `PHASE7_PARTITION_OPS_TESTS_OK` |
| `tests/test_pg_catalog.matrix` | PASS | 12.72 | `PG_CATALOG_TESTS_OK` |
| `tests/test_pgwire_db_driver.matrix` | PASS | 7.38 | `warning: pg_connect: sslmode='disable' with a password sends credentials in cleartext; use sslmode=require or provide ca_cert` |
| `tests/test_phase10_rollout.matrix` | PASS | 2.61 | `TEST_PHASE10_ROLLOUT_OK` |
| `tests/test_phase2_wire_and_wal.matrix` | PASS | 11.33 | `PHASE2_WIRE_AND_WAL_TESTS_OK` |
| `tests/test_phase3_cbo_sql.matrix` | PASS | 53.64 | `TEST_PHASE3_CBO_SQL_OK` |
| `tests/test_phase4_distributed.matrix` | PASS | 4.58 | `TEST_PHASE4_DISTRIBUTED_OK` |
| `tests/test_phase5_multiregion_dr.matrix` | PASS | 0.74 | `TEST_PHASE5_MULTIREGION_DR_OK` |
| `tests/test_phase6_security.matrix` | PASS | 0.32 | `TEST_PHASE6_SECURITY_OK` |
| `tests/test_phase7_nemesis.matrix` | PASS | 10.96 | `TEST_PHASE7_NEMESIS_OK` |
| `tests/test_phase8_ops_upgrades.matrix` | PASS | 4.09 | `TEST_PHASE8_OPS_UPGRADES_OK` |
| `tests/test_phase9_runtime_ecosystem.matrix` | PASS | 28.34 | `TEST_PHASE9_RUNTIME_ECOSYSTEM_OK` |
| `tests/test_platform_host.matrix` | PASS | 0.19 | `PLATFORM_HOST_TESTS_OK` |
| `tests/test_platform_parity.matrix` | PASS | 0.29 | `M8_PLATFORM_TESTS_OK` |
| `tests/test_protocol_fuzz.matrix` | PASS | 87.42 | `PHASE7_FUZZ_OK pgwire=2000 sql=2000 plan=21 wal=2000 page=2000 bloom=2000 errors_handled=1965 seeds=12` |
| `tests/test_resp_protocol.matrix` | PASS | 4.18 | `RESP_PROTOCOL_OK` |
| `tests/test_resp_server.matrix` | PASS | 10.58 | `RESP_SERVER_OK` |
| `tests/test_robin_hood.matrix` | PASS | 0.75 | `ROBIN_HOOD_TESTS_OK` |
| `tests/test_security_rls.matrix` | PASS | 17.55 | `PHASE5_SECURITY_RLS_TESTS_OK` |
| `tests/test_serial_and_multidb.matrix` | PASS | 27.54 | `SERIAL_AND_MULTIDB_ALL_OK` |
| `tests/test_sim_deterministic.matrix` | PASS | 92.21 | `M5_T1_TESTS_OK` |
| `tests/test_soak_stability.matrix` | PASS | 60.21 | `M5_T4_TESTS_OK` |
| `tests/test_spid3r_fixes.matrix` | PASS | 16.56 | `SPID3R_FIXES_TESTS_OK` |
| `tests/test_sql_analytics_gate.matrix` | PASS | 13.4 | `SQL_M4_G2_TESTS_OK` |
| `tests/test_sql_columnar.matrix` | FAIL | 229.94 | `at main (tests/test_sql_columnar.matrix:131:17)` |
| `tests/test_sql_core_pg.matrix` | PASS | 39.21 | `SQL_M4_TESTS_OK` |
| `tests/test_sql_ecosystem.matrix` | PASS | 24.38 | `SQL_M4_T6_TESTS_OK` |
| `tests/test_sql_engine.matrix` | PASS | 10.13 | `SQL_ENGINE_TESTS_OK` |
| `tests/test_sql_extensions.matrix` | PASS | 13.16 | `SQL_M4_T7_TESTS_OK` |
| `tests/test_sql_json_fts_types.matrix` | PASS | 8.83 | `SQL_M4_T3_TESTS_OK` |
| `tests/test_sql_parallel_spill.matrix` | PASS | 69.36 | `SQL_M4_T4_TESTS_OK` |
| `tests/test_sql_parser_surface.matrix` | PASS | 5.21 | `SQL_PARSER_SURFACE_OK` |
| `tests/test_sql_procedures_triggers.matrix` | PASS | 40.32 | `SQL_M4_T2_TESTS_OK` |
| `tests/test_storage_durability.matrix` | PASS | 1.43 | `STORAGE_DURABILITY_TESTS_OK` |
| `tests/test_storage_verify.matrix` | PASS | 160.26 | `STORAGE_VERIFY_TESTS_OK` |
| `tests/test_yamos_contracts.matrix` | PASS | 0.16 | `PHASE8_YAMOS_CONTRACTS_OK` |

## Notes

- Coverage is **native Spid3r VM line coverage** (`--coverage`). The test suites are differential across tree / VM / AOT; AOT pass is verified separately by `tools/ci_gate.py`.
- Per-file numbers take the maximum covered/total across suites so a line covered by any suite counts once; totals are summed per `src/<module>`.
- Thresholds are M1 baseline floors for core modules (set just below the measured baseline) and are ratcheted upward in later phases; non-core modules are informational at M1.
- Known gap: `src/storage/sql_wal.matrix` (0/145 lines) is exercised only by the live server persistence test (`tools/e2e/persistence_e2e.py`), not by the VM suites; closing this gap is tracked for M5.
- `wire` is now gated at `38%` after Spid3r v1.7.5 fixed BUG-001 (spawned-task lines are now recorded in VM coverage; measured `42.96%`, `1,310 / 3,049` lines).
- Trend history is appended to `docs/quality/coverage_history.jsonl`; the delta vs the previous entry is shown next to each core module.

## Reproduce

```bash
python tools/coverage_report.py
```
