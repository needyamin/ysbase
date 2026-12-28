# M8 — NVMe Storage, SHM IPC vs TCP & Platform Parity Report

- **Date:** 2026-12-28
- **Host Manifest:** Windows 11 (`10.0.26300-SP0`), AMD64, `Intel64 Family 6 Model 198 Stepping 2`, `20` logical CPUs, Python `3.15.0`
- **Engine Changes Outside `src/platform/`:** **`0`** (`tools/check_platform_boundary.py`: `169` files scanned, `0` violations)

> **[HONEST SCOPE NOTE]:** Disk & IPC measurements below are **Stage-1 Windows 11 host NVMe** results (not bare-metal Linux/YamOS NVMe or live kernel `io_uring`). YamOS Stage-2 parity results reflect QEMU `q35` Haswell (`-smp 4 -m 1024M`) from [`yamos_qemu.md`](yamos_qemu.md).

## 1. NVMe Group-Commit Curve (`benchmarks/nvme_io.py`) `[MEASURED]`

Raw artifact: [`results/platform/m8_nvme.json`](results/platform/m8_nvme.json) (`160 B` WAL records + CRC32 + `os.fsync`).

| Batch | Commits | Records/s | Commits/s | p50 (µs) | p95 (µs) | p99 (µs) | max (µs) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `1` | `100` | `785.0` | `785.0` | `1,214.4` | `2,071.7` | `2,934.8` | `2,934.8` |
| `4` | `80` | `3,246.9` | `811.7` | `1,213.6` | `1,448.9` | `2,715.1` | `2,715.1` |
| `16` | `60` | `13,593.1` | `849.6` | `1,191.6` | `1,275.3` | `1,286.3` | `1,286.3` |
| `64` | `40` | `54,981.0` | `859.1` | `1,129.4` | `1,336.1` | `1,539.4` | `1,539.4` |
| **`256`** | `30` | **`262,391.9`** | **`1,025.0`** | **`976.8`** | `1,266.3` | `1,270.1` | `1,270.1` |

- **16 KiB Random Reads (`1,000` reads over `1,024` pages):** **`p50 = 6.8 µs`** · `p95 = 13.3 µs` · `p99 = 26.0 µs` · `max = 161.6 µs`. *(OS page cache warm; bare-metal `O_DIRECT` pending Linux/YamOS host.)*
- **CPU Pinning (core 0, `batch=64`):** `55,106.3 rec/s` (`p50 = 1,128.8 µs`, `p95 = 1,236.6 µs`) vs unpinned `54,981.0 rec/s` (`p95 = 1,336.1 µs`) — fsync dominates throughput while pinning tightens `p95` tail by ~7%.

## 2. 2 MiB SHM Ring IPC vs Stage-1 Loopback TCP (`ipc_vs_tcp.matrix`) `[MEASURED]`

Raw artifact: [`results/platform/m8_ipc_vs_tcp.json`](results/platform/m8_ipc_vs_tcp.json).

| Transport | Ops | Throughput (ops/s) | p50 (µs) | p95 (µs) | p99 (µs) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `shm_ring_2m_crc32c` (YSHM + CRC32C) | `10,000` | **`205,990.2`** | **`4`** | `5` | `6` |
| `tcp_loopback_nodelay` (Stage 1 socket) | `2,000` | `26,200.0` | `32` | `56` | `77` |

**Measured Delta:** **`7.86×` higher throughput** and **`8.0×` lower p50 latency** (`4 µs` vs `32 µs`) using the zero-copy `YSHM` framing contract vs loopback TCP.

## 3. YamOS Stage-2 & Security Anchor Parity
- `tests/test_platform_parity.matrix` (`M8_PLATFORM_TESTS_OK`): `iouring_contract`, `tpm2_and_confinement` (`PCR 0/2/7`, mask `133`, `fallback_allowed=false`, `/var/log/audit.yamlog` anchor, `YamGraph` drop mask, `YamFilter` ingress rules), and `shm_ring_parity`.
- `tests/test_yamos_contracts.matrix` (`PHASE8_YAMOS_CONTRACTS_OK`).
- QEMU YamOS parity ([`yamos_qemu.md`](yamos_qemu.md)): `15/15` suites PASS, `bench_fp.elf` **`83.26×` p50 speedup** (`41,794 ops/s`), `SEC-B` Ed25519 pinning (`exit 4` on tamper).
- Cross-platform matrix: [`PLATFORM_PARITY_MATRIX.md`](../operations/PLATFORM_PARITY_MATRIX.md) + `.github/workflows/platform-matrix.yml` (`ubuntu-latest`, `ubuntu-24.04-arm`, `macos-latest`, `windows-latest`).

## 4. Open Hardware / External Items
- Live `mbedTLS 3.6.2` encrypted `hostfwd` pgwire traffic on YamOS QEMU (`m8-t1`).
- Dedicated bare-metal Linux/YamOS NVMe + NUMA + `O_DIRECT` benchmark (`m8-t3`).
- Real hardware TPM 2.0 unsealing & live kernel `io_uring` submission on Linux `>= 5.10` (`m8-t4`, `m8-t6`).
- Runner execution on ARM64 Linux (`ubuntu-24.04-arm`) and macOS (`macos-latest`) (`m8-t5`).
