# YSBASE — Strict Agent Rules & Spid3r Independence Boundary

Project: **YSBASE** (`C:\Users\needyamin\OneDrive\Desktop\YSBASE`), a database technology project built **on top of** the Spid3r programming language (`C:\Users\needyamin\OneDrive\Desktop\spid3r`).

## 1. Strict 3-Repo Boundary (Permanent Owner Rule — NON-NEGOTIABLE)

- **100% of `YSBASE` lives in `C:\Users\needyamin\OneDrive\Desktop\YSBASE`.** Keep all storage engines, B-trees, LSM trees, WAL, MVCC, page/buffer caches, SQL query planners/executors, indexing, replication, and Redis/RESP/`pgwire` server protocols strictly inside this repo.
- **Keep Spid3r independent (`C:\Users\needyamin\OneDrive\Desktop\spid3r`).** Spid3r is a general-purpose programming language (Python / Java / Go / PHP model). Do **NOT** add YSBASE-specific internals, database engines, custom wire protocols, or OS-specific hacks into `spid3r`.
- **Use Spid3r's portable general-purpose stdlib** (binary `Bytes`/`IoBuf`/`ArenaSlice`, `crc32c`, `file_pread`/`pwrite`/`fdatasync`/`truncate`, `dir_fsync`, `tls_accept_upgrade`, `poller_*`, `rwlock`, atomics, OS-vetted `aead_aes256_gcm_*`, `constant_time_eq`) so YSBASE runs cleanly across Windows, Linux, and macOS.
- **Isolate YamOS integration:** If YSBASE adds YamOS-specific accelerations (`libyam_pal.a`, TPM 2.0 sealing, hugepage SHM), put them behind an isolated YamOS adapter that imports YamOS's own `yamos` module/package — never inside core database logic or Spid3r core.
- **Before proposing any edit to `spid3r`, apply the litmus test:** *"Would Python, Java, Go, or PHP put this in the core language/stdlib for all platforms?"* If **no**, keep it in `YSBASE` (or ask the owner first).

## 2. Engineering Rules

- Never fake passing tests or hide failures (`|| true`).
- Do not commit or push without explicit owner instruction.
- Follow the owner's minimal monochrome checkbox-driven HTML plan style whenever asked to create a `plan.html`.
- **Spid3r Language Bug Tracking (`bugs.html` — permanent owner rule, 26 Dec 2026):** Whenever any bug or issue related to the Spid3r language is found (compiler, semantic checker, VM/AOT codegen, stdlib, CLI, `spid3r gui`, or `spid3r bundle`) while building `YSBASE` or `YamBase`, always create or update `C:\Users\needyamin\OneDrive\Desktop\spid3r\bugs.html` (minimal monochrome checkbox-driven HTML) and log the details there: bug ID, severity (`[P0]`/`[P1]`/`[P2]`), status (`OPEN`/`UNCONFIRMED`/`FIXED`/`WONTFIX`), Spid3r version, component, minimal reproducer, expected vs actual behavior, impact, workaround, and evidence link. This supersedes the earlier `bug.html` filename. Do not edit Spid3r source unless explicitly asked.
- **Phase execution rule (permanent owner rule, 26 Dec 2026):** Execute `masterplan.html` one phase at a time (M0 → M8) as instructed; do not jump ahead to later phases. Check a task/gate box only when its evidence exists; failed gates stay unchecked and the gap is published. Claim labels (`[VERIFIED]`/`[MEASURED]`/`[TARGET]`/`[NON-CLAIM]`) and the §6 benchmark fairness protocol are mandatory for every claim.
