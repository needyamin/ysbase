# ADR-004: Stage 1 Portable Primitives vs Stage 2 YamOS PAL Gaps

- **Status:** Accepted (Phase 0 verified against live Spid3r v1.7.5)
- **Date:** 2026-12-26

## Context
YSBASE must run identically on desktop hosts (Stage 1) and on `x86_64-unknown-yamos` (Stage 2) without leaking OS-specific calls into core database logic or violating the 3-repo boundary (`YSBASE`, `spid3r`, `YamOS`).

## Decision
Keep **100%** of OS, filesystem, socket, TLS, poller, compression, clock, CSPRNG, and ACL calls behind `src/platform/mod.matrix`, enforced by `tools/check_platform_boundary.py`.

### Verified Stage 1 Primitives Already in Spid3r v1.7.5 Core
No changes to `spid3r` core are required for Stage 1:
- **Positional & Durable File I/O:** `file_open`, `file_pread`, `file_pwrite`, `file_write`, `file_read`, `file_seek`, `file_flush`, `file_fsync`, `file_fdatasync`, `file_truncate`, `file_close`, `dir_fsync`, `fs_stat`.
- **Zero-GC Off-Heap Memory:** `iobuf(cap)` (with `.read_u*/write_u*`, `.copy_from`, `.fill`, `.zeroize`, `.slice`, `.alloc`, `.reset`, `.release`), `arena_slice(cap)`, `gc_stats()`, `gc_collect()`.
- **Checksums & Compression:** `crc32`, `crc32c` (Castagnoli), `adler32`, `deflate`/`inflate`, `zlib_compress`/`unzlib`, `gzip_compress`/`gunzip`.
- **Monotonic & Wall Clocks:** `now_ns()`, `now_us()`, `now()`, `unix_time()`, `unix_ms()`.
- **Crypto & CSPRNG:** `random_bytes`, `random_int`, `aead_aes256_gcm_seal`, `aead_aes256_gcm_open`, `constant_time_eq`.
- **Networking / TLS / Event Loop:** `tcp_listen_opts`, `tcp_read_into`, `tcp_write_from`, `tls_listen`, `tls_accept`, `tls_accept_upgrade`, `tls_peer_cert`, `poller_{open,add,mod,del,wait,close}`.
- **Concurrency:** `spawn`, `mutex`, `rwlock`, `atomic_int`.

### Exact Stage 2 Gaps (Isolated to `src/platform/yamos.matrix` / `YamOS` Repo — Phase 8)
All of these belong in `YamOS` (`YamOS/stdlib/yamos.matrix` or `libyam_pal.a`) and `src/platform/yamos.matrix`, **NOT** in `spid3r` core:
1. **Binary `IoBuf` AES-256-GCM PAL:** Current `yamos_aes256_gcm_enc/dec` uses hex strings (2x RAM + CPU encode/decode). Add binary `IoBuf` entrypoints before enabling default TDE on YamOS.
2. **Binary `IoBuf` positional `pread`/`pwrite` PAL:** Current `yamos_fd_read_hex`/`write_hex` allocates hex strings. Replace with zero-copy `IoBuf` positional I/O.
3. **`YamRing` Zero-Copy Event Loop:** Swap `poller_*` + `tcp_read_into`/`write_from` for `yamring_submit_{poll,recv_iobuf,send_iobuf,pread_iobuf,pwrite_iobuf,fsync}`.
4. **Local Zero-Copy IPC:** Optional transport over YamOS `2 MiB HugePage SHM` (`yamos_shm_*`).
5. **Cooperative Memory Pressure:** `yamos_mem_pressure_subscribe`, `yamos_psi_mem_some_us`/`io_some_us`, and `yamos_madvise` to shrink page cache and `CACHE` tables before cgroup OOM kills.
6. **Hardware Root of Trust & External Audit Anchor:** `TPM 2.0` PCR-sealed master-key unsealing, `yamos_audit_log` checkpoint anchoring into `/var/log/audit.yamlog`, and `YamGraph`/`YamFilter` capability confinement.
7. **TLS Peer Cert Accessor for mTLS:** Expose peer certificate bytes from YamOS mbedTLS wrapper if not already present.

### Stage 1 Host Caveats Documented in `src/platform/host.matrix`
- **Windows File Cursor:** `FileExt::seek_read`/`seek_write` updates the OS handle cursor; `FdPool` assigns independent handles per concurrent worker so cursors never collide.
- **Windows Key-File ACLs:** `fs_stat` reports synthetic POSIX modes (`0o666`/`0o444`) on Windows. `check_key_file_acl` enforces strict `0600` on POSIX and reports `strict_posix_0600=false` with an explicit note on Windows NTFS.
- **Standalone AOT External Deps:** `build/ysbased.exe` links only standard OS system DLLs (`KERNEL32.dll`, `WS2_32.dll`, `bcrypt.dll`, etc. — verified in Step 7).

## Consequences
- Zero engine code outside `src/platform/` changes when porting from desktop to YamOS in Phase 8.
- Spid3r core remains 100% general-purpose and cross-platform.
