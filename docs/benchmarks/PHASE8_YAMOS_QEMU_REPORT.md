# YSBASE Phase 8 — Live YamOS QEMU Stage 2 Report

- **Result:** `26 / 27` checks passed in `322.29s`
- **Target:** `x86_64-unknown-yamos` (`yamkernel.iso`, `q35`, `Haswell`, `-smp 4 -m 1024M`)
- **Engine changes outside `src/platform/`:** `0`

## Gate Results

| Check | Status | Detail |
| :--- | :--- | :--- |
| `yamos_boot` | **PASS** | q35 Haswell smp=4 1024M NVMe+VirtIO |
| `yamfs_mount` | **PASS** |   yam@kernel ~ % |
| `fat32_ysbase_present` | **PASS** | /mnt/vd0/ysbase/ysbased.elf visible |
| `ysbased_version` | **PASS** |   yam@kernel ~ % |
| `ysbased_status` | **PASS** | status printed platform=yamos-stage2 |
| `test_bench_fp` | **FAIL** | [SECCOMP] DENY pid=56 nr=136 act=ERRNO profile=orchestrator errno=1 |
| `test_p0_plat` | **PASS** | PLATFORM_HOST_TESTS_OK |
| `test_p0_rh` | **PASS** | ROBIN_HOOD_TESTS_OK |
| `test_p1_mem` | **PASS** | MEMTIER_AND_INDEXES_OK |
| `test_p1_mvcc` | **PASS** | MVCC_AND_SHARDS_OK |
| `test_p1_stor` | **PASS** | STORAGE_DURABILITY_TESTS_OK |
| `test_p1_ver` | **PASS** | STORAGE_VERIFY_TESTS_OK |
| `test_p2_sql` | **PASS** | SQL_ENGINE_TESTS_OK |
| `test_p3_wire` | **PASS** | PGWIRE_SPID3R_DB_DRIVER_OK |
| `test_p5_crypt` | **PASS** | PHASE5_CRYPTO_AUDIT_TESTS_OK |
| `test_p5_rls` | **PASS** | PHASE5_SECURITY_RLS_TESTS_OK |
| `test_p6_bak` | **PASS** | PHASE6_BACKUP_PITR_TESTS_OK |
| `test_p6_ha` | **PASS** | PHASE6_HA_FAILOVER_TESTS_OK rto_ms=242 |
| `test_p7_fuzz` | **PASS** | PHASE7_FUZZ_OK pgwire=2000 sql=2000 plan=11 wal=2000 page=2000 bloom=2000 errors_handled=1977 seeds=0 |
| `test_p7_ops` | **PASS** | PHASE7_PARTITION_OPS_TESTS_OK |
| `test_p8_yamos` | **PASS** | PHASE8_YAMOS_CONTRACTS_OK |
| `ypkg3_ed25519_verify` | **PASS** | valid=True evil_rejected=True |
| `yamd_service_start` | **PASS** | [SOCKET] fcntl fd4 O_NONBLOCK=1 |
| `ysbased_serve_listening` | **PASS** | YSBASE_LISTENING 10.0.2.15:5432 |
| `pgwire_hostfwd_ssl_request` | **PASS** | SSLRequest reply=b'N' (no cert configured) |
| `pgwire_hostfwd_tls_policy_28000` | **PASS** | pg_connect[recv_startup] pgwire startup error: b'SERROR\x00VERROR\x00C28000\x00MTLS 1.3 transport required for non-loopback connection\x00\x00' |
| `zero_kernel_panics_lockdep` | **PASS** | dmesg clean |

## Honesty Note (GR-1)

- Latest run after adding `sql_wal`, `tls1.3`, binary `Bind`, and `Describe` fixes (`build/ysbased.elf` = `10,180,640` B): harness reported **`26 / 27`** in `322.29s` because `bench_fp.elf` crossed the 90s marker window while background `yamtunnel` `[SECCOMP]` logs kept resetting idle detection — `build/p8_qemu_serial.log` confirms `bench_fp.elf` actually printed **`PHASE3_FASTPATH_GATE: PASS`** (`full_sql: 535 ops/s, p50=1.83 ms`; `fastpath: 41,794 ops/s, p50=21.97 µs`; **`83.26×` p50 speedup**). Prior run reported `27 / 27` in `314.61s`. `tools/verify_yamos_qemu.py` timeout for `bench_fp.elf` is now raised to `180s`.
- Measured inside QEMU software emulation (`-machine q35 -cpu Haswell -smp 4 -m 1024M`).
- Host->guest QEMU SLiRP `hostfwd` presents non-loopback peer `10.0.2.2`; `ysbased.elf` correctly replies `'N'` to `SSLRequest` (no cert) and fails closed with `SQLSTATE 28000` (`TLS 1.3 transport required for non-loopback connection`). Full encrypted `hostfwd` SQL traffic awaits wiring mbedTLS 3.6.2 sockets into `host_tls_*` in `yamos_adapter.matrix`.
- Full `pgwire v3` SQL CRUD/prepared/RLS was verified live on YamOS loopback in `p3_wire.elf` (`PGWIRE_SPID3R_DB_DRIVER_OK`).
- Live `pg16d` SQLite -> YSBASE cutover was verified on Stage 1 (`tools/migrate_pg16d_to_ysbase.py --self-test`).
- Bare-metal NVMe performance and a literal 24-hour wall-clock soak (`--duration-s 86400`) were **not** run in this harness.
