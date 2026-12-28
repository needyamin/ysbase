# YSBASE Line Coverage Report (M1)

- **Generated (UTC):** `2026-12-28T17:12:37Z`
- **Spid3r:** `1.7.5`
- **Method:** spid3r run --engine vm --coverage tests/test_*.matrix (native line coverage); per-file max across suites, aggregated per src/<module>
- **Suites:** 40 / 40 passed with coverage
- **Gate:** **PASS** — failed suites: none; core modules below threshold: none

## Core modules (blocking thresholds)

| Module | Files | Lines covered | Lines total | Line coverage | Threshold | Status |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| `storage` | 9 | 2,308 | 3,012 | **76.63%** (±0.00) | 62% | PASS |
| `txn` | 3 | 442 | 618 | **71.52%** (±0.00) | 62% | PASS |
| `sql` | 10 | 4,497 | 5,373 | **83.70%** (±0.00) | 50% | PASS |
| `wire` | 2 | 974 | 2,176 | **44.76%** (±0.00) | — | n/a (excluded — BUG-001) |
| `crypto` | 4 | 332 | 374 | **88.77%** (±0.00) | 78% | PASS |
| `repl` | 4 | 509 | 609 | **83.58%** (±0.00) | 50% | PASS |
| `backup` | 3 | 420 | 440 | **95.45%** (±0.00) | 85% | PASS |

- **Core modules total:** 8,508 / 10,426 lines = **81.60%**
- **Excluded from gate:** `wire` — Spid3r BUG-001 (spid3r/bugs.html): --coverage does not record lines executed in spawned tasks; wire server/protocol are exercised by live driver/E2E tests (7 checks PASS)
- **All `src/` modules total:** 23,378 / 35,453 lines = **65.94%**

## All modules (informational)

| Module | Files | Covered | Total | Line coverage |
| :--- | ---: | ---: | ---: | ---: |
| `tests` | 40 | 7,576 | 7,614 | 99.50% |
| `cluster` | 2 | 70 | 72 | 97.22% |
| `backup` | 3 | 420 | 440 | 95.45% |
| `index` | 5 | 934 | 999 | 93.49% |
| `sim` | 8 | 2,617 | 2,819 | 92.83% |
| `audit` | 2 | 396 | 445 | 88.99% |
| `crypto` | 4 | 332 | 374 | 88.77% |
| `ops` | 7 | 1,617 | 1,836 | 88.07% |
| `sql` | 10 | 4,497 | 5,373 | 83.70% |
| `repl` | 4 | 509 | 609 | 83.58% |
| `memtier` | 3 | 365 | 440 | 82.95% |
| `storage` | 9 | 2,308 | 3,012 | 76.63% |
| `platform` | 7 | 1,038 | 1,372 | 75.66% |
| `plan` | 1 | 108 | 146 | 73.97% |
| `txn` | 3 | 442 | 618 | 71.52% |
| `auth` | 4 | 466 | 705 | 66.10% |
| `catalog` | 2 | 1,566 | 2,769 | 56.55% |
| `fastpath` | 1 | 115 | 239 | 48.12% |
| `wire` | 2 | 974 | 2,176 | 44.76% |
| `exec` | 4 | 2,492 | 5,690 | 43.80% |
| `resp` | 12 | 2,112 | 5,319 | 39.71% |
| `other` | 3 | 182 | 1,965 | 9.26% |

## Suites executed with coverage

| Suite | Result | Duration (s) | Last line |
| :--- | :---: | ---: | :--- |
| `tests/test_copy_recovery.matrix` | PASS | 1.13 | `COPY_RECOVERY_OK` |
| `tests/test_copy_stream.matrix` | PASS | 18.14 | `COPY_STREAM_OK` |
| `tests/test_sim_deterministic.matrix` | PASS | 10.56 | `M5_T1_TESTS_OK` |
| `tests/test_jepsen_elle.matrix` | PASS | 6.17 | `M5_T2_TESTS_OK` |
| `tests/test_chaos_faults.matrix` | PASS | 1.18 | `M5_T3_TESTS_OK` |
| `tests/test_soak_stability.matrix` | PASS | 7.66 | `M5_T4_TESTS_OK` |
| `tests/test_fuzz_corpus.matrix` | PASS | 4.95 | `M5_T5_TESTS_OK` |
| `tests/test_format_upgrade.matrix` | PASS | 1.13 | `M5_T6_TESTS_OK` |
| `tests/test_backup_dr_gameday.matrix` | PASS | 0.9 | `M5_T7_TESTS_OK` |
| `tests/test_enterprise_security.matrix` | PASS | 0.25 | `M6_SECURITY_TESTS_OK` |
| `tests/test_cluster_ops.matrix` | PASS | 0.4 | `M7_OPS_TESTS_OK` |
| `tests/test_platform_parity.matrix` | PASS | 0.16 | `M8_PLATFORM_TESTS_OK` |
| `tests/test_memtier_and_indexes.matrix` | PASS | 0.6 | `MEMTIER_AND_INDEXES_OK` |
| `tests/test_mux.matrix` | PASS | 0.22 | `MUX_TESTS_OK` |
| `tests/test_mvcc_and_shards.matrix` | PASS | 0.27 | `MVCC_AND_SHARDS_OK` |
| `tests/test_pg_catalog.matrix` | PASS | 1.87 | `PG_CATALOG_TESTS_OK` |
| `tests/test_pgwire_db_driver.matrix` | PASS | 1.32 | `warning: pg_connect: sslmode='disable' with a password sends credentials in cleartext; use sslmode=require or provide ca_cert` |
| `tests/test_crypto_audit.matrix` | PASS | 0.17 | `PHASE5_CRYPTO_AUDIT_TESTS_OK` |
| `tests/test_security_rls.matrix` | PASS | 2.22 | `PHASE5_SECURITY_RLS_TESTS_OK` |
| `tests/test_backup_pitr.matrix` | PASS | 0.6 | `PHASE6_BACKUP_PITR_TESTS_OK` |
| `tests/test_ha_failover.matrix` | PASS | 0.52 | `PHASE6_HA_FAILOVER_TESTS_OK rto_ms=5` |
| `tests/test_protocol_fuzz.matrix` | PASS | 9.34 | `PHASE7_FUZZ_OK pgwire=2000 sql=2000 plan=21 wal=2000 page=2000 bloom=2000 errors_handled=1965 seeds=12` |
| `tests/test_partition_ops.matrix` | PASS | 4.99 | `PHASE7_PARTITION_OPS_TESTS_OK` |
| `tests/test_yamos_contracts.matrix` | PASS | 0.06 | `PHASE8_YAMOS_CONTRACTS_OK` |
| `tests/test_platform_host.matrix` | PASS | 0.09 | `PLATFORM_HOST_TESTS_OK` |
| `tests/test_resp_protocol.matrix` | PASS | 0.65 | `RESP_PROTOCOL_OK` |
| `tests/test_resp_server.matrix` | PASS | 9.95 | `RESP_SERVER_OK` |
| `tests/test_robin_hood.matrix` | PASS | 0.12 | `ROBIN_HOOD_TESTS_OK` |
| `tests/test_sql_engine.matrix` | PASS | 1.79 | `SQL_ENGINE_TESTS_OK` |
| `tests/test_sql_core_pg.matrix` | PASS | 5.25 | `SQL_M4_TESTS_OK` |
| `tests/test_sql_analytics_gate.matrix` | PASS | 2.22 | `SQL_M4_G2_TESTS_OK` |
| `tests/test_sql_procedures_triggers.matrix` | PASS | 4.54 | `SQL_M4_T2_TESTS_OK` |
| `tests/test_sql_json_fts_types.matrix` | PASS | 1.55 | `SQL_M4_T3_TESTS_OK` |
| `tests/test_sql_parallel_spill.matrix` | PASS | 10.24 | `SQL_M4_T4_TESTS_OK` |
| `tests/test_sql_columnar.matrix` | PASS | 48.88 | `SQL_M4_T5_TESTS_OK` |
| `tests/test_sql_ecosystem.matrix` | PASS | 3.54 | `SQL_M4_T6_TESTS_OK` |
| `tests/test_sql_extensions.matrix` | PASS | 2.2 | `SQL_M4_T7_TESTS_OK` |
| `tests/test_sql_parser_surface.matrix` | PASS | 0.73 | `SQL_PARSER_SURFACE_OK` |
| `tests/test_storage_durability.matrix` | PASS | 0.48 | `STORAGE_DURABILITY_TESTS_OK` |
| `tests/test_storage_verify.matrix` | PASS | 16.76 | `STORAGE_VERIFY_TESTS_OK` |

## Notes

- Coverage is **native Spid3r VM line coverage** (`--coverage`). The test suites are differential across tree / VM / AOT; AOT pass is verified separately by `tools/ci_gate.py`.
- Per-file numbers take the maximum covered/total across suites so a line covered by any suite counts once; totals are summed per `src/<module>`.
- Thresholds are M1 baseline floors for core modules (set just below the measured baseline) and are ratcheted upward in later phases; non-core modules are informational at M1.
- Known gap: `src/storage/sql_wal.matrix` (0/145 lines) is exercised only by the live server persistence test (`tools/e2e/persistence_e2e.py`), not by the VM suites; closing this gap is tracked for M5.
- `wire` is excluded from the VM coverage gate because Spid3r BUG-001 (`spid3r/bugs.html`) prevents coverage of code executed in spawned tasks; wire is covered by the live driver matrix (7 checks PASS) and E2E suites.
- Trend history is appended to `docs/quality/coverage_history.jsonl`; the delta vs the previous entry is shown next to each core module.

## Reproduce

```bash
python tools/coverage_report.py
```
