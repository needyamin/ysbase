# YSBASE — Cross-Platform Parity Matrix (M8-T5)

- **Date:** 2026-12-28 · **CI Workflow:** `.github/workflows/platform-matrix.yml`
- **Core Rule:** Zero engine changes outside `src/platform/` (`tools/check_platform_boundary.py` = `0` violations).

| Platform | Target / Backend | Verification Status | Known Limitations |
| :--- | :--- | :---: | :--- |
| **Windows 11 x86-64** | `platform/host.matrix` | **`VERIFIED`** (`39/39` AOT suites, CI `10/10` PASS) | `native-tls 0.2` lacks server-side `client_ca` (Spid3r `OBS-002`); POSIX `0600` ACL check has Windows note (`ADR-004`). |
| **YamOS x86-64 (QEMU)** | `platform/yamos_adapter.matrix` | **`VERIFIED (QEMU)`** (`15/15` suites, `bench_fp 83.26x` p50, `SEC-B` exit-4 tamper) | SLiRP `hostfwd` encrypted SQL awaits live mbedTLS `host_tls_*` socket wiring; bare-metal NVMe pending physical host. |
| **Linux x86-64** | `platform/host.matrix` + `iouring_adapter` spec | **`CI WORKFLOW READY`** | Kernel `io_uring` syscall submission awaits Linux `>= 5.10` runner execution. |
| **Linux ARM64 (`aarch64`)** | `platform/host.matrix` | **`CI WORKFLOW READY`** *(runner pending)* | Configured on `ubuntu-24.04-arm` in `platform-matrix.yml`; no local ARM64 hardware available on this host. |
| **macOS (Apple Silicon)** | `platform/host.matrix` | **`CI WORKFLOW READY`** *(runner pending)* | Configured on `macos-latest` in `platform-matrix.yml`; no local macOS hardware available on this host. |
